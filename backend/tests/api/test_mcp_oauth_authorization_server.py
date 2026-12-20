"""项目内 MCP OAuth 授权服务的协议边界回归。"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.api.routes import mcp_oauth

_ISSUER = "https://platform.example.test"
_RESOURCE = "https://mcp.example.test/mcp"
_RESOURCE_SERVER_ID = "mcp-resource-server"
_RESOURCE_SERVER_SECRET = "unit-test-resource-secret"
_REFRESH_COOKIE = "platform-refresh-cookie"
_ADMIN_REFRESH_COOKIE = "admin-refresh-cookie"
_SESSION_ID = "d71ac4d7-3797-4dcc-a77d-3f7919542900"


class _Result:
    def __init__(self, row=None):
        self.row = row

    def mappings(self):
        return self

    def first(self):
        return self.row

    def scalar_one_or_none(self):
        return self.row


class _OAuthDatabase:
    """模仿 OAuth 路由用到的持久记录；不连共享或生产数据库。"""

    def __init__(self):
        self.clients = {}
        self.requests = {}
        self.codes = {}
        self.tokens = {}
        self.session_active = True
        self.current_user_tenant_id = "tenant-a"
        self.password_change_required = False
        self.last_session_lookup_params = None
        self.family_locks = []

    async def execute(self, statement, params):
        sql = " ".join(str(statement).split())
        now = datetime.now(timezone.utc)
        user = {
            "user_id": 42,
            "username": "local-user",
            "tenant_id": "tenant-a",
            "role": "editor",
            "dept": "sales",
            "status": 1,
            "must_change_password": False,
            "session_id": _SESSION_ID,
            "refresh_expires_at": now + timedelta(days=7),
        }
        admin_user = {
            **user,
            "user_id": 7,
            "username": "admin-user",
            "tenant_id": "admin-tenant",
            "role": "admin",
            "session_id": "c9d5b1a1-c56c-4572-8d5c-5ac9c20bd171",
        }

        if sql.startswith("INSERT INTO auth.mcp_oauth_clients"):
            self.clients[params["client_id"]] = {
                "client_id": params["client_id"],
                "client_name": params["client_name"],
                "redirect_uris": json.loads(params["redirect_uris"]),
                "registration_token_hash": params["token_hash"],
                "revoked_at": None,
            }
            return _Result()
        if sql.startswith("SELECT client_id, client_name, redirect_uris, revoked_at, registration_token_hash"):
            return _Result(self.clients.get(params["client_id"]))
        if sql.startswith("SELECT client_id, client_name, redirect_uris, revoked_at"):
            row = self.clients.get(params["client_id"])
            if row:
                row = {key: row[key] for key in (
                    "client_id", "client_name", "redirect_uris", "revoked_at",
                )}
            return _Result(row)
        if sql.startswith("SELECT u.id AS user_id, u.username, u.tenant_id") and "auth.refresh_tokens rt" in sql:
            self.last_session_lookup_params = dict(params)
            web_hash = mcp_oauth.hash_refresh_token(_REFRESH_COOKIE)
            admin_hash = mcp_oauth.hash_refresh_token(_ADMIN_REFRESH_COOKIE)
            # 旧实现按最近活动会选中 admin；测试替身用固定优先级复现该情况。
            if self.session_active and params.get("admin") == admin_hash:
                return _Result(admin_user)
            if self.session_active and (
                params.get("web") == web_hash or params.get("legacy") == web_hash
            ):
                return _Result(user)
            return _Result()
        if sql.startswith("INSERT INTO auth.mcp_oauth_authorization_requests"):
            self.requests[params["request_hash"]] = {
                **params,
                # PostgreSQL 会把 INSERT 参数 challenge 写入 code_challenge 列；
                # SELECT 返回的是列名，因此测试替身也按数据库结果命名。
                "code_challenge": params["challenge"],
                "used_at": None,
                "expires_at": now + timedelta(seconds=params["ttl"]),
            }
            return _Result()
        if sql.startswith("SELECT request_hash, csrf_hash, client_id"):
            row = self.requests.get(params["request_hash"])
            if row and row["used_at"] is None and row["expires_at"] > now:
                return _Result(row)
            return _Result()
        if sql.startswith("UPDATE auth.mcp_oauth_authorization_requests SET used_at"):
            self.requests[params["request_hash"]]["used_at"] = now
            return _Result()
        if sql.startswith("INSERT INTO auth.mcp_oauth_authorization_codes"):
            self.codes[params["code_hash"]] = {
                **params,
                "code_challenge": params["challenge"],
                "used_at": None,
                "expires_at": now + timedelta(seconds=params["ttl"]),
            }
            return _Result()
        if sql.startswith("SELECT code_hash, client_id, redirect_uri, resource, scope"):
            return _Result(self.codes.get(params["code_hash"]))
        if sql.startswith("UPDATE auth.mcp_oauth_authorization_codes SET used_at"):
            self.codes[params["code_hash"]]["used_at"] = now
            return _Result()
        if sql.startswith("SELECT u.id AS user_id, u.username, u.tenant_id, u.role, u.dept") and "FROM auth.sessions s" in sql:
            if self.session_active:
                return _Result(user)
            return _Result()
        if sql.startswith("SELECT pg_advisory_xact_lock"):
            self.family_locks.append(params["lock_key"])
            return _Result()
        if sql.startswith("SELECT family_id FROM auth.mcp_oauth_tokens"):
            row = self.tokens.get(params["token_hash"])
            if (
                row and row["client_id"] == params["client_id"]
                and ("token_type = 'refresh'" not in sql or row["token_type"] == "refresh")
            ):
                return _Result({"family_id": row["family_id"]})
            return _Result()
        if sql.startswith("INSERT INTO auth.mcp_oauth_tokens"):
            family_id = str(params["family"])
            access_exp = now + timedelta(seconds=params["ttl"])
            refresh_exp = min(
                params["session_exp"],
                now + timedelta(seconds=params["refresh_ttl"]),
            )
            for token_hash, token_type, expiry in (
                (params["hash"], "access", access_exp),
                (params["refresh_hash"], "refresh", refresh_exp),
            ):
                self.tokens[token_hash] = {
                    **params,
                    "token_hash": token_hash,
                    "token_type": token_type,
                    "family_id": family_id,
                    "expires_at": expiry,
                    "revoked_at": None,
                }
            return _Result()
        if sql.startswith("SELECT token_type, t.client_id") or sql.startswith("SELECT t.token_type, t.client_id"):
            row = self.tokens.get(params["token_hash"])
            if not row or row["token_type"] != "access":
                return _Result()
            return _Result({
                **row,
                "client_revoked_at": self.clients[row["client_id"]]["revoked_at"],
                "username": user["username"],
                "current_tenant_id": self.current_user_tenant_id,
                "role": user["role"],
                "dept": user["dept"],
                "status": 1,
                "must_change_password": self.password_change_required,
                "session_revoked_at": None if self.session_active else now,
                "refresh_expires_at": user["refresh_expires_at"],
            })
        if sql.startswith("SELECT token_hash, token_type, family_id, client_id"):
            return _Result(self.tokens.get(params["token_hash"]))
        if sql.startswith("SELECT token_hash, token_type, family_id FROM auth.mcp_oauth_tokens"):
            return _Result(self.tokens.get(params["token_hash"]))
        if sql.startswith("UPDATE auth.mcp_oauth_clients SET revoked_at"):
            self.clients[params["client_id"]]["revoked_at"] = now
            return _Result()
        if sql.startswith("UPDATE auth.mcp_oauth_tokens SET revoked_at"):
            for row in self.tokens.values():
                if row.get("family_id") == params.get("family_id"):
                    row["revoked_at"] = now
                elif row.get("client_id") == params.get("client_id"):
                    row["revoked_at"] = now
                elif row.get("token_hash") == params.get("token_hash"):
                    row["revoked_at"] = now
            return _Result()
        raise AssertionError(f"未预期的 OAuth SQL: {sql}")

    async def commit(self):
        return None


def _client_and_app(monkeypatch):
    db = _OAuthDatabase()
    monkeypatch.setenv("ENVIRONMENT", "testing")
    monkeypatch.setenv("MCP_OAUTH_ISSUER_URL", _ISSUER)
    monkeypatch.setenv("MCP_OAUTH_RESOURCE_URL", _RESOURCE)
    monkeypatch.setenv("MCP_OAUTH_AUDIENCES", "")
    monkeypatch.setenv("MCP_OAUTH_REQUIRED_SCOPES", "mcp:tools")
    monkeypatch.setenv("MCP_OAUTH_CLIENT_ID", _RESOURCE_SERVER_ID)
    monkeypatch.setenv("MCP_OAUTH_CLIENT_SECRET", _RESOURCE_SERVER_SECRET)
    monkeypatch.setenv("MCP_OAUTH_CLIENT_AUTH_METHOD", "client_secret_basic")
    for suffix in ("KNOWLEDGE", "DATA", "RESULTS"):
        monkeypatch.delenv(f"MCP_OAUTH_RESOURCE_URL_{suffix}", raising=False)
        monkeypatch.delenv(f"MCP_OAUTH_AUDIENCES_{suffix}", raising=False)
        monkeypatch.delenv(f"MCP_OAUTH_REQUIRED_SCOPES_{suffix}", raising=False)

    def fake_get_session():
        async def generate():
            yield db
        return generate()

    monkeypatch.setattr(mcp_oauth, "get_session", fake_get_session)
    from backend.security import authorization

    monkeypatch.setattr(
        authorization,
        "build_tool_authorization_context",
        lambda **_kwargs: SimpleNamespace(permission_codes={"mcp:test:read"}),
    )
    app = FastAPI()
    app.include_router(mcp_oauth.metadata_router)
    app.include_router(mcp_oauth.router)
    client = TestClient(app, follow_redirects=False)
    client.cookies.set("refresh_token_web", _REFRESH_COOKIE)
    return client, db


def _register(client, redirect_uri="http://127.0.0.1:12345/callback"):
    response = client.post("/auth/oauth/register", json={
        "client_name": "Local MCP Client",
        "redirect_uris": [redirect_uri],
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
    })
    assert response.status_code == 201
    return response.json()


def _authorize(client, registration, *, redirect_uri="http://127.0.0.1:54321/callback"):
    verifier = secrets.token_urlsafe(32)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode("ascii")).digest()
    ).decode("ascii").rstrip("=")
    response = client.get("/auth/oauth/authorize", params={
        "client_id": registration["client_id"],
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "mcp:tools",
        "state": "client-state-1",
        "resource": _RESOURCE,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "tenant_id": "attacker-tenant",
    })
    return response, verifier


def test_local_oauth_discovery_and_registered_client_pkce_flow(monkeypatch):
    client, db = _client_and_app(monkeypatch)
    metadata = client.get("/.well-known/oauth-authorization-server")
    assert metadata.status_code == 200
    assert metadata.json()["issuer"] == _ISSUER
    assert metadata.json()["code_challenge_methods_supported"] == ["S256"]
    assert metadata.json()["authorization_endpoint"] == f"{_ISSUER}/api/auth/oauth/authorize"

    registration = _register(client)
    assert "registration_access_token" in registration
    assert registration["registration_access_token"] not in json.dumps(db.clients)
    assert registration["client_id"] in db.clients

    consent, verifier = _authorize(client, registration)
    assert consent.status_code == 200
    assert "读取授权范围内的业务数据" not in consent.text
    assert "读取知识库" not in consent.text
    assert "读取本次任务" not in consent.text
    assert "127.0.0.1:54321/callback" in consent.text
    assert "写入的操作仍受平台确认和审批规则约束" in consent.text
    assert "登出当前账号会让这份授权立即失效" in consent.text
    request_id = re.search(r'name="request_id" value="([^"]+)"', consent.text).group(1)
    csrf = re.search(r'name="csrf" value="([^"]+)"', consent.text).group(1)
    granted = client.post("/auth/oauth/authorize", data={
        "request_id": request_id,
        "csrf": csrf,
        "decision": "approve",
    })
    assert granted.status_code == 303
    redirect = urlparse(granted.headers["location"])
    callback = parse_qs(redirect.query)
    assert callback["state"] == ["client-state-1"]
    assert callback["iss"] == [_ISSUER]
    code = callback["code"][0]

    wrong_pkce = client.post("/auth/oauth/token", data={
        "grant_type": "authorization_code",
        "client_id": registration["client_id"],
        "code": code,
        "redirect_uri": "http://127.0.0.1:54321/callback",
        "resource": _RESOURCE,
        "code_verifier": "wrong-verifier-value-that-is-long-enough-123456789",
    })
    assert wrong_pkce.status_code == 400
    assert wrong_pkce.json()["error"] == "invalid_grant"

    issued = client.post("/auth/oauth/token", data={
        "grant_type": "authorization_code",
        "client_id": registration["client_id"],
        "code": code,
        "redirect_uri": "http://127.0.0.1:54321/callback",
        "resource": _RESOURCE,
        "code_verifier": verifier,
    })
    assert issued.status_code == 200
    tokens = issued.json()
    assert tokens["token_type"] == "Bearer"
    assert tokens["expires_in"] == 900
    assert tokens["scope"] == "mcp:tools"
    assert tokens["access_token"] not in json.dumps(db.tokens, default=str)
    assert tokens["refresh_token"] not in json.dumps(db.tokens, default=str)

    auth = base64.b64encode(
        f"{_RESOURCE_SERVER_ID}:{_RESOURCE_SERVER_SECRET}".encode("ascii")
    ).decode("ascii")
    active = client.post("/auth/oauth/introspect", data={"token": tokens["access_token"]},
                         headers={"Authorization": f"Basic {auth}"})
    assert active.status_code == 200
    assert active.json()["active"] is True
    assert active.json()["sub"] == "42"
    assert active.json()["tenant_id"] == "tenant-a"
    assert active.json()["aud"] == [_RESOURCE]

    replay = client.post("/auth/oauth/token", data={
        "grant_type": "authorization_code",
        "client_id": registration["client_id"],
        "code": code,
        "redirect_uri": "http://127.0.0.1:54321/callback",
        "resource": _RESOURCE,
        "code_verifier": verifier,
    })
    assert replay.status_code == 400
    assert replay.json()["error"] == "invalid_grant"

    db.session_active = False
    revoked_session = client.post(
        "/auth/oauth/introspect", data={"token": tokens["access_token"]},
        headers={"Authorization": f"Basic {auth}"},
    )
    assert revoked_session.json() == {"active": False}

    db.session_active = True
    db.current_user_tenant_id = "tenant-b"
    changed_tenant = client.post(
        "/auth/oauth/introspect", data={"token": tokens["access_token"]},
        headers={"Authorization": f"Basic {auth}"},
    )
    assert changed_tenant.json() == {"active": False}

    db.current_user_tenant_id = "tenant-a"
    db.password_change_required = True
    password_reset_required = client.post(
        "/auth/oauth/introspect", data={"token": tokens["access_token"]},
        headers={"Authorization": f"Basic {auth}"},
    )
    assert password_reset_required.json() == {"active": False}


def test_local_oauth_rejects_untrusted_redirects_and_wrong_client_callback(monkeypatch):
    client, _db = _client_and_app(monkeypatch)
    for uri in (
        "http://attacker.example/callback",
        "https://user:pass@example.test/callback",
        "https://example.test/callback#fragment",
        "http://localhost.attacker.test/callback",
        "https://example.test/callback?state=forged",
    ):
        result = client.post("/auth/oauth/register", json={
            "redirect_uris": [uri],
        })
        assert result.status_code == 400
        assert result.json()["error"] == "invalid_redirect_uri"

    registration = _register(client)
    mismatch, _verifier = _authorize(
        client, registration, redirect_uri="http://127.0.0.1:12345/attacker",
    )
    assert mismatch.status_code == 400
    assert "location" not in mismatch.headers


def test_local_oauth_uses_web_account_when_admin_cookie_is_also_present(monkeypatch):
    client, db = _client_and_app(monkeypatch)
    client.cookies.set("refresh_token_admin", _ADMIN_REFRESH_COOKIE)
    registration = _register(client)

    consent, _verifier = _authorize(client, registration)

    assert consent.status_code == 200
    assert "当前授权账号：<b>local-user</b>" in consent.text
    assert "admin-user" not in consent.text
    assert set(db.last_session_lookup_params) == {"web", "legacy"}
    assert db.last_session_lookup_params["web"] == mcp_oauth.hash_refresh_token(
        _REFRESH_COOKIE,
    )
    assert db.last_session_lookup_params["legacy"] == ""


def test_local_oauth_does_not_authorize_from_admin_cookie_alone(monkeypatch):
    client, _db = _client_and_app(monkeypatch)
    client.cookies.delete("refresh_token_web")
    client.cookies.delete("refresh_token")
    client.cookies.set("refresh_token_admin", _ADMIN_REFRESH_COOKIE)
    registration = _register(client)

    response, _verifier = _authorize(client, registration)

    assert response.status_code == 303
    assert response.headers["location"].startswith(f"{_ISSUER}/login?")


def test_local_oauth_refresh_rotation_replay_and_client_revocation(monkeypatch):
    client, db = _client_and_app(monkeypatch)
    registration = _register(client)
    consent, verifier = _authorize(client, registration)
    request_id = re.search(r'name="request_id" value="([^"]+)"', consent.text).group(1)
    csrf = re.search(r'name="csrf" value="([^"]+)"', consent.text).group(1)
    granted = client.post("/auth/oauth/authorize", data={
        "request_id": request_id, "csrf": csrf, "decision": "approve",
    })
    code = parse_qs(urlparse(granted.headers["location"]).query)["code"][0]
    initial = client.post("/auth/oauth/token", data={
        "grant_type": "authorization_code", "client_id": registration["client_id"],
        "code": code, "redirect_uri": "http://127.0.0.1:54321/callback",
        "resource": _RESOURCE, "code_verifier": verifier,
    }).json()
    refresh = client.post("/auth/oauth/token", data={
        "grant_type": "refresh_token", "client_id": registration["client_id"],
        "refresh_token": initial["refresh_token"], "resource": _RESOURCE,
    })
    assert refresh.status_code == 200
    renewed = refresh.json()
    assert renewed["refresh_token"] != initial["refresh_token"]
    family_id = next(iter(db.tokens.values()))["family_id"]
    expected_lock = f"agent-platform:mcp-oauth-family:{family_id}"
    assert db.family_locks == [expected_lock]

    replay = client.post("/auth/oauth/token", data={
        "grant_type": "refresh_token", "client_id": registration["client_id"],
        "refresh_token": initial["refresh_token"], "resource": _RESOURCE,
    })
    assert replay.status_code == 400
    assert replay.json()["error"] == "invalid_grant"
    assert db.family_locks == [expected_lock, expected_lock]

    registration_token = registration["registration_access_token"]
    revoked = client.delete(
        f"/auth/oauth/register/{registration['client_id']}",
        headers={"Authorization": f"Bearer {registration_token}"},
    )
    assert revoked.status_code == 204
    auth = base64.b64encode(
        f"{_RESOURCE_SERVER_ID}:{_RESOURCE_SERVER_SECRET}".encode("ascii")
    ).decode("ascii")
    inactive = client.post(
        "/auth/oauth/introspect", data={"token": renewed["access_token"]},
        headers={"Authorization": f"Basic {auth}"},
    )
    assert inactive.json() == {"active": False}


def test_local_oauth_refresh_revocation_locks_the_whole_token_family(monkeypatch):
    client, db = _client_and_app(monkeypatch)
    registration = _register(client)
    consent, verifier = _authorize(client, registration)
    request_id = re.search(r'name="request_id" value="([^"]+)"', consent.text).group(1)
    csrf = re.search(r'name="csrf" value="([^"]+)"', consent.text).group(1)
    granted = client.post("/auth/oauth/authorize", data={
        "request_id": request_id, "csrf": csrf, "decision": "approve",
    })
    code = parse_qs(urlparse(granted.headers["location"]).query)["code"][0]
    issued = client.post("/auth/oauth/token", data={
        "grant_type": "authorization_code", "client_id": registration["client_id"],
        "code": code, "redirect_uri": "http://127.0.0.1:54321/callback",
        "resource": _RESOURCE, "code_verifier": verifier,
    }).json()
    family_id = next(iter(db.tokens.values()))["family_id"]
    expected_lock = f"agent-platform:mcp-oauth-family:{family_id}"

    revoked = client.post("/auth/oauth/revoke", data={
        "client_id": registration["client_id"], "token": issued["refresh_token"],
    })

    assert revoked.status_code == 200
    assert db.family_locks == [expected_lock]
    assert all(row["revoked_at"] is not None for row in db.tokens.values())

