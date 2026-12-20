"""真实 PostgreSQL 中验证 MCP 确认与写操作幂等能跨 Store 实例恢复。"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Barrier, Event

import pytest

from backend.config.database import MEMORY_DB_CONFIG

pytestmark = pytest.mark.skipif(
    os.getenv("MCP_PERSISTENCE_TEST") != "1",
    reason="只在显式启用且指向隔离测试库时运行",
)


def _require_local_test_databases() -> None:
    """复用 MCP E2E 守卫，拒绝共享库和固定本机测试库。"""
    from backend.tests.test_mcp_dynamic_e2e import _assert_isolated_test_databases

    _assert_isolated_test_databases()


def test_user_confirmation_survives_new_postgres_store(monkeypatch):
    _require_local_test_databases()

    from backend.core.tool_governance.models import OperationPreview
    from backend.security import tool_approval

    request_id = uuid.uuid4().hex
    args_hash = hashlib.sha256(request_id.encode("utf-8")).hexdigest()
    preview = OperationPreview(
        confirmation_id=request_id,
        capability="mcp.dynamic.persistence_probe",
        operation="update",
        reason="验证持久确认",
        target={"probe_id": request_id},
        impact={"irreversible": False},
        preview={"arguments": {"action": "update", "probe_id": request_id}},
        args_hash=args_hash,
        expires_at=time.time() + 300,
        tool_spec_version=1,
    )
    tenant_id = f"mcp-persistence-{request_id}"
    user_id = f"mcp-persistence-{request_id}"
    store_one = tool_approval._PgApprovalStore()
    store_two = None
    monkeypatch.setattr(tool_approval, "_store", store_one)
    monkeypatch.setattr(tool_approval, "_store_degraded", False)

    try:
        prepared = tool_approval.prepare_user_confirmation(
            preview, user_id=user_id, tenant_id=tenant_id,
        )
        assert prepared.confirmation_id == request_id
        assert tool_approval.confirm_user_request(
            request_id, user_id=user_id, tenant_id=tenant_id,
        ) is not None

        # 新连接池模拟另一个 Worker 读取同一持久状态。
        store_two = tool_approval._PgApprovalStore()
        monkeypatch.setattr(tool_approval, "_store", store_two)
        assert tool_approval.is_user_confirmation_approved(
            request_id, args_hash, user_id=user_id, tenant_id=tenant_id,
        ) is True

        # 两个独立 Worker 同时消费同一确认，只允许一个进入副作用执行链。
        barrier = Barrier(2)

        def consume(store):
            barrier.wait(timeout=10)
            return store.consume_user_confirmation(
                request_id, args_hash, user_id, tenant_id,
            )

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [
                executor.submit(consume, store)
                for store in (store_one, store_two)
            ]
            results = [future.result(timeout=15) for future in futures]
        assert sorted(results) == [False, True]
        assert tool_approval.consume_user_confirmation(
            request_id, args_hash, user_id=user_id, tenant_id=tenant_id,
        ) is False
    finally:
        active_store = store_two or store_one
        try:
            with active_store._cursor() as cur:
                cur.execute(
                    "DELETE FROM ai.tool_approval_requests WHERE id = %s",
                    (request_id,),
                )
        finally:
            store_one._pool.close()
            if store_two is not None:
                store_two._pool.close()


def test_idempotency_ledger_replays_across_independent_store_instances():
    _require_local_test_databases()

    from backend.shared import idempotency

    client_key = f"mcp-persistence-{uuid.uuid4().hex}"
    key = idempotency.IdempotencyKey(
        tenant_id=f"mcp-persistence-{uuid.uuid4().hex}",
        actor_id="mcp-persistence-test-user",
        operation="mcp.persistence_probe.update",
        client_key=client_key,
    )
    payload = {"action": "update", "resource_id": uuid.uuid4().hex}
    first_worker = idempotency.PostgresIdempotencyLedgerStore(
        lease_seconds=60, owner_execution_id="worker-a",
    )
    second_worker = idempotency.PostgresIdempotencyLedgerStore(
        lease_seconds=60, owner_execution_id="worker-b",
    )

    try:
        first_claim = first_worker.claim(key, payload)
        assert first_claim.status == idempotency.ClaimStatus.NEW

        duplicate_claim = second_worker.claim(key, payload)
        assert duplicate_claim.status == idempotency.ClaimStatus.RUNNING

        first_worker.complete(
            first_claim.lease_id, {"status": "updated"}, key=key,
        )
        replay = second_worker.claim(key, payload)
        assert replay.status == idempotency.ClaimStatus.SUCCEEDED
        assert replay.result == {"status": "updated"}

        changed_payload = {**payload, "action": "delete"}
        conflict = second_worker.claim(key, changed_payload)
        assert conflict.status == idempotency.ClaimStatus.CONFLICT
        assert conflict.error_code == "IDEMPOTENCY_CONFLICT"
    finally:
        with idempotency._default_memory_ledger_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """DELETE FROM ai.idempotency_records
                       WHERE tenant_id = %s AND actor_id = %s
                         AND operation = %s AND client_key = %s""",
                    (key.tenant_id, key.actor_id, key.operation, key.client_key),
                )
            conn.commit()


def test_oauth_family_lock_makes_concurrent_revocation_see_rotated_tokens():
    """刷新先插入的新令牌也必须被随后撤销的事务看见并吊销。"""
    _require_local_test_databases()

    import psycopg2
    from psycopg2 import sql as pgsql

    from backend.app.api.routes.mcp_oauth import _token_family_lock_key

    family_id = uuid.uuid4().hex
    lock_key = _token_family_lock_key(family_id)
    table_name = f"mcp_oauth_family_lock_test_{uuid.uuid4().hex}"
    table = pgsql.Identifier("public", table_name)
    setup = psycopg2.connect(**MEMORY_DB_CONFIG)
    first_locked = Event()
    allow_first_commit = Event()
    second_started = Event()
    second_locked = Event()

    try:
        with setup.cursor() as cur:
            cur.execute(pgsql.SQL(
                "CREATE TABLE {} (family_id TEXT NOT NULL, token_id TEXT NOT NULL, "
                "revoked_at TIMESTAMPTZ, PRIMARY KEY (family_id, token_id))"
            ).format(table))
            cur.execute(pgsql.SQL(
                "INSERT INTO {} (family_id, token_id) VALUES (%s, 'old-refresh')"
            ).format(table), (family_id,))
        setup.commit()

        def refresh_transaction():
            conn = psycopg2.connect(**MEMORY_DB_CONFIG)
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                        (lock_key,),
                    )
                    cur.execute(pgsql.SQL(
                        "UPDATE {} SET revoked_at = now() "
                        "WHERE family_id = %s AND token_id = 'old-refresh'"
                    ).format(table), (family_id,))
                    cur.execute(pgsql.SQL(
                        "INSERT INTO {} (family_id, token_id) "
                        "VALUES (%s, 'new-access'), (%s, 'new-refresh')"
                    ).format(table), (family_id, family_id))
                    first_locked.set()
                    if not allow_first_commit.wait(timeout=10):
                        raise TimeoutError("refresh transaction was not released")
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

        def revoke_transaction():
            if not first_locked.wait(timeout=10):
                raise TimeoutError("refresh transaction did not acquire family lock")
            conn = psycopg2.connect(**MEMORY_DB_CONFIG)
            try:
                with conn.cursor() as cur:
                    second_started.set()
                    cur.execute(
                        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                        (lock_key,),
                    )
                    second_locked.set()
                    cur.execute(pgsql.SQL(
                        "UPDATE {} SET revoked_at = COALESCE(revoked_at, now()) "
                        "WHERE family_id = %s"
                    ).format(table), (family_id,))
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

        with ThreadPoolExecutor(max_workers=2) as executor:
            refresh_future = executor.submit(refresh_transaction)
            revoke_future = None
            try:
                assert first_locked.wait(timeout=10)
                revoke_future = executor.submit(revoke_transaction)
                assert second_started.wait(timeout=10)
                assert not second_locked.wait(timeout=0.25)
            finally:
                allow_first_commit.set()
            refresh_future.result(timeout=10)
            assert revoke_future is not None
            revoke_future.result(timeout=10)

        with setup.cursor() as cur:
            cur.execute(pgsql.SQL(
                "SELECT token_id, revoked_at FROM {} WHERE family_id = %s"
            ).format(table), (family_id,))
            rows = cur.fetchall()
        assert {row[0] for row in rows} == {
            "old-refresh", "new-access", "new-refresh",
        }
        assert all(row[1] is not None for row in rows)
    finally:
        allow_first_commit.set()
        try:
            with setup.cursor() as cur:
                cur.execute(pgsql.SQL("DROP TABLE IF EXISTS {}").format(table))
            setup.commit()
        finally:
            setup.close()


def test_local_mcp_oauth_code_flow_uses_persisted_web_session_and_revokes():
    """真实 PostgreSQL 验证本地授权码、PKCE、introspection 与整组撤销。"""
    _require_local_test_databases()

    import base64
    import hashlib
    import re
    import secrets
    from types import SimpleNamespace
    from urllib.parse import parse_qs, urlparse

    import psycopg2
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.app.api.routes import mcp_oauth
    from backend.security import authorization
    from backend.security.local_jwt import hash_refresh_token

    issuer = "https://platform.integration.test"
    resource = "https://mcp.integration.test/mcp"
    resource_client_id = "mcp-resource-server"
    resource_secret = "integration-resource-server-secret"
    refresh_cookie = secrets.token_urlsafe(36)
    refresh_hash = hash_refresh_token(refresh_cookie)
    username = f"mcp{uuid.uuid4().hex[:17]}"
    user_id = None
    session_id = str(uuid.uuid4())
    client_id = None
    conn = psycopg2.connect(**MEMORY_DB_CONFIG)
    monkeypatch = pytest.MonkeyPatch()

    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO auth.users "
                "(username, password_hash, role, tenant_id, dept, status) "
                "VALUES (%s, %s, 'editor', %s, 'mcp-test', 1) RETURNING id",
                (username, "unused-integration-password-hash",
                 f"mcp-tenant-{uuid.uuid4().hex}"),
            )
            user_id = cur.fetchone()[0]
            cur.execute(
                "INSERT INTO auth.sessions "
                "(id, user_id, device_id, client_id, refresh_expires_at) "
                "VALUES (%s, %s, 'mcp-oauth-test', 'web', now() + interval '1 day')",
                (session_id, user_id),
            )
            cur.execute(
                "INSERT INTO auth.refresh_tokens "
                "(user_id, token_hash, device_id, expires_at, session_id) "
                "VALUES (%s, %s, 'mcp-oauth-test', now() + interval '1 day', %s)",
                (user_id, refresh_hash, session_id),
            )
        conn.commit()

        monkeypatch.setenv("ENVIRONMENT", "testing")
        monkeypatch.setenv("MCP_OAUTH_ISSUER_URL", issuer)
        monkeypatch.setenv("MCP_OAUTH_RESOURCE_URL", resource)
        monkeypatch.setenv("MCP_OAUTH_AUDIENCES", "")
        monkeypatch.setenv("MCP_OAUTH_REQUIRED_SCOPES", "mcp:tools")
        monkeypatch.setenv("MCP_OAUTH_CLIENT_ID", resource_client_id)
        monkeypatch.setenv("MCP_OAUTH_CLIENT_SECRET", resource_secret)
        monkeypatch.setenv("MCP_OAUTH_CLIENT_AUTH_METHOD", "client_secret_basic")
        for suffix in ("KNOWLEDGE", "DATA", "RESULTS"):
            monkeypatch.delenv(f"MCP_OAUTH_RESOURCE_URL_{suffix}", raising=False)
            monkeypatch.delenv(f"MCP_OAUTH_AUDIENCES_{suffix}", raising=False)
            monkeypatch.delenv(f"MCP_OAUTH_REQUIRED_SCOPES_{suffix}", raising=False)
        monkeypatch.setattr(
            authorization,
            "build_tool_authorization_context",
            lambda **_kwargs: SimpleNamespace(permission_codes={"mcp:test:read"}),
        )

        app = FastAPI()
        app.include_router(mcp_oauth.metadata_router)
        app.include_router(mcp_oauth.router)
        with TestClient(app, follow_redirects=False) as client:
            client.cookies.set("refresh_token_web", refresh_cookie)
            registration = client.post("/auth/oauth/register", json={
                "client_name": "PostgreSQL Integration Client",
                "redirect_uris": ["http://127.0.0.1:12345/callback"],
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"],
                "token_endpoint_auth_method": "none",
            })
            assert registration.status_code == 201
            client_id = registration.json()["client_id"]

            verifier = secrets.token_urlsafe(32)
            challenge = base64.urlsafe_b64encode(
                hashlib.sha256(verifier.encode("ascii")).digest()
            ).decode("ascii").rstrip("=")
            consent = client.get("/auth/oauth/authorize", params={
                "client_id": client_id,
                "redirect_uri": "http://127.0.0.1:54321/callback",
                "response_type": "code",
                "scope": "mcp:tools",
                "state": secrets.token_urlsafe(16),
                "resource": resource,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            })
            assert consent.status_code == 200
            assert f"当前授权账号：<b>{username}</b>" in consent.text
            request_id = re.search(
                r'name="request_id" value="([^"]+)"', consent.text,
            ).group(1)
            csrf = re.search(r'name="csrf" value="([^"]+)"', consent.text).group(1)
            granted = client.post("/auth/oauth/authorize", data={
                "request_id": request_id, "csrf": csrf, "decision": "approve",
            })
            assert granted.status_code == 303
            code = parse_qs(urlparse(granted.headers["location"]).query)["code"][0]
            issued = client.post("/auth/oauth/token", data={
                "grant_type": "authorization_code",
                "client_id": client_id,
                "code": code,
                "redirect_uri": "http://127.0.0.1:54321/callback",
                "resource": resource,
                "code_verifier": verifier,
            })
            assert issued.status_code == 200
            access_token = issued.json()["access_token"]
            basic = base64.b64encode(
                f"{resource_client_id}:{resource_secret}".encode("ascii")
            ).decode("ascii")
            introspected = client.post(
                "/auth/oauth/introspect", data={"token": access_token},
                headers={"Authorization": f"Basic {basic}"},
            )
            assert introspected.status_code == 200
            assert introspected.json()["active"] is True
            assert introspected.json()["sub"] == str(user_id)

            revoked = client.post("/auth/oauth/revoke", data={
                "client_id": client_id, "token": issued.json()["refresh_token"],
            })
            assert revoked.status_code == 200
            inactive = client.post(
                "/auth/oauth/introspect", data={"token": access_token},
                headers={"Authorization": f"Basic {basic}"},
            )
            assert inactive.json() == {"active": False}
    finally:
        monkeypatch.undo()
        conn.rollback()
        with conn.cursor() as cur:
            if client_id:
                cur.execute(
                    "DELETE FROM auth.mcp_oauth_tokens WHERE client_id = %s",
                    (client_id,),
                )
                cur.execute(
                    "DELETE FROM auth.mcp_oauth_authorization_codes WHERE client_id = %s",
                    (client_id,),
                )
                cur.execute(
                    "DELETE FROM auth.mcp_oauth_authorization_requests WHERE client_id = %s",
                    (client_id,),
                )
                cur.execute(
                    "DELETE FROM auth.mcp_oauth_clients WHERE client_id = %s",
                    (client_id,),
                )
            if user_id is not None:
                cur.execute("DELETE FROM auth.refresh_tokens WHERE user_id = %s", (user_id,))
                cur.execute("DELETE FROM auth.sessions WHERE id = %s", (session_id,))
                cur.execute("DELETE FROM auth.users WHERE id = %s", (user_id,))
        conn.commit()
        conn.close()


def test_result_reference_survives_new_process_and_enforces_owner():
    """一个进程创建的大结果引用可由另一进程读取，且仍按用户/租户拒绝。"""
    _require_local_test_databases()

    from backend.orchestration import result_refs

    payload = {
        "rows": [{"id": index, "value": f"row-{index}"} for index in range(30)],
    }
    tenant_id = f"mcp-ref-{uuid.uuid4().hex}"
    user_id = f"mcp-ref-{uuid.uuid4().hex}"
    reference = result_refs.maybe_offload(
        payload,
        capability="mcp.protocol.result.persistence_probe",
        tenant_id=tenant_id,
        user_id=user_id,
        threshold_bytes=1,
    )
    assert result_refs.is_result_ref(reference)
    ref_id = result_refs.ref_id_of(reference)

    child_code = """
import json
import sys
from backend.orchestration.result_refs import resolve_ref

ref_id, tenant_id, user_id = sys.argv[1:4]
payload = resolve_ref(ref_id, tenant_id, user_id, require_user_match=True)
print("__MCP_RESULT__" + json.dumps(
    payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
))
for requested_tenant, requested_user in (
    (tenant_id, "another-user"),
    ("another-tenant", user_id),
):
    try:
        resolve_ref(
            ref_id, requested_tenant, requested_user, require_user_match=True,
        )
    except PermissionError:
        print("__MCP_DENIED__")
    else:
        raise SystemExit(2)
"""
    try:
        child_env = os.environ.copy()
        child_env["PYTHONIOENCODING"] = "utf-8"
        result = subprocess.run(
            [sys.executable, "-c", child_code, ref_id, tenant_id, user_id],
            cwd=Path(__file__).resolve().parents[3],
            env=child_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )
        assert result.returncode == 0, "新进程读取 MCP 结果引用失败"
        result_lines = [
            line.removeprefix("__MCP_RESULT__")
            for line in result.stdout.splitlines()
            if line.startswith("__MCP_RESULT__")
        ]
        denied_count = result.stdout.splitlines().count("__MCP_DENIED__")
        assert len(result_lines) == 1
        assert json.loads(result_lines[0]) == payload
        assert denied_count == 2
    finally:
        with result_refs._memory_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM ai.task_result_refs WHERE id = %s",
                    (ref_id,),
                )


def test_task_delegated_credential_refreshes_and_clears_at_terminal():
    """加密任务凭证可跨进程读取、所有者恢复时更新并在终态清除。"""
    _require_local_test_databases()

    from backend.models.task import TaskStatus
    from backend.services import task_service

    task_id = str(uuid.uuid4())
    expired_task_id = str(uuid.uuid4())
    non_agent_task_id = str(uuid.uuid4())
    success_task_id = str(uuid.uuid4())
    cancelled_task_id = str(uuid.uuid4())
    task_ids = [
        task_id,
        expired_task_id,
        non_agent_task_id,
        success_task_id,
        cancelled_task_id,
    ]
    user_id = f"mcp-task-delegation-{uuid.uuid4().hex}"
    tenant_id = f"mcp-task-tenant-{uuid.uuid4().hex}"
    try:
        task_service.create_task(
            user_id,
            "delegation persistence probe",
            tenant_id=tenant_id,
            biz_type="agent_chat_long",
            extra_input={"product_id": "agent"},
            task_id=task_id,
        )
        task_service.store_task_delegated_credential(
            task_id,
            user_id,
            tenant_id,
            "enc:encrypted-probe",
            datetime.now(timezone.utc) + timedelta(minutes=5),
        )
        with pytest.raises(LookupError):
            task_service.store_task_delegated_credential(
                task_id,
                f"{user_id}-other",
                tenant_id,
                "enc:wrong-user",
                datetime.now(timezone.utc) + timedelta(minutes=5),
            )
        with pytest.raises(LookupError):
            task_service.store_task_delegated_credential(
                task_id,
                user_id,
                f"{tenant_id}-other",
                "enc:wrong-tenant",
                datetime.now(timezone.utc) + timedelta(minutes=5),
            )

        task_service.create_task(
            user_id,
            "non-Agent task delegation rejection probe",
            tenant_id=tenant_id,
            graph_name="rag_index",
            biz_type="rag_index",
            extra_input={"product_id": "agent"},
            task_id=non_agent_task_id,
        )
        with pytest.raises(LookupError):
            task_service.store_task_delegated_credential(
                non_agent_task_id,
                user_id,
                tenant_id,
                "enc:non-agent-probe",
                datetime.now(timezone.utc) + timedelta(minutes=5),
            )

        task_service.create_task(
            user_id,
            "expired delegation cleanup probe",
            tenant_id=tenant_id,
            biz_type="agent_chat_long",
            extra_input={"product_id": "agent"},
            task_id=expired_task_id,
        )
        task_service.store_task_delegated_credential(
            expired_task_id,
            user_id,
            tenant_id,
            "enc:expired-probe",
            datetime.now(timezone.utc) - timedelta(minutes=1),
        )
        assert task_service.cleanup_expired_task_delegated_credentials() >= 1
        assert task_service.get_task_delegated_credential(
            expired_task_id, user_id, tenant_id,
        ) is None

        child_code = """
import sys
from backend.services import task_service

task_id, user_id, tenant_id = sys.argv[1:4]
row = task_service.get_task_delegated_credential(task_id, user_id, tenant_id)
if row is None:
    raise SystemExit(2)
print("__TASK_CREDENTIAL__" + row[0])
for other_user, other_tenant in (("another-user", tenant_id), (user_id, "another-tenant")):
    if task_service.get_task_delegated_credential(task_id, other_user, other_tenant) is not None:
        raise SystemExit(3)
"""
        child_env = os.environ.copy()
        child_env["PYTHONIOENCODING"] = "utf-8"
        result = subprocess.run(
            [sys.executable, "-c", child_code, task_id, user_id, tenant_id],
            cwd=Path(__file__).resolve().parents[3],
            env=child_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )
        assert result.returncode == 0, "不同 Worker 未能安全读取任务凭证"
        assert result.stdout.splitlines().count(
            "__TASK_CREDENTIAL__enc:encrypted-probe",
        ) == 1

        task_service.update_status(task_id, TaskStatus.PAUSED)
        task_service.refresh_task_delegated_credential(
            task_id,
            user_id,
            tenant_id,
            "enc:refreshed-probe",
            datetime.now(timezone.utc) + timedelta(minutes=5),
        )
        refreshed = task_service.get_task_delegated_credential(
            task_id, user_id, tenant_id,
        )
        assert refreshed is not None
        assert refreshed[0] == "enc:refreshed-probe"

        # PAUSED 任务需先恢复到 RUNNING，再进入正常的失败终态。
        task_service.update_status(task_id, TaskStatus.RUNNING)
        task_service.update_status(task_id, TaskStatus.FAILED)
        assert task_service.get_task_delegated_credential(
            task_id, user_id, tenant_id,
        ) is None
        with pytest.raises(LookupError):
            task_service.store_task_delegated_credential(
                task_id,
                user_id,
                tenant_id,
                "enc:after-terminal-probe",
                datetime.now(timezone.utc) + timedelta(minutes=5),
            )

        for terminal_task_id, terminal_status in (
            (success_task_id, TaskStatus.SUCCESS),
            (cancelled_task_id, TaskStatus.CANCELLED),
        ):
            task_service.create_task(
                user_id,
                f"{terminal_status.value} delegation cleanup probe",
                tenant_id=tenant_id,
                biz_type="agent_chat_long",
                extra_input={"product_id": "agent"},
                task_id=terminal_task_id,
            )
            task_service.store_task_delegated_credential(
                terminal_task_id,
                user_id,
                tenant_id,
                f"enc:{terminal_status.value.lower()}-probe",
                datetime.now(timezone.utc) + timedelta(minutes=5),
            )
            task_service.update_status(terminal_task_id, TaskStatus.RUNNING)
            task_service.update_status(terminal_task_id, terminal_status)
            assert task_service.get_task_delegated_credential(
                terminal_task_id, user_id, tenant_id,
            ) is None

        with task_service._pooled_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM task_delegated_credentials "
                "WHERE task_id = ANY(%s)",
                ([uuid.UUID(item) for item in task_ids],),
            )
            assert cur.fetchone()[0] == 0
    finally:
        if task_ids:
            with task_service._pooled_conn() as conn, conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM tasks WHERE id = ANY(%s)",
                    ([uuid.UUID(item) for item in task_ids],),
                )
