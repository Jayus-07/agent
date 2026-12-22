"""发布门禁应检查真实运行结果，并安全展示失败原因。"""

import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from backend.scripts import verify_release_gate as gate


def _authorization_server_metadata(issuer: str) -> dict:
    base = f"{issuer}/api/auth/oauth"
    return {
        "issuer": issuer,
        "authorization_endpoint": f"{base}/authorize",
        "token_endpoint": f"{base}/token",
        "registration_endpoint": f"{base}/register",
        "introspection_endpoint": f"{base}/introspect",
        "revocation_endpoint": f"{base}/revoke",
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "resource_parameter_supported": True,
    }


def _authorization_metadata_request(method, url, issuer):
    if method == "GET" and url.endswith("/.well-known/oauth-authorization-server"):
        return 200, json.dumps(_authorization_server_metadata(issuer))
    return None


def test_chat_captures_safe_error_code_and_requires_done(monkeypatch):
    body = (
        'event: error\ndata: {"code":"UPSTREAM_AUTH_FAILED",'
        '"message":"不得进入门禁详情"}\n\n'
    )
    monkeypatch.setattr(gate, "_request", lambda *_args, **_kwargs: (200, body))

    status, answer, nodes, error_code, done = gate.chat("token", "s", "q")

    assert (status, answer, nodes, error_code, done) == (
        200,
        "",
        [],
        "UPSTREAM_AUTH_FAILED",
        False,
    )


def test_chat_non_200_returns_complete_result_shape(monkeypatch):
    monkeypatch.setattr(gate, "_request", lambda *_args, **_kwargs: (503, ""))

    assert gate.chat("token", "s", "q") == (503, "", [], "", False)


def test_domain_gate_records_error_code_without_error_message(monkeypatch):
    monkeypatch.setattr(
        gate,
        "chat",
        lambda *_args, **_kwargs: (
            200,
            "",
            [],
            "UPSTREAM_AUTH_FAILED",
            False,
        ),
    )
    gate.DETAIL.clear()

    assert gate.g_domain("token", "g4", "q", None) is False
    assert "error=UPSTREAM_AUTH_FAILED" in gate.DETAIL["g4"]
    assert "不得进入门禁详情" not in gate.DETAIL["g4"]


def test_task_runtime_gate_requires_live_worker_and_agent_queue(monkeypatch):
    captured = {}

    def fake_run(command, **kwargs):
        captured["command"] = command
        captured["kwargs"] = kwargs
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps({"workers": 2, "agent_queue": True}),
            stderr="",
        )

    monkeypatch.setattr(gate.subprocess, "run", fake_run)
    gate.DETAIL.clear()

    assert gate.g10_task() is True
    assert captured["command"][:4] == ["docker", "exec", "agent-app-1", "python"]
    assert captured["kwargs"]["timeout"] == 30
    assert gate.DETAIL["g10"] == "workers_online=2 agent_queue=True"


def test_worker_probe_code_is_valid_python():
    compile(gate._celery_worker_probe_code(), "release-worker-probe", "exec")


def test_task_runtime_gate_fails_closed_without_agent_queue(monkeypatch):
    monkeypatch.setattr(
        gate.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0,
            stdout=json.dumps({"workers": 2, "agent_queue": False}),
            stderr="",
        ),
    )
    gate.DETAIL.clear()

    assert gate.g10_task() is False
    assert gate.DETAIL["g10"] == "workers_online=2 agent_queue=False"


def test_model_gate_counts_only_recent_live_chat_probes():
    now = datetime(2026, 11, 13, tzinfo=timezone.utc)
    rows = [
        {
            "modelKind": "chat",
            "probeMode": "live_call",
            "status": "healthy",
            "lastCheckedAt": "2026-11-12T23:00:00Z",
        },
        {
            "modelKind": "chat",
            "probeMode": "live_call",
            "status": "healthy",
            "lastCheckedAt": "2026-11-11T22:00:00Z",
        },
        {
            "modelKind": "embedding",
            "probeMode": "live_call",
            "status": "healthy",
            "lastCheckedAt": "2026-11-12T23:00:00Z",
        },
        {
            "modelKind": "chat",
            "probeMode": "live_call",
            "status": "auth_failed",
            "lastCheckedAt": "2026-11-12T23:00:00Z",
        },
    ]

    assert gate._fresh_healthy_chat_models(rows, now=now) == 1


def test_model_gate_requires_fresh_healthy_chat_probe(monkeypatch):
    checked = datetime.now(timezone.utc).isoformat()
    monkeypatch.setattr(
        gate,
        "_request",
        lambda *_args, **_kwargs: (
            200,
            json.dumps({"items": [{
                "role": "main",
                "effectiveModel": "active-chat-model",
                "available": True,
                "health": {
                    "probeMode": "live_call",
                    "status": "healthy",
                    "lastCheckedAt": checked,
                },
            }]}),
        ),
    )
    gate.DETAIL.clear()

    assert gate.g11_model("editor-token") is True
    assert "main_configured=True" in gate.DETAIL["g11"]
    assert "recent_live_probe=True" in gate.DETAIL["g11"]


def test_model_gate_rejects_healthy_unbound_model(monkeypatch):
    checked = datetime.now(timezone.utc).isoformat()
    monkeypatch.setattr(
        gate,
        "_request",
        lambda *_args, **_kwargs: (
            200,
            json.dumps({"items": [
                {
                    "role": "main",
                    "effectiveModel": "active-chat-model",
                    "available": True,
                    "health": {
                        "probeMode": "live_call",
                        "status": "auth_failed",
                        "lastCheckedAt": checked,
                    },
                },
                {
                    "role": "fallback",
                    "effectiveModel": "unbound-healthy-model",
                    "available": True,
                    "health": {
                        "probeMode": "live_call",
                        "status": "healthy",
                        "lastCheckedAt": checked,
                    },
                },
            ]}),
        ),
    )
    gate.DETAIL.clear()

    assert gate.g11_model("editor-token") is False
    assert "recent_live_probe=False" in gate.DETAIL["g11"]


def test_observability_gate_uses_configured_prometheus_url(monkeypatch):
    seen_requests = []

    def fake_request(method, url, **kwargs):
        seen_requests.append((method, url, kwargs))
        if url.endswith("/metrics"):
            return 200, "routing_domain_total 1\nchat_request_total 1\n"
        return 200, json.dumps({
            "data": {"activeTargets": [{"health": "up"}]}
        })

    monkeypatch.setenv("PROMETHEUS_URL", "https://metrics.example/prom/")
    monkeypatch.setenv("PROMETHEUS_BEARER_TOKEN", "prometheus-test-token")
    monkeypatch.setattr(gate, "_request", fake_request)
    gate.DETAIL.clear()

    assert gate.g12_observability() is True
    assert seen_requests[-1][0:2] == (
        "GET",
        "https://metrics.example/prom/api/v1/targets?state=active"
    )
    assert seen_requests[-1][2]["include_platform_api_key"] is False
    assert seen_requests[-1][2]["headers"] == {
        "Authorization": "Bearer prometheus-test-token"
    }
    assert "metrics.example" not in gate.DETAIL["g12"]


def test_observability_gate_rejects_invalid_prometheus_url(monkeypatch):
    monkeypatch.setenv("PROMETHEUS_URL", "file:///tmp/metrics")
    monkeypatch.setattr(
        gate,
        "_request",
        lambda *_args, **_kwargs: (200, "routing_domain_total chat_request_total"),
    )
    gate.DETAIL.clear()

    assert gate.g12_observability() is False
    assert gate.DETAIL["g12"] == "metrics=200 prometheus_configured=false"


def test_observability_gate_rejects_prometheus_token_over_http(monkeypatch):
    monkeypatch.setenv("PROMETHEUS_URL", "http://metrics.example")
    monkeypatch.setenv("PROMETHEUS_BEARER_TOKEN", "prometheus-test-token")
    monkeypatch.setattr(
        gate,
        "_request",
        lambda *_args, **_kwargs: (
            200,
            "routing_domain_total chat_request_total",
        ),
    )
    gate.DETAIL.clear()

    assert gate.g12_observability() is False
    assert gate.DETAIL["g12"] == "metrics=200 prometheus_auth_requires_https=true"


def test_request_separates_platform_and_prometheus_authentication(monkeypatch):
    captured = []

    class FakeResponse:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def read(self):
            return b"ok"

    def fake_urlopen(request, timeout):
        captured.append((request, timeout))
        return FakeResponse()

    monkeypatch.setenv("API_KEY", "platform-secret")
    monkeypatch.setattr(gate.urllib.request, "urlopen", fake_urlopen)

    status, body = gate._request(
        "GET",
        "https://metrics.example/api/v1/targets",
        headers={"Authorization": "Bearer prometheus-secret"},
        include_platform_api_key=False,
        timeout=15,
    )

    assert (status, body) == (200, "ok")
    request, timeout = captured[0]
    assert timeout == 15
    assert request.get_header("Authorization") == "Bearer prometheus-secret"
    assert request.get_header("X-api-key") is None

    status, body = gate._request("GET", "http://127.0.0.1:8000/health")

    assert (status, body) == (200, "ok")
    assert captured[1][0].get_header("X-api-key") == "platform-secret"


def test_domain_gate_cs_entry_uses_customer_service_stream(monkeypatch):
    """Gate7 语义（2026-11-21）：客服域经专属入口验证。

    产品身份由注册路径决定：/chat/stream → public（域节点不可达），
    /chat/customer-service/stream → customer_service（域锁入口）。
    """
    captured = {}

    def fake_chat(token, session, question, **kwargs):
        captured["kwargs"] = kwargs
        return 200, "回答内容足够长可以过关", ["router", "cs_graph_node"], "", True

    monkeypatch.setattr(gate, "chat", fake_chat)
    gate.DETAIL.clear()

    assert gate.g_domain(
        "token", "g7", "帮我查一下订单物流", "cs_graph_node",
        cs_entry=True,
    ) is True
    assert captured["kwargs"]["cs_entry"] is True
    assert "entry=cs" in gate.DETAIL["g7"]


def test_chat_cs_entry_targets_customer_service_stream(monkeypatch):
    """cs_entry=True 时 URL 必须指向客服专属路径（产品身份靠路径判定）。"""
    captured = {}

    def fake_request(method, url, **kwargs):
        captured["url"] = url
        return 503, ""

    monkeypatch.setattr(gate, "_request", fake_request)

    gate.chat("token", "s", "q", cs_entry=True)

    assert captured["url"].endswith("/chat/customer-service/stream")


def test_chat_default_entry_targets_public_stream(monkeypatch):
    captured = {}

    def fake_request(method, url, **kwargs):
        captured["url"] = url
        return 503, ""

    monkeypatch.setattr(gate, "_request", fake_request)

    gate.chat("token", "s", "q")

    assert captured["url"].endswith("/chat/stream")
    assert "customer-service" not in captured["url"]


def test_g8_travel_direct_requires_done_with_ok_status(monkeypatch):
    """Gate8 语义（2026-11-21）：旅游域经专属直达流验证。

    产品路由按路径判定（/chat/stream → public，域节点不可达）；Gate8
    改走旅游页现役 V2 规划流 /api/travel/v2/plan/stream（V1 /plan/stream
    已退役且整组路由未挂载，生产实测 404），断言 done 终帧且 status 非 failed。
    """
    captured = {}

    def fake_request(method, url, **kwargs):
        captured["url"] = url
        return 200, (
            'event: ping\ndata: {"event":"ping"}\n\n'
            'event: done\ndata: {"event":"done","status":"success",'
            '"result":{"result_kind":"plan"}}\n\n'
        )

    monkeypatch.setattr(gate, "_request", fake_request)
    gate.DETAIL.clear()

    assert gate.g8_travel_direct("token") is True
    assert "status=success" in gate.DETAIL["g8"]
    assert captured["url"].endswith("/api/travel/v2/plan/stream")


def test_g8_travel_direct_fails_on_error_frame(monkeypatch):
    body = (
        'event: done\ndata: {"event":"done","status":"failed"}\n\n'
        'event: error\ndata: {"event":"error","error_type":"plan_failed"}\n\n'
    )
    monkeypatch.setattr(gate, "_request", lambda *_args, **_kwargs: (200, body))
    gate.DETAIL.clear()

    assert gate.g8_travel_direct("token") is False
    assert "error=plan_failed" in gate.DETAIL["g8"]


def test_g8_travel_direct_fails_without_done(monkeypatch):
    body = 'event: ping\ndata: {"event":"ping"}\n\n'
    monkeypatch.setattr(gate, "_request", lambda *_args, **_kwargs: (200, body))
    gate.DETAIL.clear()

    assert gate.g8_travel_direct("token") is False


def test_g8_travel_direct_fails_on_non_200(monkeypatch):
    monkeypatch.setattr(
        gate, "_request", lambda *_args, **_kwargs: (503, ""),
    )
    gate.DETAIL.clear()

    assert gate.g8_travel_direct("token") is False
    assert "http=503" in gate.DETAIL["g8"]


@pytest.mark.parametrize(
    ("active_services", "allow_transition"),
    (
        ("mcp-knowledge\nmcp-data\nmcp-results\n", False),
        ("mcp-knowledge\nmcp-data\nmcp-results\nmcp-service\n", True),
    ),
    ids=("strict-domains", "legacy-service-during-transition"),
)
def test_mcp_gate_checks_active_domains_and_unauthenticated_challenge(
    monkeypatch, active_services, allow_transition,
):
    monkeypatch.setenv("COMPOSE_PROFILES", "mcp-domains")
    monkeypatch.setenv("MCP_OAUTH_ISSUER_URL", "https://platform.example.test/")
    monkeypatch.setenv(
        "MCP_OAUTH_RESOURCE_URL_KNOWLEDGE",
        "https://mcp.example.test/mcp/domains/knowledge",
    )
    monkeypatch.setenv(
        "MCP_OAUTH_RESOURCE_URL_DATA",
        "https://mcp.example.test/mcp/domains/data",
    )
    monkeypatch.setenv(
        "MCP_OAUTH_RESOURCE_URL_RESULTS",
        "https://mcp.example.test/mcp/domains/results",
    )
    monkeypatch.setattr(
        gate.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0,
            stdout=active_services,
        ),
    )
    requests = []

    def fake_request(method, url, **kwargs):
        requests.append((method, url, kwargs))
        as_metadata = _authorization_metadata_request(
            method, url, "https://platform.example.test",
        )
        if as_metadata:
            return as_metadata
        path = url.removeprefix(gate.GATEWAY)
        if method == "GET":
            resource_path = path.removeprefix(
                "/.well-known/oauth-protected-resource"
            )
            return 200, json.dumps({
                "resource": f"https://mcp.example.test{resource_path}",
                "authorization_servers": ["https://platform.example.test"],
            })
        metadata_path = f"/.well-known/oauth-protected-resource{path}"
        response = (401, "")
        if not kwargs.get("return_headers"):
            return response
        return (*response, {
            "WWW-Authenticate": (
                f'Bearer resource_metadata="https://mcp.example.test'
                f'{metadata_path}"'
            ),
        })

    monkeypatch.setattr(gate, "_request", fake_request)
    gate.DETAIL.clear()

    assert gate.g13_mcp(
        allow_legacy_mcp_during_transition=allow_transition,
    ) is True
    assert len(requests) == 10
    assert all(item[2]["include_platform_api_key"] is False for item in requests)
    invalid_bearer_headers = [
        item[2]["headers"]["Authorization"]
        for item in requests
        if item[0] == "POST" and "Authorization" in item[2]["headers"]
    ]
    assert len(invalid_bearer_headers) == 3
    assert all(
        value.startswith("Bearer mcp-release-gate-invalid-")
        for value in invalid_bearer_headers
    )
    for domain in ("knowledge", "data", "results"):
        assert (
            f"{domain}:metadata=200 unauth=401 challenge=True invalid_token=401"
            in gate.DETAIL["g13"]
        )


def test_mcp_gate_rejects_incomplete_local_authorization_server_metadata(monkeypatch):
    issuer = "https://platform.example.test"
    monkeypatch.setenv("COMPOSE_PROFILES", "")
    monkeypatch.setenv("MCP_OAUTH_ISSUER_URL", issuer)
    monkeypatch.setattr(
        gate.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0, stdout="mcp-service\n",
        ),
    )
    requests = []

    def fake_request(method, url, **kwargs):
        requests.append((method, url))
        metadata = _authorization_server_metadata(issuer)
        metadata["code_challenge_methods_supported"] = ["plain"]
        return 200, json.dumps(metadata)

    monkeypatch.setattr(gate, "_request", fake_request)
    gate.DETAIL.clear()

    assert gate.g13_mcp() is False
    assert gate.DETAIL["g13"] == "authorization_server_metadata=200:invalid_contract"
    assert len(requests) == 1


def test_mcp_gate_fails_if_a_running_route_does_not_enforce_oauth(monkeypatch):
    monkeypatch.setenv("COMPOSE_PROFILES", "mcp-domains")
    monkeypatch.setenv("MCP_OAUTH_ISSUER_URL", "https://platform.example.test")
    monkeypatch.setenv(
        "MCP_OAUTH_RESOURCE_URL_KNOWLEDGE",
        "https://mcp.example.test/mcp/domains/knowledge",
    )
    monkeypatch.setenv(
        "MCP_OAUTH_RESOURCE_URL_DATA",
        "https://mcp.example.test/mcp/domains/data",
    )
    monkeypatch.setenv(
        "MCP_OAUTH_RESOURCE_URL_RESULTS",
        "https://mcp.example.test/mcp/domains/results",
    )
    monkeypatch.setattr(
        gate.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0,
            stdout="mcp-knowledge\nmcp-data\nmcp-results\n",
        ),
    )

    def fake_request(method, url, **kwargs):
        as_metadata = _authorization_metadata_request(
            method, url, "https://platform.example.test",
        )
        if as_metadata:
            return as_metadata
        if method == "GET":
            return 200, json.dumps({
                "resource": "https://mcp.example.test/mcp/domains/knowledge",
                "authorization_servers": ["https://platform.example.test"],
            })
        response = (200, "tools were exposed")
        return (*response, {}) if kwargs.get("return_headers") else response

    monkeypatch.setattr(gate, "_request", fake_request)
    gate.DETAIL.clear()

    assert gate.g13_mcp() is False
    assert "unauth=200 challenge=False invalid_token=200" in gate.DETAIL["g13"]


@pytest.mark.parametrize(
    "active_services",
    (
        "mcp-knowledge\nmcp-data\n",
        "mcp-knowledge\nmcp-data\nmcp-results\nmcp-service\n",
    ),
    ids=("missing-domain", "unexpected-compatibility-service"),
)
def test_mcp_gate_rejects_production_topology_mismatch(
    monkeypatch, active_services
):
    monkeypatch.setenv("COMPOSE_PROFILES", "mcp-domains")
    monkeypatch.setattr(
        gate.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0,
            stdout=active_services,
        ),
    )
    monkeypatch.setattr(
        gate,
        "_request",
        lambda *_args, **_kwargs: pytest.fail("topology must fail before HTTP"),
    )
    gate.DETAIL.clear()

    assert gate.g13_mcp() is False
    assert "mcp_topology_mismatch:" in gate.DETAIL["g13"]


@pytest.mark.parametrize(
    "challenge_hosts",
    [
        ("attacker.example.test",),
        ("mcp.example.test", "attacker.example.test"),
    ],
    ids=("unexpected-host", "ambiguous-duplicate"),
)
def test_mcp_gate_rejects_unexpected_challenge_metadata(monkeypatch, challenge_hosts):
    monkeypatch.setenv("MCP_OAUTH_ISSUER_URL", "https://platform.example.test")
    monkeypatch.setenv("MCP_OAUTH_RESOURCE_URL", "https://mcp.example.test/mcp")
    monkeypatch.setattr(
        gate.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0,
            stdout="mcp-service\n",
        ),
    )

    def fake_request(method, url, **kwargs):
        as_metadata = _authorization_metadata_request(
            method, url, "https://platform.example.test",
        )
        if as_metadata:
            return as_metadata
        path = url.removeprefix(gate.GATEWAY)
        if method == "GET":
            resource_path = path.removeprefix(
                "/.well-known/oauth-protected-resource"
            )
            return 200, json.dumps({
                "resource": f"https://mcp.example.test{resource_path}",
                "authorization_servers": ["https://platform.example.test"],
            })
        metadata_path = f"/.well-known/oauth-protected-resource{path}"
        metadata_references = ", ".join(
            f'resource_metadata="https://{host}{metadata_path}"'
            for host in challenge_hosts
        )
        response = (401, "")
        if not kwargs.get("return_headers"):
            return response
        return (*response, {
            "WWW-Authenticate": f"Bearer {metadata_references}",
        })

    monkeypatch.setattr(gate, "_request", fake_request)
    gate.DETAIL.clear()

    assert gate.g13_mcp() is False
    assert "unauth=401 challenge=False invalid_token=401" in gate.DETAIL["g13"]


def test_mcp_gate_fails_when_oauth_introspection_is_unavailable(monkeypatch):
    monkeypatch.setenv("MCP_OAUTH_ISSUER_URL", "https://platform.example.test")
    monkeypatch.setenv("MCP_OAUTH_RESOURCE_URL", "https://mcp.example.test/mcp")
    monkeypatch.setattr(
        gate.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0,
            stdout="mcp-service\n",
        ),
    )

    def fake_request(method, url, **kwargs):
        as_metadata = _authorization_metadata_request(
            method, url, "https://platform.example.test",
        )
        if as_metadata:
            return as_metadata
        path = url.removeprefix(gate.GATEWAY)
        if method == "GET":
            resource_path = path.removeprefix(
                "/.well-known/oauth-protected-resource"
            )
            return 200, json.dumps({
                "resource": f"https://mcp.example.test{resource_path}",
                "authorization_servers": ["https://platform.example.test"],
            })
        if "Authorization" in kwargs.get("headers", {}):
            return 503, "authorization service unavailable"
        metadata_path = f"/.well-known/oauth-protected-resource{path}"
        return 401, "", {
            "WWW-Authenticate": (
                f'Bearer resource_metadata="https://mcp.example.test'
                f'{metadata_path}"'
            ),
        }

    monkeypatch.setattr(gate, "_request", fake_request)
    gate.DETAIL.clear()

    assert gate.g13_mcp() is False
    assert "invalid_token=503" in gate.DETAIL["g13"]


def test_mcp_gate_fails_when_no_mcp_service_is_running(monkeypatch):
    monkeypatch.setattr(
        gate.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(returncode=0, stdout="app\n"),
    )
    gate.DETAIL.clear()

    assert gate.g13_mcp() is False
    assert gate.DETAIL["g13"] == "running_mcp_services=none"


def test_mcp_gate_rejects_resource_or_issuer_drift(monkeypatch):
    monkeypatch.setenv("MCP_OAUTH_ISSUER_URL", "https://platform.expected.test")
    monkeypatch.setenv("MCP_OAUTH_RESOURCE_URL", "https://mcp.example.test/mcp")
    monkeypatch.setattr(
        gate.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0,
            stdout="mcp-service\n",
        ),
    )
    def fake_request(method, url, **kwargs):
        as_metadata = _authorization_metadata_request(
            method, url, "https://platform.expected.test",
        )
        if as_metadata:
            return as_metadata
        return 200, json.dumps({
            "resource": "https://other.example.test/mcp",
            "authorization_servers": ["https://other-platform.example.test"],
        })

    monkeypatch.setattr(gate, "_request", fake_request)
    gate.DETAIL.clear()

    assert gate.g13_mcp() is False
    assert "metadata=invalid_contract" in gate.DETAIL["g13"]
