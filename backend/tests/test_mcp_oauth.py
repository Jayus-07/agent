"""标准 MCP OAuth 资源服务器与用户身份传递测试。"""
from __future__ import annotations

import asyncio
import json
import time
from urllib.parse import parse_qs

import httpx
import pytest
from fastapi.testclient import TestClient

from mcp_servers.manager import MCPManager, MCPServer
from mcp_servers.oauth import (
    MCPAuthorizationUnavailableError,
    MCPOAuthConfig,
    OAuthIntrospectionVerifier,
    get_verified_identity,
    protocol_auth_mode,
)
from mcp_servers.protocol_app import build_protocol_app

_ISSUER = "https://idp.example.test"
_RESOURCE = "https://mcp.example.test/mcp"
_AUDIENCE = "agent-platform-mcp"


def _oauth_config(ca_bundle: str | None = None) -> MCPOAuthConfig:
    return MCPOAuthConfig(
        issuer_url=_ISSUER,
        resource_url=_RESOURCE,
        introspection_url=f"{_ISSUER}/introspect",
        client_id="mcp-resource-server",
        client_secret="test-secret",
        audience=(_AUDIENCE,),
        required_scopes=("mcp:tools",),
        ca_bundle=ca_bundle,
    )


def _claims(**overrides):
    data = {
        "active": True,
        "iss": _ISSUER,
        "aud": [_AUDIENCE],
        "sub": "user-42",
        "tenant_id": "tenant-a",
        "client_id": "desktop-client",
        "scope": "mcp:tools sql.read",
        "roles": ["editor"],
        "permissions": ["sql.read"],
        "dept": "sales",
        "exp": int(time.time()) + 900,
    }
    data.update(overrides)
    return data


def _verifier_for(payload: dict, config: MCPOAuthConfig | None = None):
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/introspect"
        form = parse_qs((await request.aread()).decode())
        assert form["token"] == ["user-access-token"]
        return httpx.Response(200, json=payload)

    return OAuthIntrospectionVerifier(
        config or _oauth_config(), transport=httpx.MockTransport(handler),
    )


def test_protocol_auth_mode_requires_oauth_in_production(monkeypatch):
    monkeypatch.delenv("MCP_PROTOCOL_AUTH_MODE", raising=False)
    assert protocol_auth_mode("testing") == "api_key"
    assert protocol_auth_mode("production") == "oauth"
    monkeypatch.setenv("MCP_PROTOCOL_AUTH_MODE", "api_key")
    with pytest.raises(RuntimeError, match="必须使用 OAuth"):
        protocol_auth_mode("production")


def test_oauth_ca_bundle_is_optional_and_requires_existing_absolute_file(
    monkeypatch, tmp_path,
):
    from mcp_servers.oauth import load_oauth_config

    monkeypatch.setenv("MCP_SERVER_DOMAIN", "all")
    monkeypatch.setenv("MCP_OAUTH_ISSUER_URL", _ISSUER)
    monkeypatch.setenv("MCP_OAUTH_RESOURCE_URL", _RESOURCE)
    monkeypatch.setenv("MCP_OAUTH_INTROSPECTION_URL", f"{_ISSUER}/introspect")
    monkeypatch.setenv("MCP_OAUTH_CLIENT_ID", "mcp-resource-server")
    monkeypatch.setenv("MCP_OAUTH_CLIENT_SECRET", "test-secret")
    monkeypatch.setenv("MCP_OAUTH_AUDIENCES", _AUDIENCE)
    monkeypatch.setenv("MCP_OAUTH_REQUIRED_SCOPES", "mcp:tools")
    monkeypatch.delenv("MCP_OAUTH_CA_BUNDLE", raising=False)

    assert load_oauth_config("testing").ca_bundle is None

    ca_bundle = tmp_path / "local-idp-ca.pem"
    ca_bundle.write_text("test-only-certificate-path", encoding="ascii")
    monkeypatch.setenv("MCP_OAUTH_CA_BUNDLE", str(ca_bundle))
    assert load_oauth_config("testing").ca_bundle == str(ca_bundle)

    monkeypatch.setenv("MCP_OAUTH_CA_BUNDLE", "relative/ca.pem")
    with pytest.raises(RuntimeError, match="存在的绝对 CA 文件"):
        load_oauth_config("testing")


def test_introspection_uses_explicit_ca_without_trusting_proxy_environment(
    monkeypatch, tmp_path,
):
    captured = {}

    class CapturingAsyncClient:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(
        "mcp_servers.oauth.httpx.AsyncClient", CapturingAsyncClient,
    )
    ca_bundle = str(tmp_path / "ca.pem")

    OAuthIntrospectionVerifier(_oauth_config(ca_bundle))

    assert captured["verify"] == ca_bundle
    assert captured["trust_env"] is False
    assert captured["follow_redirects"] is False


def test_introspection_keeps_default_tls_verification_without_ca_override(
    monkeypatch,
):
    captured = {}

    class CapturingAsyncClient:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(
        "mcp_servers.oauth.httpx.AsyncClient", CapturingAsyncClient,
    )

    OAuthIntrospectionVerifier(_oauth_config())

    assert captured["verify"] is True
    assert captured["trust_env"] is False
    assert captured["follow_redirects"] is False


@pytest.mark.parametrize(
    ("domain", "resource_path", "expected_scopes"),
    [
        ("all", "/mcp", ("mcp:tools",)),
        ("knowledge", "/mcp/domains/knowledge", ("mcp:knowledge",)),
        ("data", "/mcp/domains/data", ("mcp:data",)),
        ("results", "/mcp/domains/results", ("mcp:results",)),
    ],
)
def test_oauth_resource_path_matches_selected_server_domain(
    monkeypatch, domain, resource_path, expected_scopes,
):
    from mcp_servers.oauth import load_oauth_config

    monkeypatch.setenv("MCP_SERVER_DOMAIN", domain)
    monkeypatch.setenv("MCP_OAUTH_ISSUER_URL", _ISSUER)
    monkeypatch.setenv("MCP_OAUTH_RESOURCE_URL", f"https://mcp.example.test{resource_path}")
    monkeypatch.setenv("MCP_OAUTH_INTROSPECTION_URL", f"{_ISSUER}/introspect")
    monkeypatch.setenv("MCP_OAUTH_CLIENT_ID", "mcp-resource-server")
    monkeypatch.setenv("MCP_OAUTH_CLIENT_SECRET", "test-secret")
    monkeypatch.setenv("MCP_OAUTH_AUDIENCES", "agent-platform-mcp")
    monkeypatch.setenv("MCP_OAUTH_REQUIRED_SCOPES", "mcp:tools")
    for suffix in ("KNOWLEDGE", "DATA", "RESULTS"):
        monkeypatch.delenv(f"MCP_OAUTH_REQUIRED_SCOPES_{suffix}", raising=False)

    config = load_oauth_config("testing")

    assert config.resource_url.endswith(resource_path)
    assert config.required_scopes == expected_scopes


def test_domain_oauth_scopes_can_be_overridden_without_using_broad_scope(monkeypatch):
    from mcp_servers.oauth import load_oauth_config

    monkeypatch.setenv("MCP_SERVER_DOMAIN", "data")
    monkeypatch.setenv("MCP_OAUTH_ISSUER_URL", _ISSUER)
    monkeypatch.setenv(
        "MCP_OAUTH_RESOURCE_URL",
        "https://mcp.example.test/mcp/domains/data",
    )
    monkeypatch.setenv("MCP_OAUTH_INTROSPECTION_URL", f"{_ISSUER}/introspect")
    monkeypatch.setenv("MCP_OAUTH_CLIENT_ID", "mcp-resource-server")
    monkeypatch.setenv("MCP_OAUTH_CLIENT_SECRET", "test-secret")
    monkeypatch.setenv("MCP_OAUTH_AUDIENCES", "agent-platform-mcp")
    monkeypatch.setenv("MCP_OAUTH_REQUIRED_SCOPES", "mcp:tools")
    monkeypatch.setenv(
        "MCP_OAUTH_REQUIRED_SCOPES_DATA", "mcp:data:query mcp:catalog:read",
    )

    config = load_oauth_config("testing")

    assert config.required_scopes == ("mcp:data:query", "mcp:catalog:read")


@pytest.mark.parametrize("scope_value", ["mcp:knowledge", "sql.read"])
def test_all_domain_requires_explicit_full_tool_scope(monkeypatch, scope_value):
    from mcp_servers.oauth import load_oauth_config

    monkeypatch.setenv("MCP_SERVER_DOMAIN", "all")
    monkeypatch.setenv("MCP_OAUTH_ISSUER_URL", _ISSUER)
    monkeypatch.setenv("MCP_OAUTH_RESOURCE_URL", _RESOURCE)
    monkeypatch.setenv("MCP_OAUTH_INTROSPECTION_URL", f"{_ISSUER}/introspect")
    monkeypatch.setenv("MCP_OAUTH_CLIENT_ID", "mcp-resource-server")
    monkeypatch.setenv("MCP_OAUTH_CLIENT_SECRET", "test-secret")
    monkeypatch.setenv("MCP_OAUTH_AUDIENCES", "agent-platform-mcp")
    monkeypatch.setenv("MCP_OAUTH_REQUIRED_SCOPES", scope_value)

    with pytest.raises(RuntimeError, match="必须包含全域 scope mcp:tools"):
        load_oauth_config("testing")


@pytest.mark.parametrize(
    "scope_value",
    ["mcp:tools", "mcp:data:query mcp:tools", "MCP:TOOLS"],
)
def test_domain_oauth_scopes_reject_broad_compatibility_scope(
    monkeypatch, scope_value,
):
    from mcp_servers.oauth import load_oauth_config

    monkeypatch.setenv("MCP_SERVER_DOMAIN", "data")
    monkeypatch.setenv("MCP_OAUTH_ISSUER_URL", _ISSUER)
    monkeypatch.setenv(
        "MCP_OAUTH_RESOURCE_URL",
        "https://mcp.example.test/mcp/domains/data",
    )
    monkeypatch.setenv("MCP_OAUTH_INTROSPECTION_URL", f"{_ISSUER}/introspect")
    monkeypatch.setenv("MCP_OAUTH_CLIENT_ID", "mcp-resource-server")
    monkeypatch.setenv("MCP_OAUTH_CLIENT_SECRET", "test-secret")
    monkeypatch.setenv("MCP_OAUTH_AUDIENCES", "agent-platform-mcp")
    monkeypatch.setenv("MCP_OAUTH_REQUIRED_SCOPES_DATA", scope_value)

    with pytest.raises(RuntimeError, match="不能包含全域 scope mcp:tools"):
        load_oauth_config("testing")


@pytest.mark.parametrize("scope_value", ["mcp:knowledge", "mcp:knowledge:read"])
def test_domain_oauth_config_rejects_foreign_domain_scope(monkeypatch, scope_value):
    from mcp_servers.oauth import load_oauth_config

    monkeypatch.setenv("MCP_SERVER_DOMAIN", "data")
    monkeypatch.setenv("MCP_OAUTH_ISSUER_URL", _ISSUER)
    monkeypatch.setenv(
        "MCP_OAUTH_RESOURCE_URL",
        "https://mcp.example.test/mcp/domains/data",
    )
    monkeypatch.setenv("MCP_OAUTH_INTROSPECTION_URL", f"{_ISSUER}/introspect")
    monkeypatch.setenv("MCP_OAUTH_CLIENT_ID", "mcp-resource-server")
    monkeypatch.setenv("MCP_OAUTH_CLIENT_SECRET", "test-secret")
    monkeypatch.setenv("MCP_OAUTH_AUDIENCES", "agent-platform-mcp")
    monkeypatch.setenv("MCP_OAUTH_REQUIRED_SCOPES_DATA", scope_value)

    with pytest.raises(RuntimeError, match="不能包含其他 MCP 域的 scope"):
        load_oauth_config("testing")


def test_oauth_resource_path_rejects_mismatch_with_server_domain(monkeypatch):
    from mcp_servers.oauth import load_oauth_config

    monkeypatch.setenv("MCP_SERVER_DOMAIN", "knowledge")
    monkeypatch.setenv("MCP_OAUTH_ISSUER_URL", _ISSUER)
    monkeypatch.setenv("MCP_OAUTH_RESOURCE_URL", _RESOURCE)
    monkeypatch.setenv("MCP_OAUTH_INTROSPECTION_URL", f"{_ISSUER}/introspect")
    monkeypatch.setenv("MCP_OAUTH_CLIENT_ID", "mcp-resource-server")
    monkeypatch.setenv("MCP_OAUTH_CLIENT_SECRET", "test-secret")
    monkeypatch.setenv("MCP_OAUTH_AUDIENCES", "agent-platform-mcp")

    with pytest.raises(RuntimeError, match="必须与 MCP_SERVER_DOMAIN 一致"):
        load_oauth_config("testing")


@pytest.mark.parametrize(
    ("env_name", "invalid_value"),
    [
        ("MCP_OAUTH_ISSUER_URL", "https://idp.example.test:invalid/issuer"),
        ("MCP_OAUTH_RESOURCE_URL", "https://mcp.example.test/mcp?tenant=a"),
        ("MCP_OAUTH_INTROSPECTION_URL", "https://:443/introspect"),
    ],
)
def test_production_oauth_config_rejects_malformed_or_query_urls(
    monkeypatch, env_name, invalid_value,
):
    from mcp_servers.oauth import load_oauth_config

    monkeypatch.setenv("MCP_SERVER_DOMAIN", "all")
    monkeypatch.setenv("MCP_OAUTH_ISSUER_URL", _ISSUER)
    monkeypatch.setenv("MCP_OAUTH_RESOURCE_URL", _RESOURCE)
    monkeypatch.setenv("MCP_OAUTH_INTROSPECTION_URL", f"{_ISSUER}/introspect")
    monkeypatch.setenv("MCP_OAUTH_CLIENT_ID", "mcp-resource-server")
    monkeypatch.setenv("MCP_OAUTH_CLIENT_SECRET", "test-secret")
    monkeypatch.setenv("MCP_OAUTH_AUDIENCES", _AUDIENCE)
    monkeypatch.setenv("MCP_OAUTH_REQUIRED_SCOPES", "mcp:tools")
    monkeypatch.setenv(env_name, invalid_value)

    with pytest.raises(RuntimeError, match="必须是有效 HTTPS URL"):
        load_oauth_config("production")


@pytest.mark.parametrize(
    "payload",
    [
        _claims(active=False),
        _claims(aud=["another-resource"]),
        _claims(scope="profile:read"),
        _claims(exp=int(time.time()) - 1),
        _claims(iss=None),
        _claims(tenant_id="../other"),
        _claims(sub=""),
    ],
)
def test_introspection_rejects_inactive_wrong_audience_scope_or_identity(payload):
    verifier = _verifier_for(payload)
    try:
        assert asyncio.run(verifier.verify_token("user-access-token")) is None
        assert get_verified_identity() is None
    finally:
        asyncio.run(verifier.aclose())


def test_introspection_returns_scoped_user_identity_without_logging_token():
    verifier = _verifier_for(_claims())
    try:
        async def verify_and_read_identity():
            access_token = await verifier.verify_token("user-access-token")
            return access_token, get_verified_identity()

        access, identity = asyncio.run(verify_and_read_identity())
        assert access is not None
        assert access.client_id == "desktop-client"
        assert access.resource == _RESOURCE
        assert access.scopes == ["mcp:tools", "sql.read"]
        assert identity is not None
        assert identity.user_id == "user-42"
        assert identity.tenant_id == "tenant-a"
        assert identity.roles == ("editor",)
        assert identity.permissions == ("sql.read",)
        assert identity.department == "sales"
        assert identity.client_id == "desktop-client"
    finally:
        asyncio.run(verifier.aclose())


def test_introspection_outage_fails_closed_as_unavailable():
    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    verifier = OAuthIntrospectionVerifier(
        _oauth_config(), transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(MCPAuthorizationUnavailableError):
            asyncio.run(verifier.verify_token("user-access-token"))
    finally:
        asyncio.run(verifier.aclose())


class IdentityEchoServer(MCPServer):
    name = "identity"
    description = "身份绑定测试"

    def list_tools(self):
        return [{
            "name": "whoami",
            "description": "读取当前授权主体",
            "parameters": {},
        }]

    def call_tool(self, tool_name, params):
        from backend.core.request_context import (
            get_tool_confirmation_id,
            get_tool_department,
            get_tool_idempotency_key,
            get_tool_permissions,
            get_tool_roles,
            get_tool_tenant_id,
            get_tool_user_id,
        )

        return {
            "user_id": get_tool_user_id(),
            "tenant_id": get_tool_tenant_id(),
            "roles": list(get_tool_roles() or ()),
            "permissions": list(get_tool_permissions() or ()),
            "department": get_tool_department(),
            "idempotency_key": get_tool_idempotency_key(),
            "confirmation_id": get_tool_confirmation_id(),
        }


def test_oauth_mcp_call_uses_verified_user_and_publishes_metadata(monkeypatch):
    monkeypatch.setattr("backend.config.ENVIRONMENT", "testing")
    monkeypatch.setenv("MCP_PROTOCOL_AUTH_MODE", "oauth")
    monkeypatch.setenv("MCP_SERVER_DOMAIN", "all")
    monkeypatch.setenv("MCP_OAUTH_ISSUER_URL", _ISSUER)
    monkeypatch.setenv("MCP_OAUTH_RESOURCE_URL", _RESOURCE)
    monkeypatch.setenv("MCP_OAUTH_INTROSPECTION_URL", f"{_ISSUER}/introspect")
    monkeypatch.setenv("MCP_OAUTH_CLIENT_ID", "mcp-resource-server")
    monkeypatch.setenv("MCP_OAUTH_CLIENT_SECRET", "test-secret")
    monkeypatch.setenv("MCP_OAUTH_AUDIENCES", _AUDIENCE)
    monkeypatch.setenv("MCP_ALLOWED_HOSTS", "testserver")
    monkeypatch.setenv("MCP_ALLOWED_ORIGINS", "http://testserver")
    limited_tenants = []
    monkeypatch.setattr(
        "mcp_servers.rate_limit.enforce_mcp_tenant_rate_limit",
        lambda tenant_id: limited_tenants.append(tenant_id),
    )

    mgr = MCPManager()
    mgr.register(IdentityEchoServer())
    app = build_protocol_app(mgr, oauth_verifier=_verifier_for(_claims()))
    with TestClient(app) as client:
        metadata = client.get("/.well-known/oauth-protected-resource/mcp")
        assert metadata.status_code == 200
        metadata_body = metadata.json()
        assert metadata_body["resource"] == _RESOURCE
        assert [value.rstrip("/") for value in metadata_body["authorization_servers"]] == [_ISSUER]

        unauthenticated = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers={"Accept": "application/json, text/event-stream"},
        )
        assert unauthenticated.status_code == 401
        assert "resource_metadata=" in unauthenticated.headers["www-authenticate"]

        response = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "whoami", "arguments": {}},
            },
            headers={
                "Accept": "application/json, text/event-stream",
                "Authorization": "Bearer user-access-token",
                "Idempotency-Key": "protocol-write-001",
                "X-Tool-Confirmation-ID": "confirm-write-001",
            },
        )
        assert response.status_code == 200
        assert response.headers.get("x-trace-id")
        assert limited_tenants == ["tenant-a"]
        content = response.json()["result"]["content"][0]["text"]
        identity = json.loads(content)
        assert identity == {
            "user_id": "user-42",
            "tenant_id": "tenant-a",
            "roles": ["editor"],
            "permissions": ["sql.read"],
            "department": "sales",
            "idempotency_key": "protocol-write-001",
            "confirmation_id": "confirm-write-001",
        }

        next_response = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "whoami", "arguments": {}},
            },
            headers={
                "Accept": "application/json, text/event-stream",
                "Authorization": "Bearer user-access-token",
            },
        )
        assert next_response.status_code == 200
        next_content = next_response.json()["result"]["content"][0]["text"]
        next_identity = json.loads(next_content)
        assert next_identity["idempotency_key"] == ""
        assert next_identity["confirmation_id"] == ""
        assert limited_tenants == ["tenant-a", "tenant-a"]


@pytest.mark.parametrize(
    "claims",
    [
        _claims(aud=["another-resource"]),
        _claims(scope="profile:read"),
        _claims(tenant_id="../other"),
        _claims(iss="https://untrusted.example.test"),
        _claims(iss=None),
    ],
    ids=[
        "wrong-audience", "missing-scope", "invalid-tenant", "wrong-issuer",
        "missing-issuer",
    ],
)
def test_oauth_protocol_rejects_untrusted_identity_before_tool_execution(
    monkeypatch, claims,
):
    monkeypatch.setattr("backend.config.ENVIRONMENT", "testing")
    monkeypatch.setenv("MCP_PROTOCOL_AUTH_MODE", "oauth")
    monkeypatch.setenv("MCP_SERVER_DOMAIN", "all")
    monkeypatch.setenv("MCP_OAUTH_ISSUER_URL", _ISSUER)
    monkeypatch.setenv("MCP_OAUTH_RESOURCE_URL", _RESOURCE)
    monkeypatch.setenv("MCP_OAUTH_INTROSPECTION_URL", f"{_ISSUER}/introspect")
    monkeypatch.setenv("MCP_OAUTH_CLIENT_ID", "mcp-resource-server")
    monkeypatch.setenv("MCP_OAUTH_CLIENT_SECRET", "test-secret")
    monkeypatch.setenv("MCP_OAUTH_AUDIENCES", _AUDIENCE)
    monkeypatch.setenv("MCP_ALLOWED_HOSTS", "testserver")
    monkeypatch.setenv("MCP_ALLOWED_ORIGINS", "http://testserver")

    limited_tenants = []
    monkeypatch.setattr(
        "mcp_servers.rate_limit.enforce_mcp_tenant_rate_limit",
        lambda tenant_id: limited_tenants.append(tenant_id),
    )
    server = IdentityEchoServer()
    calls = []
    original_call_tool = server.call_tool

    def record_call(tool_name, params):
        calls.append(tool_name)
        return original_call_tool(tool_name, params)

    monkeypatch.setattr(server, "call_tool", record_call)
    mgr = MCPManager()
    mgr.register(server)
    app = build_protocol_app(mgr, oauth_verifier=_verifier_for(claims))

    with TestClient(app) as client:
        response = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "whoami", "arguments": {}},
            },
            headers={
                "Accept": "application/json, text/event-stream",
                "Authorization": "Bearer user-access-token",
            },
        )

    assert response.status_code == 401
    assert calls == []
    assert limited_tenants == []


@pytest.mark.parametrize(
    "token_scope",
    [
        "mcp:data",
        "mcp:knowledge mcp:data",
        "mcp:data:read mcp:knowledge",
        "mcp:knowledge mcp:tools",
    ],
)
def test_domain_oauth_scope_rejected_before_tool_or_rate_limit(
    monkeypatch, token_scope,
):
    from mcp_servers.oauth import load_oauth_config

    monkeypatch.setattr("backend.config.ENVIRONMENT", "testing")
    monkeypatch.setenv("MCP_PROTOCOL_AUTH_MODE", "oauth")
    monkeypatch.setenv("MCP_SERVER_DOMAIN", "knowledge")
    monkeypatch.setenv("MCP_OAUTH_ISSUER_URL", _ISSUER)
    monkeypatch.setenv(
        "MCP_OAUTH_RESOURCE_URL",
        "https://mcp.example.test/mcp/domains/knowledge",
    )
    monkeypatch.setenv("MCP_OAUTH_INTROSPECTION_URL", f"{_ISSUER}/introspect")
    monkeypatch.setenv("MCP_OAUTH_CLIENT_ID", "mcp-resource-server")
    monkeypatch.setenv("MCP_OAUTH_CLIENT_SECRET", "test-secret")
    monkeypatch.setenv("MCP_OAUTH_AUDIENCES", _AUDIENCE)
    monkeypatch.setenv("MCP_OAUTH_REQUIRED_SCOPES", "mcp:tools")
    monkeypatch.delenv("MCP_OAUTH_REQUIRED_SCOPES_KNOWLEDGE", raising=False)
    monkeypatch.setenv("MCP_ALLOWED_HOSTS", "testserver")
    monkeypatch.setenv("MCP_ALLOWED_ORIGINS", "http://testserver")

    config = load_oauth_config("testing")
    assert config.required_scopes == ("mcp:knowledge",)
    limited_tenants = []
    monkeypatch.setattr(
        "mcp_servers.rate_limit.enforce_mcp_tenant_rate_limit",
        lambda tenant_id: limited_tenants.append(tenant_id),
    )
    server = IdentityEchoServer()
    calls = []
    original_call_tool = server.call_tool

    def record_call(tool_name, params):
        calls.append(tool_name)
        return original_call_tool(tool_name, params)

    monkeypatch.setattr(server, "call_tool", record_call)
    mgr = MCPManager()
    mgr.register(server)
    app = build_protocol_app(
        mgr,
        oauth_verifier=_verifier_for(
            _claims(scope=token_scope), config=config,
        ),
    )

    with TestClient(app) as client:
        response = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "whoami", "arguments": {}},
            },
            headers={
                "Accept": "application/json, text/event-stream",
                "Authorization": "Bearer user-access-token",
            },
        )

    assert response.status_code == 401
    assert calls == []
    assert limited_tenants == []


def test_domain_oauth_discovery_uses_domain_resource_path(monkeypatch):
    monkeypatch.setattr("backend.config.ENVIRONMENT", "testing")
    monkeypatch.setenv("MCP_PROTOCOL_AUTH_MODE", "oauth")
    monkeypatch.setenv("MCP_SERVER_DOMAIN", "knowledge")
    monkeypatch.setenv("MCP_OAUTH_ISSUER_URL", _ISSUER)
    monkeypatch.setenv(
        "MCP_OAUTH_RESOURCE_URL",
        "https://mcp.example.test/mcp/domains/knowledge",
    )
    monkeypatch.setenv("MCP_OAUTH_INTROSPECTION_URL", f"{_ISSUER}/introspect")
    monkeypatch.setenv("MCP_OAUTH_CLIENT_ID", "mcp-resource-server")
    monkeypatch.setenv("MCP_OAUTH_CLIENT_SECRET", "test-secret")
    monkeypatch.setenv("MCP_OAUTH_AUDIENCES", _AUDIENCE)
    monkeypatch.setenv("MCP_ALLOWED_HOSTS", "testserver")
    monkeypatch.setenv("MCP_ALLOWED_ORIGINS", "http://testserver")

    mgr = MCPManager()
    mgr.register(IdentityEchoServer())
    app = build_protocol_app(mgr, oauth_verifier=_verifier_for(_claims()))
    with TestClient(app) as client:
        response = client.get(
            "/.well-known/oauth-protected-resource/mcp/domains/knowledge"
        )

    assert response.status_code == 200
    assert response.json()["resource"] == (
        "https://mcp.example.test/mcp/domains/knowledge"
    )
