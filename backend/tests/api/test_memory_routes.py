"""test_memory_routes.py — 记忆 API 路由测试

覆盖 memory 路由的 HTTP 语义边界（这一层此前把所有失败都包成 200 + error 字段，
导致 PostgreSQL 认证失败在前端表现为"没有会话"，真因只能靠翻 PG 日志找到）：

- _raise_for_error 三个分支：正常 / 业务缺失(404) / 基础设施故障(503)
- GET /memory/sessions        — 成功 200、DB 故障 503
- DELETE /memory/sessions/{id} — 会话不存在 404
- _validate_config            — 配置缺失时抛 MemoryDatabaseUnavailable
- 异常处理器                   — MemoryDatabaseUnavailable → 503（而非 500 兜底）
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from backend.app.api.routes import memory as memory_route
from backend.app.exceptions import memory_db_unavailable_handler
from backend.memory.database import MemoryDatabaseUnavailable, _validate_config


# ─────────────────────────────────────────────────────────────
# _raise_for_error 单元行为
# ─────────────────────────────────────────────────────────────

def test_raise_for_error_passes_through_success():
    """无 error 字段 → 原样返回，不抛异常"""
    payload = {"sessions": [{"session_id": "s1"}], "total": 1}
    assert memory_route._raise_for_error(payload) is payload


def test_raise_for_error_maps_missing_session_to_404():
    """业务性缺失 → 404（不能当成基础设施故障）"""
    with pytest.raises(HTTPException) as exc:
        memory_route._raise_for_error({"ok": False, "error": "会话不存在"})
    assert exc.value.status_code == 404
    assert exc.value.detail == "会话不存在"


def test_raise_for_error_maps_infra_failure_to_503():
    """DB 连接类错误 → 503，且原始信息保留在 detail 里便于排查"""
    driver_msg = "connection was closed in the middle of operation"
    with pytest.raises(HTTPException) as exc:
        memory_route._raise_for_error({"sessions": [], "total": 0, "error": driver_msg})
    assert exc.value.status_code == 503
    assert driver_msg in exc.value.detail


# ─────────────────────────────────────────────────────────────
# 路由级：挂 memory router，替换 service 单例
# ─────────────────────────────────────────────────────────────

class _FakeService:
    """按需返回成功/失败载荷的假 MemoryService（记录收到的 user_id 供断言）"""

    def __init__(self, payload: dict):
        self._payload = payload
        self.seen_user_id: str | None = None
        self.seen_tenant_id: str | None = None
        self.seen_memory_id: str | None = None
        self.seen_session_id: str | None = None
        self.seen_before: str | None = None
        self.seen_before_session_id: str | None = None

    # 注：路由会传 limit/before（P1-12 加的分页参数）；fake 接收可变参数忽略
    async def list_sessions(self, user_id: str = "default", **kwargs: object) -> dict:
        self.seen_user_id = user_id
        self.seen_tenant_id = str(kwargs.get("tenant_id") or "")
        self.seen_before = kwargs.get("before")
        self.seen_before_session_id = kwargs.get("before_session_id")
        return self._payload

    async def get_profile(
        self, user_id: str = "default", tenant_id: str = "", **_: object,
    ) -> dict:
        self.seen_user_id = user_id
        self.seen_tenant_id = tenant_id
        return self._payload

    async def get_pending_profile(
        self, user_id: str = "default", tenant_id: str = "", **_: object,
    ) -> dict:
        self.seen_user_id = user_id
        self.seen_tenant_id = tenant_id
        return self._payload

    async def verify_profile_memory(
        self, user_id: str = "default", tenant_id: str = "",
        memory_id: str = "", **_: object,
    ) -> dict:
        self.seen_user_id = user_id
        self.seen_tenant_id = tenant_id
        self.seen_memory_id = memory_id
        return self._payload

    async def delete_profile_memory(
        self, user_id: str = "default", tenant_id: str = "", **kwargs: object,
    ) -> dict:
        self.seen_user_id = user_id
        self.seen_tenant_id = tenant_id
        self.seen_memory_id = str(kwargs.get("memory_id") or "")
        return self._payload

    async def get_profile(
        self, user_id: str = "default", tenant_id: str = "", **_: object,
    ) -> dict:
        self.seen_user_id = user_id
        self.seen_tenant_id = tenant_id
        return self._payload

    async def get_pending_profile(
        self, user_id: str = "default", tenant_id: str = "", **_: object,
    ) -> dict:
        self.seen_user_id = user_id
        self.seen_tenant_id = tenant_id
        return self._payload

    async def verify_profile_memory(
        self, user_id: str = "default", tenant_id: str = "",
        memory_id: str = "", **_: object,
    ) -> dict:
        self.seen_user_id = user_id
        self.seen_tenant_id = tenant_id
        self.seen_memory_id = memory_id
        return self._payload

    async def delete_profile_memory(
        self, user_id: str = "default", tenant_id: str = "", **kwargs: object,
    ) -> dict:
        self.seen_user_id = user_id
        self.seen_tenant_id = tenant_id
        self.seen_memory_id = str(kwargs.get("memory_id") or "")
        return self._payload

    async def get_session_messages(
        self, session_id: str, user_id: str | None = None,
        tenant_id: str | None = None, *, include_failed_attempts: bool = False,
    ) -> dict:
        self.seen_user_id = user_id
        self.seen_tenant_id = tenant_id
        self.seen_session_id = session_id
        return self._payload

    async def get_session_context(
        self, session_id: str, user_id: str | None = None,
        tenant_id: str | None = None,
    ) -> dict:
        self.seen_user_id = user_id
        self.seen_tenant_id = tenant_id
        self.seen_session_id = session_id
        return self._payload

    async def rename_session(
        self, session_id: str, title: str, user_id: str | None = None,
        tenant_id: str | None = None,
    ) -> dict:
        self.seen_user_id = user_id
        self.seen_tenant_id = tenant_id
        self.seen_session_id = session_id
        return self._payload

    async def delete_session(
        self, session_id: str, user_id: str | None = None,
        tenant_id: str | None = None,
    ) -> dict:
        self.seen_user_id = user_id
        self.seen_tenant_id = tenant_id
        self.seen_session_id = session_id
        return self._payload

    async def list_extraction_jobs(
        self, session_id: str, user_id: str, tenant_id: str = "", **_: object,
    ) -> dict:
        self.seen_user_id = user_id
        self.seen_tenant_id = tenant_id
        self.seen_session_id = session_id
        return self._payload


@pytest.fixture
def client_factory(monkeypatch):
    """构造只挂 memory router 的 app，service 由测试指定"""

    def _make(service) -> TestClient:
        monkeypatch.setattr(memory_route, "_get_service", lambda: service)
        app = FastAPI()
        app.add_exception_handler(MemoryDatabaseUnavailable, memory_db_unavailable_handler)
        app.include_router(memory_route.router)
        # raise_server_exceptions=False：让异常走 handler 而非直接抛给测试
        return TestClient(app, raise_server_exceptions=False)

    return _make


def test_list_sessions_success_returns_200(client_factory):
    service = _FakeService({"sessions": [{"session_id": "s1", "title": "t"}], "total": 1})
    client = client_factory(service)
    res = client.get(
        "/memory/agent/sessions?tenant_id=attacker",
        headers={
            "X-User-Id": "15", "X-Tenant-Id": "tenant-a", "X-Auth-Type": "jwt",
        },
    )
    assert res.status_code == 200
    assert res.json()["total"] == 1
    # 2026-09-16 按登录用户隔离：user_id 必须来自身份头，而非查询参数
    assert service.seen_user_id == "15"
    assert service.seen_tenant_id == "tenant-a"


def test_session_routes_pass_trusted_tenant_scope(client_factory):
    service = _FakeService({"messages": [], "session_id": "session-a"})
    client = client_factory(service)
    headers = {
        "X-User-Id": "15",
        "X-Tenant-Id": "tenant-a",
        "X-Auth-Type": "jwt",
    }

    for method, path, kwargs in (
        ("get", "/memory/agent/sessions/session-a", {}),
        ("get", "/memory/agent/sessions/session-a/context", {}),
        ("delete", "/memory/agent/sessions/session-a", {}),
        ("patch", "/memory/agent/sessions/session-a", {"json": {"title": "更新"}}),
    ):
        response = getattr(client, method)(path + "?tenant_id=attacker", headers=headers, **kwargs)
        assert response.status_code == 200
        assert service.seen_user_id == "15"
        assert service.seen_tenant_id == "tenant-a"
        assert service.seen_session_id == "session-a"


def test_list_sessions_guest_returns_401(client_factory):
    """未认证（无网关注入身份头）→ 401，不再落到 user_id="default" 共享桶"""
    client = client_factory(_FakeService({"sessions": [], "total": 0}))
    res = client.get("/memory/agent/sessions")
    assert res.status_code == 401


def test_shared_memory_path_is_disabled(client_factory):
    """共享旧路径无法确定产品身份，不能继续读写持久记忆。"""
    client = client_factory(_FakeService({"sessions": [], "total": 0}))
    res = client.get(
        "/memory/sessions",
        headers={
            "X-User-Id": "15", "X-Tenant-Id": "tenant-a", "X-Auth-Type": "jwt",
        },
    )
    assert res.status_code == 403


def test_product_memory_requires_trusted_tenant(client_factory):
    client = client_factory(_FakeService({"sessions": [], "total": 0}))
    res = client.get("/memory/agent/sessions", headers={"X-User-Id": "15"})
    assert res.status_code == 403


def test_customer_service_session_routes_use_canonical_store(monkeypatch, client_factory):
    from backend.customer_service import memory_history

    calls: dict[str, dict] = {}

    def fake_list_sessions(**kwargs):
        calls["list"] = kwargs
        return {
            "sessions": [{"session_id": "legacy-cs-session", "title": "客服对话"}],
            "total": 1,
        }

    def fake_get_session_messages(**kwargs):
        calls["get"] = kwargs
        return {"session_id": kwargs["session_id"], "messages": []}

    def fake_delete_session(**kwargs):
        calls["delete"] = kwargs
        return {"ok": True}

    def fake_rename_session(**kwargs):
        calls["rename"] = kwargs
        return {"ok": True}

    monkeypatch.setattr(memory_history, "list_sessions", fake_list_sessions)
    monkeypatch.setattr(memory_history, "get_session_messages", fake_get_session_messages)
    monkeypatch.setattr(memory_history, "delete_session", fake_delete_session)
    monkeypatch.setattr(memory_history, "rename_session", fake_rename_session)
    service = _FakeService({"messages": [], "session_id": "session-a"})
    client = client_factory(service)
    headers = {
        "X-User-Id": "15",
        "X-Tenant-Id": "tenant-a",
        "X-Auth-Type": "jwt",
    }

    listed = client.get(
        "/memory/customer-service/sessions?tenant_id=attacker&before_session_id=older",
        headers=headers,
    )
    assert listed.status_code == 200
    assert listed.json()["sessions"][0]["session_id"] == "legacy-cs-session"
    assert calls["list"] == {
        "user_id": "15",
        "tenant_id": "tenant-a",
        "limit": 50,
        "before": None,
        "before_session_id": "older",
    }

    read = client.get(
        "/memory/customer-service/sessions/legacy-cs-session", headers=headers,
    )
    assert read.status_code == 200
    deleted = client.delete(
        "/memory/customer-service/sessions/legacy-cs-session", headers=headers,
    )
    assert deleted.status_code == 200
    renamed = client.patch(
        "/memory/customer-service/sessions/legacy-cs-session",
        headers=headers, json={"title": "新标题"},
    )
    assert renamed.status_code == 200
    for action in ("get", "delete", "rename"):
        assert calls[action]["session_id"] == "legacy-cs-session"
        assert calls[action]["user_id"] == "15"
        assert calls[action]["tenant_id"] == "tenant-a"
    # 客服对话不再从只有 Agent 写入方的 Memory 表读取。
    assert service.seen_user_id is None
    assert service.seen_session_id is None


def test_list_sessions_rejects_self_reported_user_id(client_factory):
    """回归防护：?user_id= 自报参数必须被无视（隔离前的旧调用方式）"""
    service = _FakeService({"sessions": [], "total": 0})
    client = client_factory(service)
    res = client.get(
        "/memory/agent/sessions?user_id=999",
        headers={"X-User-Id": "15", "X-Tenant-Id": "tenant-a"},
    )
    assert res.status_code == 200
    assert service.seen_user_id == "15"


def test_list_sessions_passes_stable_cursor_to_service(client_factory):
    service = _FakeService({"sessions": [], "total": 0})
    client = client_factory(service)
    res = client.get(
        "/memory/agent/sessions?before=2026-10-10T12%3A00%3A00%2B00%3A00&before_session_id=s-1",
        headers={"X-User-Id": "15", "X-Tenant-Id": "tenant-a"},
    )
    assert res.status_code == 200
    assert service.seen_before == "2026-10-10T12:00:00+00:00"
    assert service.seen_before_session_id == "s-1"


def test_profile_uses_authenticated_tenant_scope(client_factory):
    service = _FakeService({"records": [], "total": 0})
    client = client_factory(service)
    res = client.get(
        "/memory/agent/profile?tenant_id=attacker",
        headers={
            "X-User-Id": "15",
            "X-Tenant-Id": "tenant-a",
            "X-Auth-Type": "jwt",
        },
    )
    assert res.status_code == 200
    assert service.seen_user_id == "15"
    assert service.seen_tenant_id == "tenant-a"


def test_delete_profile_memory_uses_owner_and_tenant_scope(client_factory):
    service = _FakeService({"ok": True, "memory_id": "m-1"})
    client = client_factory(service)
    res = client.delete(
        "/memory/agent/profile/m-1?user_id=attacker&tenant_id=other",
        headers={
            "X-User-Id": "15",
            "X-Tenant-Id": "tenant-a",
            "X-Auth-Type": "jwt",
        },
    )
    assert res.status_code == 200
    assert service.seen_user_id == "15"
    assert service.seen_tenant_id == "tenant-a"
    assert service.seen_memory_id == "m-1"


def test_delete_profile_memory_guest_returns_401(client_factory):
    client = client_factory(_FakeService({"ok": True}))
    res = client.delete("/memory/agent/profile/m-1")
    assert res.status_code == 401


def test_pending_profile_and_verify_use_authenticated_scope(client_factory):
    service = _FakeService({"ok": True, "memory_id": "m-1"})
    client = client_factory(service)
    headers = {
        "X-User-Id": "15",
        "X-Tenant-Id": "tenant-a",
        "X-Auth-Type": "jwt",
    }

    pending = client.get(
        "/memory/agent/profile/pending?tenant_id=attacker", headers=headers,
    )
    assert pending.status_code == 200
    assert service.seen_user_id == "15"
    assert service.seen_tenant_id == "tenant-a"

    verified = client.post(
        "/memory/agent/profile/m-1/verify?user_id=attacker", headers=headers,
    )
    assert verified.status_code == 200
    assert service.seen_user_id == "15"
    assert service.seen_tenant_id == "tenant-a"
    assert service.seen_memory_id == "m-1"


def test_extraction_status_uses_authenticated_scope(client_factory):
    service = _FakeService({"jobs": [{"status": "pending"}], "total": 1})
    client = client_factory(service)
    res = client.get(
        "/memory/agent/sessions/session-a/extractions?tenant_id=attacker",
        headers={
            "X-User-Id": "15",
            "X-Tenant-Id": "tenant-a",
            "X-Auth-Type": "jwt",
        },
    )
    assert res.status_code == 200
    assert res.json()["jobs"][0]["status"] == "pending"
    assert service.seen_user_id == "15"
    assert service.seen_tenant_id == "tenant-a"


def test_list_sessions_db_failure_returns_503_not_empty_200(client_factory):
    """回归防护：DB 挂掉不能再返回 200 + 空列表（那会被前端显示为"暂无记录"）"""
    client = client_factory(_FakeService(
        {"sessions": [], "total": 0, "error": "connection was closed in the middle of operation"}
    ))
    res = client.get(
        "/memory/agent/sessions",
        headers={"X-User-Id": "15", "X-Tenant-Id": "tenant-a"},
    )
    assert res.status_code == 503
    assert "记忆库不可用" in res.json()["detail"]


def test_delete_missing_session_returns_404(client_factory):
    client = client_factory(_FakeService({"ok": False, "error": "会话不存在"}))
    res = client.delete(
        "/memory/agent/sessions/does-not-exist",
        headers={"X-User-Id": "15", "X-Tenant-Id": "tenant-a"},
    )
    assert res.status_code == 404


def test_memory_db_unavailable_is_handled_as_503(client_factory):
    """配置缺失异常应命中专用 handler → 503，而不是落到 500 兜底"""

    class _BrokenService:
        async def list_sessions(self, user_id: str = "default", **_: object) -> dict:
            raise MemoryDatabaseUnavailable("PostgreSQL 连接配置缺失: PGPASSWORD")

    client = client_factory(_BrokenService())
    res = client.get(
        "/memory/agent/sessions",
        headers={"X-User-Id": "15", "X-Tenant-Id": "tenant-a"},
    )
    assert res.status_code == 503
    # HTTP 错误协议对依赖不可用统一使用 UPSTREAM_UNAVAILABLE；异常类名
    # 仅用于服务端日志，不作为外部契约泄露。
    assert res.json()["error"] == "UPSTREAM_UNAVAILABLE"
    # 完整配置细节只进日志，不能泄到 HTTP 响应体
    assert "PGPASSWORD" not in res.json()["detail"]


# ─────────────────────────────────────────────────────────────
# 配置校验：尽早暴露
# ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("missing_key,expected_env", [
    ("password", "PGPASSWORD"),
    ("user", "PGUSER"),
    ("dbname", "PGDATABASE"),
])
def test_validate_config_rejects_missing_field(monkeypatch, missing_key, expected_env):
    """缺任一必填项都要抛错，并在信息里点名对应环境变量"""
    from backend.memory import database as db_mod

    cfg = {"host": "localhost", "port": 5432, "dbname": "demo", "user": "postgres", "password": "pw"}
    cfg[missing_key] = ""
    monkeypatch.setattr(db_mod, "DB_CONFIG", cfg)

    with pytest.raises(MemoryDatabaseUnavailable) as exc:
        _validate_config()
    assert expected_env in str(exc.value)


def test_validate_config_accepts_complete_config(monkeypatch):
    from backend.memory import database as db_mod

    monkeypatch.setattr(db_mod, "DB_CONFIG", {
        "host": "localhost", "port": 5432, "dbname": "demo",
        "user": "postgres", "password": "pw",
    })
    _validate_config()  # 不抛异常即通过
