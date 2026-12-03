"""外部动态 MCP 的短期 OAuth 用户委托契约。"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from backend.infra.mcp_registry import oauth, store
from backend.security import delegated_token_context as delegated


def test_only_matching_verified_user_token_is_accepted(monkeypatch):
    monkeypatch.setattr(
        "backend.security.local_jwt.verify_access_token",
        lambda _token: {
            "type": "access", "userId": "user-a", "tenant_id": "tenant-a",
        },
    )
    authorization = "Bearer signed-user-token"
    assert delegated.verified_local_access_token(
        authorization, user_id="user-a", tenant_id="tenant-a",
    ) == "signed-user-token"
    assert delegated.verified_local_access_token(
        authorization, user_id="user-b", tenant_id="tenant-a",
    ) == ""
    assert delegated.verified_local_access_token(
        authorization, user_id="user-a", tenant_id="tenant-b",
    ) == ""


def test_subject_token_is_trace_scoped_and_removed_at_request_end():
    delegated.reset_for_tests()
    with delegated.scoped_request_subject_token(
        "user-token", user_id="user-a", tenant_id="tenant-a",
    ):
        assert delegated.register_subject_token_for_trace(
            "trace-1", user_id="user-a", tenant_id="tenant-a",
        )
        assert delegated.get_subject_token_for_trace(
            "trace-1", user_id="user-a", tenant_id="tenant-a",
        ) == "user-token"
        assert delegated.get_subject_token_for_trace(
            "trace-1", user_id="user-b", tenant_id="tenant-a",
        ) == ""
        assert delegated.get_subject_token_for_trace(
            "trace-1", user_id="user-a", tenant_id="tenant-b",
        ) == ""
    assert delegated.get_subject_token_for_trace(
        "trace-1", user_id="user-a", tenant_id="tenant-a",
    ) == ""


def test_oauth_exchange_uses_rfc8693_and_requires_a_short_lived_bearer(monkeypatch):
    calls = {}
    monkeypatch.setattr(
        oauth, "_resolve_oauth_endpoint",
        lambda url, **_kw: (url, ("203.0.113.1",)),
    )

    def fake_request(url, **kwargs):
        calls["url"] = url
        calls.update(kwargs)
        return 200, json.dumps({
            "access_token": "delegated-short-token",
            "issued_token_type": "urn:ietf:params:oauth:token-type:access_token",
            "token_type": "Bearer",
            "expires_in": 300,
        }).encode()

    headers = oauth.exchange_on_behalf_of(
        token_url="https://idp.example/token",
        client_id="mcp-client",
        client_secret="client-secret",
        audience="inventory-api",
        scope="inventory.read",
        subject_token="user-subject-token",
        network_scope="public",
        request_fn=fake_request,
    )
    assert headers == {"Authorization": "Bearer delegated-short-token"}
    assert calls["form"] == {
        "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
        "subject_token": "user-subject-token",
        "subject_token_type": "urn:ietf:params:oauth:token-type:access_token",
        "requested_token_type": "urn:ietf:params:oauth:token-type:access_token",
        "audience": "inventory-api",
        "scope": "inventory.read",
    }
    assert calls["client_secret"] == "client-secret"


def test_oauth_exchange_passes_validated_dns_addresses_to_http_transport(monkeypatch):
    captured = {}
    response = {
        "access_token": "delegated-short-token",
        "issued_token_type": "urn:ietf:params:oauth:token-type:access_token",
        "token_type": "Bearer",
        "expires_in": 300,
    }
    monkeypatch.setattr(
        oauth, "_resolve_oauth_endpoint",
        lambda url, **_kw: (url, ("198.51.100.42",)),
    )

    def fake_http_request(url, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return 200, json.dumps(response).encode()

    monkeypatch.setattr(oauth, "_request_token", fake_http_request)
    headers = oauth.exchange_on_behalf_of(
        token_url="https://idp.example/token",
        client_id="client", client_secret="secret", audience="inventory-api",
        scope="inventory.read", subject_token="subject", network_scope="public",
    )

    assert headers == {"Authorization": "Bearer delegated-short-token"}
    assert captured["pinned_addresses"] == ("198.51.100.42",)
    assert captured["allow_private"] is False


def test_oauth_exchange_accepts_a_narrower_issued_scope(monkeypatch):
    monkeypatch.setattr(
        oauth, "_resolve_oauth_endpoint",
        lambda url, **_kw: (url, ("203.0.113.1",)),
    )
    response = {
        "access_token": "delegated-short-token",
        "issued_token_type": "urn:ietf:params:oauth:token-type:access_token",
        "token_type": "Bearer",
        "expires_in": 300,
        "scope": "inventory.read",
    }

    headers = oauth.exchange_on_behalf_of(
        token_url="https://idp.example/token",
        client_id="mcp-client",
        client_secret="client-secret",
        audience="inventory-api",
        scope="inventory.read inventory.write",
        subject_token="user-subject-token",
        network_scope="public",
        request_fn=lambda *_a, **_kw: (200, json.dumps(response).encode()),
    )

    assert headers == {"Authorization": "Bearer delegated-short-token"}


@pytest.mark.parametrize("payload", [
    {"token_type": "MAC"},
    {"expires_in": 7200},
    {"access_token": ""},
    {"issued_token_type": "urn:ietf:params:oauth:token-type:id_token"},
    {"issued_token_type": None},
    {"access_token": "token\r\nX-Injected: yes"},
    {"scope": "inventory.read inventory.admin"},
    {"scope": 123},
])
def test_oauth_exchange_rejects_invalid_token_response(monkeypatch, payload):
    monkeypatch.setattr(
        oauth, "_resolve_oauth_endpoint",
        lambda url, **_kw: (url, ("203.0.113.1",)),
    )
    response = {
        "access_token": "short-token",
        "issued_token_type": "urn:ietf:params:oauth:token-type:access_token",
        "token_type": "Bearer",
        "expires_in": 300,
    }
    response.update(payload)
    with pytest.raises(oauth.McpOAuthExchangeError):
        oauth.exchange_on_behalf_of(
            token_url="https://idp.example/token",
            client_id="client", client_secret="secret", audience="api",
            scope="inventory.read", subject_token="subject", network_scope="public",
            request_fn=lambda *_a, **_kw: (200, json.dumps(response).encode()),
        )


def test_oauth_exchange_requires_explicit_scope(monkeypatch):
    monkeypatch.setattr(
        oauth, "_resolve_oauth_endpoint",
        lambda url, **_kw: (url, ("203.0.113.1",)),
    )
    with pytest.raises(oauth.McpOAuthExchangeError, match="scope_missing"):
        oauth.exchange_on_behalf_of(
            token_url="https://idp.example/token",
            client_id="client", client_secret="secret", audience="api",
            scope="  ", subject_token="subject", network_scope="public",
            request_fn=lambda *_a, **_kw: pytest.fail("缺少 scope 时不得请求 IdP"),
        )


def test_obo_connection_requires_an_explicit_minimum_scope(monkeypatch):
    from backend.app.api.routes.admin_mcp_subroutes.common import (
        _validate_connection_auth_config,
    )

    monkeypatch.setattr(oauth, "validate_oauth_endpoint", lambda url, **_kw: url)
    with pytest.raises(ValueError, match="最小权限 scope"):
        _validate_connection_auth_config(
            "oauth_on_behalf_of",
            {
                "token_url": "https://idp.example/token",
                "client_id": "client",
                "audience": "api",
                "scope": " ",
            },
            network_scope="public",
        )


def test_production_token_endpoint_requires_https():
    with pytest.raises(oauth.McpOAuthExchangeError, match="requires_https"):
        oauth.validate_oauth_endpoint(
            "http://idp.example/token",
            network_scope="public",
            environment="production",
        )


def test_registry_resolves_headers_only_for_trace_owner(monkeypatch):
    connection = store.McpConnectionRuntime(
        connection_id="conn-1",
        base_url="https://inventory.example/mcp",
        auth_type="oauth_on_behalf_of",
        network_scope="public",
        secret_cipher="encrypted-client-secret",
        auth_config={
            "token_url": "https://idp.example/token",
            "client_id": "mcp-client",
            "audience": "inventory-api",
            "scope": "inventory.read",
        },
    )
    runtime = SimpleNamespace(connection_id="conn-1")
    monkeypatch.setattr(store, "get_runtime", lambda _cap: runtime)
    monkeypatch.setattr(
        store, "snapshot",
        lambda: SimpleNamespace(connections={"conn-1": connection}),
    )
    monkeypatch.setattr(
        "backend.observability.tracer.current_trace_context",
        lambda: ("trace-2", "session-1"),
    )
    monkeypatch.setattr(
        delegated, "active_local_access_token_claims",
        lambda *_args, **_kwargs: {"exp": 9999999999},
    )
    monkeypatch.setattr(
        "backend.shared.crypto.decrypt_secret", lambda _cipher: "client-secret",
    )
    captured = {}

    def exchange(**kwargs):
        captured.update(kwargs)
        return {"Authorization": "Bearer delegated-token"}

    monkeypatch.setattr(oauth, "exchange_on_behalf_of", exchange)
    with delegated.scoped_request_subject_token(
        "subject-token", user_id="user-a", tenant_id="tenant-a",
    ):
        assert delegated.register_subject_token_for_trace(
            "trace-2", user_id="user-a", tenant_id="tenant-a",
        )
        headers = store.resolve_headers(
            "mcp.inventory.list", user_id="user-a", tenant_id="tenant-a",
        )
        assert headers == {"Authorization": "Bearer delegated-token"}
        assert captured["subject_token"] == "subject-token"
        assert captured["client_secret"] == "client-secret"
        assert "subject-token" not in repr(headers)


def test_registry_refuses_revoked_subject_token_before_oauth_exchange(monkeypatch):
    connection = store.McpConnectionRuntime(
        connection_id="conn-1", base_url="https://inventory.example/mcp",
        auth_type="oauth_on_behalf_of", network_scope="public",
        secret_cipher="encrypted", auth_config={},
    )
    monkeypatch.setattr(store, "get_runtime", lambda _cap: SimpleNamespace(connection_id="conn-1"))
    monkeypatch.setattr(
        store, "snapshot",
        lambda: SimpleNamespace(connections={"conn-1": connection}),
    )
    monkeypatch.setattr(
        "backend.observability.tracer.current_trace_context",
        lambda: ("trace-revoked", "session-1"),
    )
    monkeypatch.setattr(
        delegated, "active_local_access_token_claims", lambda *_a, **_kw: None,
    )
    monkeypatch.setattr(
        oauth, "exchange_on_behalf_of",
        lambda **_kw: pytest.fail("会话撤销后不得请求 IdP 换票"),
    )
    with delegated.scoped_request_subject_token(
        "subject-token", user_id="user-a", tenant_id="tenant-a",
    ):
        assert delegated.register_subject_token_for_trace(
            "trace-revoked", user_id="user-a", tenant_id="tenant-a",
        )
        with pytest.raises(oauth.McpOAuthExchangeError, match="context_inactive"):
            store.resolve_headers(
                "mcp.inventory.list", user_id="user-a", tenant_id="tenant-a",
            )


def test_registry_fails_closed_without_trace_bound_subject_token(monkeypatch):
    connection = store.McpConnectionRuntime(
        connection_id="conn-1", base_url="https://inventory.example/mcp",
        auth_type="oauth_on_behalf_of", network_scope="public",
        secret_cipher="encrypted", auth_config={},
    )
    monkeypatch.setattr(store, "get_runtime", lambda _cap: SimpleNamespace(connection_id="conn-1"))
    monkeypatch.setattr(
        store, "snapshot",
        lambda: SimpleNamespace(connections={"conn-1": connection}),
    )
    monkeypatch.setattr(
        "backend.observability.tracer.current_trace_context",
        lambda: ("trace-missing", "session-1"),
    )
    with pytest.raises(oauth.McpOAuthExchangeError, match="context_missing"):
        store.resolve_headers(
            "mcp.inventory.list", user_id="user-a", tenant_id="tenant-a",
        )
