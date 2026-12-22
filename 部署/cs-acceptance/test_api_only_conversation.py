"""纯离线验证隔离 API-only 合成会话创建门禁。"""

from __future__ import annotations

import asyncio
import hashlib
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import api_only_smoke as smoke
import create_api_only_conversation as creator
from test_api_only_preflight import valid_profile

REPO_ROOT = Path(__file__).resolve().parents[2]
USER_ID = "synthetic-user-17"


def _target() -> tuple[
    dict,
    dict,
    dict[str, str],
    dict[str, object],
    tempfile.TemporaryDirectory,
]:
    temp = tempfile.TemporaryDirectory(prefix="cs-api-conversation-")
    profile = valid_profile(Path(temp.name))
    attestation = {
        "runId": profile["runId"],
        "projectName": profile["projectName"],
        "sourceSha": profile["release"]["sourceSha"],
        "backendImage": profile["release"]["backendImage"],
        "gatewayConfigSha256": profile["release"]["gatewayConfigFileSha256"],
        "tenantId": profile["tenant"]["tenantId"],
        "production": False,
        "loopbackOnly": True,
        "publicFrontends": [],
        "isolatedNetwork": True,
        "services": smoke.API_SERVICES,
        "namespaces": profile["namespaces"],
        "host": {
            name: profile["host"][name]
            for name in (
                "cpuCores",
                "memoryMiB",
                "availableMemoryMiB",
                "availableDiskMiB",
            )
        },
        "modelProvidersConfigured": False,
        "schemaMatchesRelease": True,
    }
    environment = dict(creator.EXPECTED_RUNTIME_MARKERS)
    environment.update(
        {
            "CS_API_ACCEPTANCE_RUN_ID": profile["runId"],
            "CS_API_ACCEPTANCE_PROJECT_NAME": profile["projectName"],
            "GIT_COMMIT": profile["release"]["sourceSha"],
            "CS_API_ACCEPTANCE_SOURCE_SHA": profile["release"]["sourceSha"],
            "CS_API_ACCEPTANCE_BACKEND_IMAGE": profile["release"]["backendImage"],
            "CS_API_ACCEPTANCE_GATEWAY_CONFIG_SHA256": profile["release"][
                "gatewayConfigFileSha256"
            ],
            "CS_API_ACCEPTANCE_TENANT_ID": profile["tenant"]["tenantId"],
            "CS_API_ACCEPTANCE_DATABASE_NAMESPACE": profile["namespaces"][
                "database"
            ],
            "CS_API_ACCEPTANCE_CACHE_REDIS_NAMESPACE": profile["namespaces"][
                "cacheRedis"
            ],
            "CS_API_ACCEPTANCE_AUTH_REDIS_NAMESPACE": profile["namespaces"][
                "authRedis"
            ],
            "CS_API_ACCEPTANCE_QUEUE_NAMESPACE": profile["namespaces"]["queue"],
            "CS_API_ACCEPTANCE_DATABASE_HOST": "postgres",
            "CS_API_ACCEPTANCE_DATABASE_NAME": "agent_memory",
            "CS_API_ACCEPTANCE_CUSTOMER_USERNAME": f"{profile['runId']}-customer",
            "CS_API_ACCEPTANCE_CUSTOMER_PASSWORD": "test-synthetic-only-secret",
        }
    )
    database_config = {"host": "postgres", "port": 5432, "dbname": "agent_memory"}
    return profile, attestation, environment, database_config, temp


class _Transaction:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False


class _Session:
    def begin(self):
        return _Transaction()


class _SessionContext:
    async def __aenter__(self):
        return _Session()

    async def __aexit__(self, *_args):
        return False


class _RecordingManager:
    rows: dict[str, SimpleNamespace] = {}
    creates: list[dict] = []

    def __init__(self, _session):
        pass

    async def get(self, conversation_id):
        return self.rows.get(conversation_id)

    async def create(self, **values):
        self.creates.append(dict(values))
        values.update(
            {
                "conversation_status": "open",
                "handling_mode": "ai",
                "created_at": datetime(2026, 12, 7, tzinfo=timezone.utc),
            }
        )
        row = SimpleNamespace(**values)
        self.rows[row.conversation_id] = row
        return row

    async def get_by_owner(self, conversation_id, user_id, tenant_id):
        row = self.rows.get(conversation_id)
        if row and row.user_id == user_id and row.tenant_id == tenant_id:
            return row
        return None


class ApiOnlyConversationTests(unittest.TestCase):
    def setUp(self) -> None:
        _RecordingManager.rows = {}
        _RecordingManager.creates = []

    def _login(self, _url, run_id, role, username, password):
        self.assertEqual("http://apisix:9080/api", _url)
        self.assertEqual(f"{run_id}-customer", username)
        self.assertEqual("test-synthetic-only-secret", password)
        self.assertEqual("customer", role)
        return (
            "synthetic-token-never-emitted",
            {
                "userId": USER_ID,
                "username": username,
                "tenantId": run_id,
                "csRole": None,
            },
            "synthetic-trace-never-emitted",
        )

    def test_accepts_exact_isolated_target(self) -> None:
        profile, attestation, environment, database, temp = _target()
        try:
            self.assertEqual(
                [],
                creator.validate_creation_target(
                    profile, attestation, environment, database
                ),
            )
        finally:
            temp.cleanup()

    def test_rejects_wrong_runtime_or_database_before_login_and_write(self) -> None:
        mutations = (
            (
                "production-marker",
                "environment",
                "CS_API_ACCEPTANCE_PRODUCTION",
                "true",
            ),
            ("source-sha", "environment", "GIT_COMMIT", "f" * 40),
            ("external-db", "database", "host", "db.example.invalid"),
            ("business-db", "database", "dbname", "agent_business"),
        )
        for name, target, key, value in mutations:
            with self.subTest(name=name):
                profile, attestation, environment, database, temp = _target()
                try:
                    destination = environment if target == "environment" else database
                    destination[key] = value
                    with self.assertRaises(creator.CreationError):
                        asyncio.run(
                            creator.create_synthetic_conversation(
                                profile,
                                attestation,
                                environment,
                                database,
                                "attempt-0001",
                                login=lambda *_args: self.fail(
                                    "must block before login"
                                ),
                                session_factory=lambda: self.fail(
                                    "must block before database access"
                                ),
                                manager_class=_RecordingManager,
                                handling_mode="ai",
                            )
                        )
                    self.assertEqual([], _RecordingManager.creates)
                finally:
                    temp.cleanup()

    def test_rejects_unknown_profile_fields(self) -> None:
        profile, attestation, environment, database, temp = _target()
        try:
            profile["unexpected"] = "not-accepted"
            self.assertIn(
                "profile.keys",
                creator.validate_creation_target(
                    profile, attestation, environment, database
                ),
            )
        finally:
            temp.cleanup()

    def test_normal_login_and_manager_create_produce_identity_manifest(self) -> None:
        profile, attestation, environment, database, temp = _target()
        try:
            manifest = asyncio.run(
                creator.create_synthetic_conversation(
                    profile,
                    attestation,
                    environment,
                    database,
                    "attempt-0001",
                    login=self._login,
                    session_factory=_SessionContext,
                    manager_class=_RecordingManager,
                    handling_mode="ai",
                )
            )

            self.assertEqual("cs-api-only-synthetic-conversation", manifest["kind"])
            self.assertEqual(profile["tenant"]["tenantId"], manifest["tenantId"])
            self.assertEqual(
                hashlib.sha256(USER_ID.encode("utf-8")).hexdigest(),
                manifest["customerUserIdSha256"],
            )
            self.assertEqual("open", manifest["conversationStatus"])
            self.assertEqual("ai", manifest["handlingMode"])
            self.assertEqual("ConversationManager.create", manifest["createdBy"])
            self.assertNotIn(USER_ID, str(manifest))
            self.assertNotIn("synthetic-token", str(manifest))
            self.assertNotIn("test-synthetic-only-secret", str(manifest))
            self.assertEqual(1, len(_RecordingManager.creates))
            self.assertEqual(USER_ID, _RecordingManager.creates[0]["user_id"])
            self.assertEqual(
                profile["tenant"]["tenantId"],
                _RecordingManager.creates[0]["tenant_id"],
            )
        finally:
            temp.cleanup()

    def test_rejects_wrong_authenticated_tenant_before_database_access(self) -> None:
        profile, attestation, environment, database, temp = _target()
        try:
            def wrong_tenant(*_args):
                return (
                    "synthetic-token",
                    {
                        "userId": USER_ID,
                        "username": environment["CS_API_ACCEPTANCE_CUSTOMER_USERNAME"],
                        "tenantId": "another-tenant",
                        "csRole": None,
                    },
                    None,
                )

            with self.assertRaisesRegex(creator.CreationError, "tenant-mismatch"):
                asyncio.run(
                    creator.create_synthetic_conversation(
                        profile,
                        attestation,
                        environment,
                        database,
                        "attempt-0001",
                        login=wrong_tenant,
                        session_factory=lambda: self.fail(
                            "must reject the wrong tenant before database access"
                        ),
                        manager_class=_RecordingManager,
                        handling_mode="ai",
                    )
                )
        finally:
            temp.cleanup()

    def test_repeated_attempt_does_not_create_a_second_conversation(self) -> None:
        profile, attestation, environment, database, temp = _target()
        try:
            args = (
                profile,
                attestation,
                environment,
                database,
                "attempt-0001",
            )
            kwargs = {
                "login": self._login,
                "session_factory": _SessionContext,
                "manager_class": _RecordingManager,
                "handling_mode": "ai",
            }
            asyncio.run(creator.create_synthetic_conversation(*args, **kwargs))
            with self.assertRaisesRegex(
                creator.CreationError, "already-exists"
            ):
                asyncio.run(creator.create_synthetic_conversation(*args, **kwargs))
            self.assertEqual(1, len(_RecordingManager.creates))
        finally:
            temp.cleanup()

    def test_cli_default_is_dry_run_without_login_or_database(self) -> None:
        profile, attestation, _environment, _database, temp = _target()
        output = io.StringIO()
        try:
            with (
                patch.object(creator, "_read_json", side_effect=[profile, attestation]),
                patch(
                    "sys.argv",
                    [
                        "create_api_only_conversation.py",
                        "--profile",
                        "profile.json",
                        "--attestation",
                        "attestation.json",
                        "--attempt-id",
                        "attempt-0001",
                    ],
                ),
                patch.object(creator.asyncio, "run") as run,
                redirect_stdout(output),
            ):
                result = creator.main()

            self.assertEqual(0, result)
            self.assertIn("DRY-RUN", output.getvalue())
            run.assert_not_called()
        finally:
            temp.cleanup()


if __name__ == "__main__":
    unittest.main()
