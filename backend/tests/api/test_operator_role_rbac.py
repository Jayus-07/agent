"""test_operator_role_rbac.py — 运营角色双通道 + 审批/提权 RBAC（2026-09-16）

覆盖：
- resolve_operator_role：JWT 通道（X-User-Id + X-User-Roles，多角色取最高）、
  服务凭据通道（X-Internal-Token → admin）、两通道皆无 → 401/503
- approvals approve/reject：仅 admin 可处置（viewer → 403）
- PATCH /sys/users/{id}/role：仅 admin、角色枚举校验、404

approvals/auth_local 的外部协作（decide_request、DB 会话）全部打桩，
只测路由层的角色判定与响应语义。
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from backend.app.api.deps import OperatorIdentity, require_admin_user, resolve_operator_role
from backend.app.api.identity import require_product_identity
from backend.app.api.routes import approvals as approvals_mod
from backend.app.api.routes import auth_local
from backend.app.api.routes.approvals import router as approvals_router
from backend.app.api.routes.auth_local import sys_router

# ── resolve_operator_role：JWT 通道 ──────────────────────────

class _FakeRequest:
    def __init__(self, headers: dict | None = None):
        self.headers = headers or {}


@pytest.mark.anyio
async def test_operator_jwt_channel_takes_highest_role():
    req = _FakeRequest({"X-User-Id": "15", "X-Auth-Type": "jwt", "X-User-Roles": "viewer,editor,admin"})
    op = await resolve_operator_role(req)
    assert op.role == "admin"
    assert op.actor == "user:15"


@pytest.mark.anyio
async def test_operator_jwt_channel_viewer_stays_viewer():
    req = _FakeRequest({"X-User-Id": "15", "X-User-Roles": "viewer"})
    op = await resolve_operator_role(req)
    assert op.role == "viewer"


@pytest.mark.anyio
async def test_operator_jwt_unknown_roles_falls_back_to_service_token(monkeypatch):
    """旧令牌（无 roles claim）或未知角色 → 落到服务凭据通道，不冒充任何用户角色"""
    async def _fake_internal(request):
        return None

    monkeypatch.setattr("backend.app.api.deps.require_internal_token", _fake_internal)
    req = _FakeRequest({"X-User-Id": "15", "X-User-Roles": "unknown-role"})
    op = await resolve_operator_role(req)
    assert op.role == "admin"
    assert op.actor == "service:internal-token"


@pytest.mark.anyio
async def test_operator_no_credentials_raises(monkeypatch):
    async def _deny(request):
        raise HTTPException(status_code=401, detail="缺少内部令牌")

    monkeypatch.setattr("backend.app.api.deps.require_internal_token", _deny)
    with pytest.raises(HTTPException) as exc:
        await resolve_operator_role(_FakeRequest())
    assert exc.value.status_code == 401


# ── approvals：处置仅 admin ──────────────────────────────────

def _approvals_client(monkeypatch, role: str) -> TestClient:
    app = FastAPI()
    app.include_router(approvals_router)
    async def _require_admin():
        if role != "admin":
            raise HTTPException(status_code=403, detail="admin required")
        return OperatorIdentity(role="admin", actor="user:1")

    app.dependency_overrides[resolve_operator_role] = lambda: OperatorIdentity(
        role=role, actor="user:15" if role != "admin" else "user:1")
    app.dependency_overrides[require_admin_user] = _require_admin
    app.dependency_overrides[require_product_identity] = lambda: type(
        "Principal", (), {"tenant_id": "default"}
    )()
    client = TestClient(
        app,
        headers={
            "X-Auth-Type": "jwt",
            "X-User-Id": "user-1",
            "X-Tenant-Id": "default",
        },
        raise_server_exceptions=False,
    )
    # decide_request 打桩：返回一条已批准记录
    monkeypatch.setattr(approvals_mod, "decide_request",
                        lambda rid, approve, reviewer, reason, tenant_id="default": {
                            "id": rid, "status": "approved" if approve else "rejected",
                            "reviewer": reviewer, "reason": reason,
                            "tenant_id": tenant_id})
    monkeypatch.setattr(approvals_mod, "list_requests",
                        lambda **kwargs: [{"tenant_id": kwargs["tenant_id"]}])
    return client


@pytest.mark.parametrize("role,expect", [("viewer", 403), ("editor", 403), ("admin", 200)])
def test_approve_requires_admin(monkeypatch, role, expect):
    client = _approvals_client(monkeypatch, role)
    res = client.post("/approvals/req-1/approve", json={"reason": "已核对"})
    assert res.status_code == expect
    if expect == 200:
        body = res.json()
        assert body["ok"] is True and body["request"]["reviewer"] == "user:1"


def test_reject_requires_admin(monkeypatch):
    client = _approvals_client(monkeypatch, "viewer")
    res = client.post("/approvals/req-1/reject", json={"reason": "参数越界"})
    assert res.status_code == 403


def test_approve_reason_passthrough(monkeypatch):
    client = _approvals_client(monkeypatch, "admin")
    res = client.post("/approvals/req-1/approve", json={"reason": "SQL 已核对"})
    assert res.status_code == 200
    assert res.json()["request"]["reason"] == "SQL 已核对"


@pytest.mark.parametrize("action", ["approve", "reject"])
def test_approval_decision_returns_503_when_store_unavailable(monkeypatch, action):
    client = _approvals_client(monkeypatch, "admin")

    def unavailable(*args, **kwargs):
        raise approvals_mod.ApprovalStorageUnavailableError(
            "持久审批存储不可用，高风险操作已拒绝"
        )

    monkeypatch.setattr(approvals_mod, "decide_request", unavailable)
    response = client.post(f"/approvals/req-1/{action}", json={"reason": "检查"})

    assert response.status_code == 503
    assert "持久审批存储不可用" in response.json()["detail"]


def test_approval_list_requires_admin_and_scopes_tenant(monkeypatch):
    viewer = _approvals_client(monkeypatch, "viewer")
    assert viewer.get("/approvals").status_code == 403

    admin = _approvals_client(monkeypatch, "admin")
    response = admin.get("/approvals")
    assert response.status_code == 200
    assert response.json()["items"] == [{"tenant_id": "default"}]


# ── PATCH /sys/users/{id}/role：提权接口 ─────────────────────

class _FakeResult:
    def __init__(self, row=None, rows=None, scalar=None):
        self._row = row
        self._rows = rows if rows is not None else ([] if row is None else [row])
        self._scalar = scalar

    def mappings(self):
        return self

    def first(self):
        return self._row

    def all(self):
        return self._rows

    def scalar(self):
        return self._scalar


class _FakeSession:
    """最小 async session：execute 返回预设行，commit 记账"""

    def __init__(self, row):
        self._row = row
        self.committed = False

    async def execute(self, sql, params=None):
        statement = str(sql)
        if "pg_advisory_xact_lock" in statement:
            return _FakeResult()
        if "role = 'admin'" in statement and "FOR UPDATE" in statement:
            return _FakeResult(rows=[{"id": 1}])
        if statement.lstrip().startswith("SELECT id, username"):
            return _FakeResult(self._row)
        if statement.lstrip().startswith("SELECT agent_id"):
            return _FakeResult()
        if statement.lstrip().startswith("UPDATE auth.users"):
            if self._row is None:
                return _FakeResult()
            updated = dict(self._row)
            updated.update({
                "role": params["role"],
                "status": params.get("status", 1),
                "version": int(updated.get("version", 0)) + 1,
                "tenant_id": params["tenant_id"],
            })
            return _FakeResult(updated)
        return _FakeResult()

    async def commit(self):
        self.committed = True


def _auth_client(monkeypatch, role: str, db_row) -> TestClient:
    app = FastAPI()
    app.include_router(sys_router)

    import contextlib

    @contextlib.asynccontextmanager
    async def _fake_db():
        yield _FakeSession(db_row)

    monkeypatch.setattr(auth_local, "_db", _fake_db)
    client = TestClient(app, raise_server_exceptions=False)
    client.headers.update({
        "X-Auth-Type": "jwt",
        "X-User-Id": "1",
        "X-User-Roles": role,
        "X-Tenant-Id": "default",
    })
    return client


def test_change_role_rejects_non_admin(monkeypatch):
    client = _auth_client(monkeypatch, "viewer", None)
    res = client.patch("/sys/users/5/role", json={"role": "admin"})
    assert res.status_code == 403


def test_change_role_rejects_unknown_role_value(monkeypatch):
    client = _auth_client(monkeypatch, "admin", {"id": 5, "username": "u5", "role": "superuser"})
    res = client.patch("/sys/users/5/role", json={"role": "superuser"})
    assert res.status_code == 400
    assert "viewer/editor/admin" in res.json()["message"]


def test_change_role_ok(monkeypatch):
    client = _auth_client(monkeypatch, "admin", {"id": 5, "username": "u5", "role": "editor"})
    res = client.patch("/sys/users/5/role", json={"role": "editor"})
    assert res.status_code == 200
    body = res.json()["data"]
    assert body["role"] == "editor" and body["changedBy"] == "user:1"


def test_change_role_missing_user_404(monkeypatch):
    client = _auth_client(monkeypatch, "admin", None)
    res = client.patch("/sys/users/999/role", json={"role": "editor"})
    assert res.status_code == 404
