"""客服 API-only smoke runner 的纯离线契约测试。"""

from __future__ import annotations

import copy
import hashlib
import io
import sys
import unittest
from contextlib import redirect_stdout
from urllib.error import URLError
from urllib.request import ProxyHandler
from unittest.mock import patch

import api_only_smoke as smoke


def _profile() -> dict:
    run_id = "cs-api-test-0001"
    return {
        "runId": run_id,
        "projectName": f"cs-api-acceptance-{run_id}",
        "release": {
            "sourceSha": "a" * 40,
            "backendImage": f"ghcr.io/acme/agent@sha256:{'1' * 64}",
            "gatewayConfigFileSha256": "b" * 64,
        },
        "tenant": {"tenantId": run_id},
        "namespaces": {
            "database": f"{run_id}-db",
            "cacheRedis": f"{run_id}-cache",
            "authRedis": f"{run_id}-auth",
            "queue": f"{run_id}-queue",
        },
        "host": {
            "cpuCores": 4,
            "memoryMiB": 8192,
            "availableMemoryMiB": 1024,
            "availableDiskMiB": 4096,
        },
        "endpoint": {"baseUrl": "http://127.0.0.1:4380/api"},
    }


def _attestation(profile: dict) -> dict:
    return {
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


def _conversation_manifest(profile: dict, conversation_id: str) -> dict:
    return {
        "schemaVersion": 1,
        "kind": "cs-api-only-synthetic-conversation",
        "runId": profile["runId"],
        "projectName": profile["projectName"],
        "sourceSha": profile["release"]["sourceSha"],
        "backendImage": profile["release"]["backendImage"],
        "gatewayConfigSha256": profile["release"]["gatewayConfigFileSha256"],
        "tenantId": profile["tenant"]["tenantId"],
        "conversationId": conversation_id,
        "attemptId": "attempt-0001",
        "customerUserIdSha256": hashlib.sha256(
            b"synthetic-user-customer"
        ).hexdigest(),
        "conversationStatus": "open",
        "handlingMode": "ai",
        "createdBy": "ConversationManager.create",
        "createdAt": "2026-12-07T00:00:00+00:00",
    }


class ApiOnlySmokeTests(unittest.TestCase):
    def test_default_mode_is_dry_run_even_with_valid_profile(self) -> None:
        profile = _profile()
        output = io.StringIO()
        with (
            patch.object(smoke.preflight, "validate_profile", return_value=[]),
            patch.object(smoke, "_read_json", return_value=profile),
            patch.object(smoke, "_request_json") as request,
            patch.object(sys, "argv", ["api_only_smoke.py", "--profile", "safe.json"]),
            redirect_stdout(output),
        ):
            result = smoke.main()

        self.assertEqual(0, result)
        self.assertIn("DRY-RUN", output.getvalue())
        request.assert_not_called()

    def test_refuses_unqualified_conversation_ids(self) -> None:
        self.assertTrue(smoke.validate_conversation_id("synthetic_123"))
        for value in ("", "short", "has/slash", "含中文字符", "a" * 129):
            with self.subTest(value=value):
                self.assertFalse(smoke.validate_conversation_id(value))

    def test_handoff_key_is_stable_opaque_and_within_api_limit(self) -> None:
        first = smoke.handoff_idempotency_key("run-1", "synthetic_123")
        second = smoke.handoff_idempotency_key("run-1", "synthetic_123")
        other = smoke.handoff_idempotency_key("run-1", "synthetic_456")

        self.assertEqual(first, second)
        self.assertNotEqual(first, other)
        self.assertLessEqual(len(first), 128)
        self.assertNotIn("synthetic_123", first)

    def test_attestation_must_match_isolated_profile(self) -> None:
        profile = _profile()
        attestation = _attestation(profile)
        self.assertEqual([], smoke.validate_attestation(attestation, profile))

        changed = copy.deepcopy(attestation)
        changed["production"] = True
        changed["publicFrontends"] = ["frontend-cs"]
        changed["namespaces"]["queue"] = "production-queue"
        errors = smoke.validate_attestation(changed, profile)
        self.assertIn("attestation.production", errors)
        self.assertIn("attestation.publicFrontends", errors)
        self.assertIn("attestation.namespaces", errors)

    def test_run_flow_blocks_before_login_without_all_synthetic_accounts(self) -> None:
        profile = _profile()
        credentials = {"customer": ("wrong-user", "synthetic-only")}
        with (
            patch.object(smoke.preflight, "validate_profile", return_value=[]),
            patch.object(smoke, "_login") as login,
        ):
            with self.assertRaisesRegex(
                smoke.SmokeError,
                "missing-synthetic-credentials:customer,supervisor,agent",
            ):
                smoke.run_flow(
                    profile,
                    _attestation(profile),
                    _conversation_manifest(profile, "synthetic_123"),
                    credentials,
                )
        login.assert_not_called()

    def test_run_flow_blocks_production_attestation_before_login(self) -> None:
        profile = _profile()
        attestation = _attestation(profile)
        attestation["production"] = True
        credentials = {
            role: (f"{profile['runId']}-{role}", "synthetic-only")
            for role in ("customer", "supervisor", "agent")
        }
        with (
            patch.object(smoke.preflight, "validate_profile", return_value=[]),
            patch.object(smoke, "_login") as login,
        ):
            with self.assertRaisesRegex(
                smoke.SmokeError,
                "attestation-blocked:attestation.production",
            ):
                smoke.run_flow(
                    profile,
                    attestation,
                    _conversation_manifest(profile, "synthetic_123"),
                    credentials,
                )
        login.assert_not_called()

    def test_request_sends_idempotency_key_without_redirect_or_proxy(self) -> None:
        class Response:
            headers = {"X-Trace-Id": "trace-synthetic"}

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self, _limit: int) -> bytes:
                return b'{"ok": true}'

        class Opener:
            calls = 0
            request = None

            def open(self, request, timeout):
                self.calls += 1
                self.request = request
                self.timeout = timeout
                return Response()

        opener = Opener()
        key = smoke.handoff_idempotency_key("run-1", "synthetic_123")
        with patch.object(smoke, "build_opener", return_value=opener) as factory:
            payload, trace_id = smoke._request_json(
                "http://127.0.0.1:4380/api",
                "web",
                "synthetic-token",
                "cs/conversations/synthetic_123/handoff",
                {},
                idempotency_key=key,
            )

        headers = {
            name.lower(): value
            for name, value in opener.request.header_items()
        }
        self.assertEqual({"ok": True}, payload)
        self.assertEqual("trace-synthetic", trace_id)
        self.assertEqual(1, opener.calls)
        self.assertEqual("POST", opener.request.get_method())
        self.assertEqual(key, headers["idempotency-key"])
        self.assertEqual("application/json", headers["content-type"])
        self.assertEqual(15, opener.timeout)
        handlers = factory.call_args.args
        self.assertTrue(any(isinstance(item, ProxyHandler) for item in handlers))
        self.assertTrue(
            any(isinstance(item, smoke.NoRedirectHandler) for item in handlers)
        )

    def test_transport_failure_is_not_retried_or_leaked(self) -> None:
        class FailingOpener:
            calls = 0

            def open(self, _request, timeout):
                self.calls += 1
                raise URLError("synthetic transport detail")

        opener = FailingOpener()
        with patch.object(smoke, "build_opener", return_value=opener):
            with self.assertRaisesRegex(smoke.SmokeError, "request-failed"):
                smoke._request_json(
                    "http://127.0.0.1:4380/api",
                    "web",
                    "synthetic-token",
                    "auth/login",
                    {"username": "synthetic", "password": "secret"},
                )
        self.assertEqual(1, opener.calls)

    def test_run_flow_uses_one_fresh_handoff_and_reads_message_twice(self) -> None:
        run_id = "cs-api-test-0001"
        conversation_id = "synthetic_123"
        profile = _profile()
        roles = {"customer": None, "supervisor": "supervisor", "agent": "agent"}
        calls = []
        history_reads = 0
        history_path = f"cs/conversations/my/{conversation_id}/messages"

        def login(_base_url, _run_id, role, _username, _password):
            return (
                f"token-{role}",
                {
                    "tenantId": run_id,
                    "csRole": roles[role],
                    "userId": "synthetic-user-customer",
                },
                f"trace-login-{role}",
            )

        def request(
            _base_url,
            _client,
            _token,
            path,
            body=None,
            *,
            idempotency_key=None,
        ):
            nonlocal history_reads
            calls.append((path, body, idempotency_key))
            if path == history_path:
                history_reads += 1
                if history_reads == 1:
                    return {
                        "conversation_id": conversation_id,
                        "handoff_state": "none",
                        "messages": [],
                    }, "trace-before"
                message = {
                    "message_id": "message-synthetic-1",
                    "content": smoke.SYNTHETIC_MESSAGE,
                }
                state = "closed" if history_reads == 4 else "human_active"
                return {
                    "conversation_id": conversation_id,
                    "handoff_state": state,
                    "handoff_meta": {
                        "handoff_id": "handoff-synthetic-1",
                        "handoff_state": state,
                    },
                    "messages": [message],
                }, f"trace-history-{history_reads}"
            if path == "cs/agents/me/status":
                return {
                    "agent_id": "agent-synthetic-1",
                    "status": "online",
                    "accepting": True,
                }, "trace-agent-status"
            if path == "cs/agents":
                return {
                    "agents": [
                        {"agent_id": "agent-synthetic-1", "transferable": True}
                    ]
                }, "trace-agent-list"
            if path.endswith("/handoff"):
                return {
                    "handoff_id": "handoff-synthetic-1",
                    "conversation_id": conversation_id,
                    "handoff_state": "waiting_human",
                    "reused": False,
                }, "trace-handoff"
            if path.endswith("/reassign"):
                if body.get("target_agent_id") == f"{run_id}-missing-agent":
                    raise smoke.SmokeError("http-409")
                return {
                    "handoff_id": "handoff-synthetic-1",
                    "conversation_id": conversation_id,
                    "agent_id": "agent-synthetic-1",
                    "handoff_state": "agent_offered",
                }, "trace-reassign"
            if path == "cs/agents/me/offers":
                return {
                    "items": [
                        {
                            "handoff_id": "handoff-synthetic-1",
                            "conversation_id": conversation_id,
                            "handoff_state": "agent_offered",
                            "assignment_version": 4,
                        }
                    ]
                }, "trace-offer"
            if path.endswith("/accept"):
                return {
                    "handoff_id": "handoff-synthetic-1",
                    "conversation_id": conversation_id,
                    "agent_id": "agent-synthetic-1",
                    "handoff_state": "human_active",
                }, "trace-accept"
            if path.endswith("/agent-messages"):
                return {
                    "message_id": "message-synthetic-1",
                    "sender_type": "human_agent",
                    "content": smoke.SYNTHETIC_MESSAGE,
                }, "trace-message"
            if path == f"cs/conversations/{conversation_id}":
                return {
                    "conversation_id": conversation_id,
                    "messages": [
                        {
                            "message_id": "message-synthetic-1",
                            "sender_type": "human_agent",
                            "content": smoke.SYNTHETIC_MESSAGE,
                            "trace_id": None,
                        }
                    ],
                }, "trace-detail"
            if path == f"cs/conversations/{conversation_id}/traces":
                return {"conversation_id": conversation_id, "traces": []}, "trace-list"
            if path == f"cs/conversations/{conversation_id}/close":
                return {
                    "conversation_id": conversation_id,
                    "handoff_state": "closed",
                }, "trace-close"
            raise AssertionError(f"unexpected API path: {path}")

        credentials = {
            role: (f"{run_id}-{role}", "synthetic-only")
            for role in roles
        }
        with (
            patch.object(smoke.preflight, "validate_profile", return_value=[]),
            patch.object(smoke, "_login", side_effect=login),
            patch.object(smoke, "_request_json", side_effect=request),
            patch.object(smoke.time, "sleep"),
        ):
            result = smoke.run_flow(
                profile,
                _attestation(profile),
                _conversation_manifest(profile, conversation_id),
                credentials,
                offer_wait_seconds=1,
            )

        handoff_calls = [call for call in calls if call[0].endswith("/handoff")]
        self.assertEqual(1, len(handoff_calls))
        self.assertEqual(
            smoke.handoff_idempotency_key(run_id, conversation_id),
            handoff_calls[0][2],
        )
        self.assertEqual(4, history_reads)
        self.assertTrue(result["persistedAfterSecondRead"])
        self.assertTrue(result["supervisorDatabaseReadback"])
        self.assertTrue(result["conversationTraceLinkageVerified"])
        self.assertTrue(result["invalidTargetRejected"])
        self.assertTrue(result["syntheticHandoffClosed"])
        self.assertEqual([], result["messageTraceIds"])
        self.assertEqual([], result["storedConversationTraceIds"])
        self.assertEqual(
            "request trace ids are per-call; business ids link the flow",
            result["traceCorrelation"],
        )
        self.assertIn(
            (f"cs/conversations/{conversation_id}/traces", None, None), calls
        )
        self.assertIn(
            (f"cs/conversations/{conversation_id}/close", {}, None), calls
        )
        self.assertEqual("PASS", result["status"])

    def test_trace_linkage_rejects_missing_or_extra_stored_trace(self) -> None:
        detail = {
            "conversation_id": "synthetic_123",
            "messages": [
                {
                    "message_id": "message-synthetic-1",
                    "sender_type": "human_agent",
                    "content": smoke.SYNTHETIC_MESSAGE,
                    "trace_id": "trace-business-1",
                }
            ],
        }
        response = {
            "conversation_id": "synthetic_123",
            "traces": [{"id": "trace-business-1"}],
        }
        self.assertEqual(
            (["trace-business-1"], ["trace-business-1"]),
            smoke.verify_trace_linkage(
                detail, response, "synthetic_123", "message-synthetic-1"
            ),
        )
        response["traces"] = []
        with self.assertRaisesRegex(
            smoke.SmokeError, "conversation-trace-database-linkage-mismatch"
        ):
            smoke.verify_trace_linkage(
                detail, response, "synthetic_123", "message-synthetic-1"
            )


if __name__ == "__main__":
    unittest.main()
