"""端到端：MCP 能力中心全链路验收（ADR-0011）。

真实依赖：PostgreSQL（MCP Registry 迁移已执行至 158，-m pg）+ 本地 mock MCP Server
（FastMCP Streamable HTTP，随机端口）。不使用真实外部服务，可重复执行。

覆盖验收场景：
  1  新增连接 → 发现工具 → 落库
  3  重复发现幂等；上游 Schema 变化 → 待重审
  4  未审核工具无法调用
  5  未授权产品无法调用已审核工具
  6  跨租户访问被拒（404）
  7  写操作工具不能裸测（只读测试门）
  8  连接异常 → 明确错误分类（error_class）
  9  停用连接/工具后新调用立即被拒
  10 配置变更无需重启（快照刷新生效）
  12 密钥不出现在任何 API 响应
  13 治理调用返回状态/耗时/错误码
  2  持久化由 DB 行断言（进程内快照每次从 DB 重读）
"""
from __future__ import annotations

import os
import re
import threading
import time
import uuid
from typing import Any

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from backend.app.api.routes import admin_bundles, admin_mcp

pytestmark = pytest.mark.pg

TENANT = "e2e-mcp-tenant"
GATEWAY_TRUST_SECRET = "mcp-e2e-gateway-trust"
ADMIN_HEADERS = {
    "X-Gateway-Trust": GATEWAY_TRUST_SECRET,
    "X-Auth-Type": "jwt",
    "X-User-Id": "u-e2e-admin",
    "X-User-Roles": "admin",
    "X-Tenant-Id": TENANT,
}
OTHER_TENANT_HEADERS = {
    "X-Gateway-Trust": GATEWAY_TRUST_SECRET,
    "X-Auth-Type": "jwt",
    "X-User-Id": "u-e2e-admin-b",
    "X-User-Roles": "admin",
    "X-Tenant-Id": "e2e-mcp-tenant-b",
}
SECRET_VALUE = f"sk-e2e-{uuid.uuid4().hex}"
_LOCAL_MEMORY_TEST_DB_RE = re.compile(r"^mcp_e2e_[a-f0-9]{12}_memory_test$")
_LOCAL_BUSINESS_TEST_DB_RE = re.compile(r"^mcp_e2e_[a-f0-9]{12}_business_test$")


def _assert_isolated_test_databases() -> None:
    """E2E 会清理测试租户记录，必须显式指向隔离的 *_test 数据库。"""
    from backend.config.database import BUSINESS_DB_CONFIG, MEMORY_DB_CONFIG

    expected_memory = os.getenv("MCP_E2E_TEST_PGDATABASE", "").strip()
    expected_business = os.getenv("MCP_E2E_TEST_BUSINESS_PGDATABASE", "").strip()
    in_github_actions = os.getenv("GITHUB_ACTIONS", "").lower() == "true"
    memory_name_is_safe = (
        expected_memory == "agent_memory_test"
        if in_github_actions
        else bool(_LOCAL_MEMORY_TEST_DB_RE.fullmatch(expected_memory))
    )
    if (
        not expected_memory
        or MEMORY_DB_CONFIG["dbname"] != expected_memory
        or not memory_name_is_safe
    ):
        raise RuntimeError(
            "MCP E2E 拒绝非隔离 Memory 库；必须设置 MCP_E2E_TEST_PGDATABASE，"
            "GitHub Actions 使用 agent_memory_test，本地必须用带随机后缀的 mcp_e2e 库名"
        )
    business_name_is_safe = (
        expected_business == "agent_business_test"
        if in_github_actions
        else bool(_LOCAL_BUSINESS_TEST_DB_RE.fullmatch(expected_business))
    )
    if (
        not expected_business
        or BUSINESS_DB_CONFIG["dbname"] != expected_business
        or not business_name_is_safe
    ):
        raise RuntimeError(
            "MCP E2E 拒绝非隔离 Business 库；必须设置 "
            "MCP_E2E_TEST_BUSINESS_PGDATABASE；GitHub Actions 使用 "
            "agent_business_test，本地必须用带随机后缀的 mcp_e2e 库名"
        )
    if (
        MEMORY_DB_CONFIG["host"] not in {"localhost", "127.0.0.1", "::1"}
        or BUSINESS_DB_CONFIG["host"] != MEMORY_DB_CONFIG["host"]
        or BUSINESS_DB_CONFIG["port"] != MEMORY_DB_CONFIG["port"]
    ):
        raise RuntimeError("MCP E2E 仅允许同一台本机隔离 PostgreSQL")


# ── mock MCP servers ─────────────────────────────────────────

def _build_app_v1():
    # mcp SDK 内置 FastMCP（宿主与容器都有 mcp 依赖，不引入第二依赖）
    from mcp.server.fastmcp import FastMCP

    mcp = FastMCP("e2e-mcp-server")

    @mcp.tool()
    def echo(query: str) -> dict:
        """回显查询（E2E 只读工具 v1）"""
        return {"status": "success", "data": {"echo": query}}

    @mcp.tool()
    def write_record(text: str) -> dict:
        """写入记录（E2E 写工具）"""
        return {"status": "success", "data": {"written": text}}

    return mcp.streamable_http_app()


def _build_app_v2():
    """echo 的 Schema 发生变化（新增必填参数 extra）→ 漂移检测用。"""
    from mcp.server.fastmcp import FastMCP

    mcp = FastMCP("e2e-mcp-server")

    @mcp.tool()
    def echo(query: str, extra: int) -> dict:
        """回显查询（E2E 只读工具 v2，Schema 已变化）"""
        return {"status": "success", "data": {"echo": query, "extra": extra}}

    return mcp.streamable_http_app()


def _start_uvicorn(app) -> tuple[Any, int, threading.Thread]:
    import uvicorn

    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 15
    while time.time() < deadline and not server.started:
        time.sleep(0.05)
    if not server.started:
        raise RuntimeError("mock MCP server 启动超时")
    port = server.servers[0].sockets[0].getsockname()[1]
    return server, port, thread


@pytest.fixture(scope="module")
def mock_ports():
    server_a, port_a, thread_a = _start_uvicorn(_build_app_v1())
    server_b, port_b, thread_b = _start_uvicorn(_build_app_v2())
    server_rest, port_rest, thread_rest = _start_uvicorn(_build_rest_app())
    servers = (server_a, server_b, server_rest)
    threads = (thread_a, thread_b, thread_rest)
    try:
        yield {"a": port_a, "b": port_b, "rest": port_rest}
    finally:
        try:
            # 模块收尾兜底：清理历史轮残留的孤儿 bundle（name 固定可寻址；失败
            # 路径中断 finally 时 grants/bundle 会留在共享 memory 库，毒掉并行
            # suite 的 consistency 对账——v25/v26 run 实证）
            _db_exec(
                "DELETE FROM ai.product_bundle_grants WHERE bundle_id IN "
                "(SELECT id FROM ai.capability_bundles WHERE name = '补货分析包')")
            _db_exec("DELETE FROM ai.capability_bundles WHERE name = '补货分析包'")
        finally:
            for server in servers:
                server.should_exit = True
            for thread in threads:
                thread.join(timeout=5)


# ── DB 前置 ──────────────────────────────────────────────────

def _db_exec(sql: str, params: dict | None = None):
    from backend.infra.db import get_memory_engine

    raw = get_memory_engine().raw_connection()
    try:
        with raw.cursor() as cur:
            cur.execute(sql, params or {})
        raw.commit()
    finally:
        raw.close()


def _db_rows(sql: str, params: dict | None = None):
    from psycopg2.extras import RealDictCursor

    from backend.infra.db import get_memory_engine

    raw = get_memory_engine().raw_connection()
    try:
        with raw.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(sql, params or {})
            return [dict(r) for r in cur.fetchall()]
    finally:
        raw.close()


@pytest.fixture(autouse=True)
def _local_gateway_and_network(monkeypatch):
    """为本地 E2E 显式模拟可信网关注入和私网范围内的 loopback mock。"""
    from backend.config import auth as auth_config
    from backend.tools import url_guard

    monkeypatch.setattr(auth_config, "GATEWAY_TRUST_SECRET", GATEWAY_TRUST_SECRET)
    original_blocked_reason = url_guard._blocked_reason

    def allow_local_mock(ip, *, allow_private):
        if allow_private and ip.is_loopback:
            return None
        return original_blocked_reason(ip, allow_private=allow_private)

    monkeypatch.setattr(url_guard, "_blocked_reason", allow_local_mock)


@pytest.fixture(autouse=True)
def _clean_tables():
    _assert_isolated_test_databases()
    try:
        _db_exec("SELECT auth_config FROM ai.mcp_connections LIMIT 0")
    except Exception as exc:  # noqa: BLE001
        pytest.fail(
            "隔离 MCP E2E 数据库必须完成迁移 158 "
            f"（{type(exc).__name__}）",
            pytrace=False,
        )
    _db_exec("DELETE FROM ai.mcp_connections WHERE tenant_id = %(t)s",
             {"t": TENANT})
    _db_exec("DELETE FROM ai.mcp_connections WHERE tenant_id = %(t)s",
             {"t": "e2e-mcp-tenant-b"})
    from backend.infra.bundle_registry import store as bundle_store
    from backend.infra.mcp_registry import store as mcp_store

    mcp_store.reset_for_tests()
    bundle_store.reset_for_tests()
    yield
    _db_exec("DELETE FROM ai.mcp_connections WHERE tenant_id = %(t)s",
             {"t": TENANT})
    _db_exec("DELETE FROM ai.mcp_connections WHERE tenant_id = %(t)s",
             {"t": "e2e-mcp-tenant-b"})
    mcp_store.reset_for_tests()
    bundle_store.reset_for_tests()


@pytest.fixture()
def client(monkeypatch):
    """最小 app + 幂等旁路（幂等机制由共享设施保障，本测试聚焦 MCP 链路）。"""
    from cryptography.fernet import Fernet

    from backend.shared import crypto

    # MCP 连接凭据必须加密；E2E 使用临时测试密钥，不依赖开发机或 CI 的 .env。
    monkeypatch.setenv("SECRETS_ENCRYPTION_KEY", Fernet.generate_key().decode())
    crypto.invalidate_fernet_cache()
    monkeypatch.setattr(
        admin_mcp, "run_governance_mutation",
        lambda request, operator, operation, payload, callback: callback())
    app = FastAPI()
    app.include_router(admin_mcp.router)
    test_client = TestClient(app, raise_server_exceptions=False)
    try:
        yield test_client
    finally:
        try:
            test_client.close()
        finally:
            crypto.invalidate_fernet_cache()


def _create_connection(client, mock_ports, **overrides):
    body = {
        "name": "e2e-srv",
        "base_url": f"http://127.0.0.1:{mock_ports['a']}/mcp",
        "auth_type": "static_bearer",
        "secret": SECRET_VALUE,
        "network_scope": "private",  # 本地 mock server = 内网目标
        "enabled": True,
    }
    body.update(overrides)
    r = client.post("/admin/mcp/connections", headers=ADMIN_HEADERS, json=body)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _discover(client, conn_id):
    r = client.post(f"/admin/mcp/connections/{conn_id}/discover",
                    headers=ADMIN_HEADERS)
    assert r.status_code == 200, r.text
    return r.json()


def _tools_of(client, conn_id):
    r = client.get(f"/admin/mcp/connections/{conn_id}/tools",
                   headers=ADMIN_HEADERS)
    assert r.status_code == 200, r.text
    return {t["tool_name"]: t for t in r.json()["tools"]}


def _approve(client, tool_id, **gov_overrides):
    gov = {"operation": "read", "risk_level": "R1",
           "confirmation_policy": "none", "timeout_ms": 15000,
           "planner_example": {"query": "回显"}}
    gov.update(gov_overrides)
    r = client.post(f"/admin/mcp/tools/{tool_id}/review",
                    headers=ADMIN_HEADERS,
                    json={"action": "approve", "governance": gov,
                          "examples": ["帮我回显一段文字", "把这句话原样返回"],
                          "notes": "E2E 审核"})
    assert r.status_code == 200, r.text
    return r.json()


def _invoke(client, tool_id, arguments, product="internal"):
    return client.post(f"/admin/mcp/tools/{tool_id}/test-invoke",
                       headers=ADMIN_HEADERS,
                       json={"arguments": arguments, "product_key": product})


class TestEndToEnd:
    def test_full_lifecycle(self, client, mock_ports):
        """连接 → 测试 → 发现 → 审核 → 授权 → 调用 → 漂移 → 停用。"""
        # ── 1. 新增连接（凭据密文入库，响应无明文）──
        conn_id = _create_connection(client, mock_ports)
        assert conn_id.startswith("mcp_conn_")
        detail = client.get(f"/admin/mcp/connections/{conn_id}",
                            headers=ADMIN_HEADERS).json()
        assert detail["credential"]["configured"] is True
        assert detail["credential"]["last4"] == SECRET_VALUE[-4:]
        assert SECRET_VALUE not in str(detail)  # 密钥绝不回显

        # ── 2. 连接测试（真实握手 + 耗时）──
        test = client.post(f"/admin/mcp/connections/{conn_id}/test",
                           headers=ADMIN_HEADERS).json()
        assert test["ok"] is True, test
        assert test["tool_count"] == 2
        assert test["elapsed_ms"] >= 0

        # ── 3. 首次发现：两个工具，pending（不可执行）──
        d1 = _discover(client, conn_id)
        assert d1["ok"] is True
        assert {n["tool"] for n in d1["new"]} == {"echo", "write_record"}
        tools = _tools_of(client, conn_id)
        assert tools["echo"]["status"] == "pending"
        assert tools["echo"]["capability"] == "mcp.e2e_srv__echo"

        # ── 4. 重复发现：幂等（unchanged）──
        d2 = _discover(client, conn_id)
        assert d2["ok"] is True
        assert len(d2["unchanged"]) == 2
        assert not d2["new"] and not d2["changed"]

        # ── 5. 未审核 → 无法测试调用（运行时未生效）──
        echo_id = tools["echo"]["id"]
        r = _invoke(client, echo_id, {"query": "hi"})
        assert r.status_code == 409
        assert "未在运行时生效" in r.json()["message"]

        # ── 6. 审核 echo（只读）→ 授权前产品身份调用被拒 ──
        _approve(client, echo_id)
        overview = client.get("/admin/mcp/overview",
                              headers=ADMIN_HEADERS).json()
        assert "mcp.e2e_srv__echo" in overview["active_tools"]
        r = _invoke(client, echo_id, {"query": "hi"}, product="agent")
        assert r.status_code == 200
        body = r.json()
        assert body["tool_status"] != "success"
        assert body["error_code"] == "product_capability_denied"

        # ── 7. internal 身份可调用（服务运维语义）──
        r = _invoke(client, echo_id, {"query": "hello-e2e"})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["tool_status"] == "success", body
        assert body["result"]["data"]["echo"] == "hello-e2e"
        assert body["elapsed_ms"] >= 0

        # ── 8. 授权 agent 产品后，agent 身份可调用（B3 核心）──
        grant = client.post(f"/admin/mcp/tools/{echo_id}/grants",
                            headers=ADMIN_HEADERS,
                            json={"product_key": "agent"})
        assert grant.status_code == 200
        r = _invoke(client, echo_id, {"query": "agent-call"},
                    product="agent")
        body = r.json()
        assert body["tool_status"] == "success", body
        assert body["result"]["data"]["echo"] == "agent-call"
        # 未授权的 customer_service 仍被拒
        r = _invoke(client, echo_id, {"query": "x"},
                    product="customer_service")
        assert r.json()["error_code"] == "product_capability_denied"

        # ── 9. 非法参数被治理 Schema 拒绝（unknown 参数/类型错误）──
        r = _invoke(client, echo_id, {"query": 123})
        assert r.json()["tool_status"] != "success"
        assert r.json()["error_code"] == "invalid_param"

        # ── 10. 写工具：审核为写操作后禁止裸测 ──
        write_id = tools["write_record"]["id"]
        _approve(client, write_id, operation="update", risk_level="R2",
                 confirmation_policy="user_confirmation")
        r = _invoke(client, write_id, {"text": "x"})
        assert r.status_code == 409
        assert "只读" in r.json()["message"]

        # ── 11. Schema 漂移：换上游（v2 Schema）再发现 → 待重审 + 失效 ──
        upd = client.put(f"/admin/mcp/connections/{conn_id}",
                         headers=ADMIN_HEADERS,
                         json={"base_url": f"http://127.0.0.1:{mock_ports['b']}/mcp"})
        assert upd.status_code == 200, upd.text
        d3 = _discover(client, conn_id)
        assert d3["ok"] is True
        changed = {c["tool"]: c["reason"] for c in d3["changed"]}
        assert changed.get("echo") == "schema_changed_rereview_required"
        tools_after = _tools_of(client, conn_id)
        assert tools_after["echo"]["schema_changed"] is True
        # 漂移的 approved 工具立即退出运行时
        r = _invoke(client, echo_id, {"query": "hi"})
        assert r.status_code == 409
        # 重新审核后恢复（approved_hash 更新为新内容）
        _approve(client, echo_id)
        r = _invoke(client, echo_id, {"query": "v2-call", "extra": 1})
        assert r.json()["tool_status"] == "success"
        assert r.json()["result"]["data"]["extra"] == 1

        # ── 12. 停用工具 → 新调用立即被拒 ──
        dis = client.post(f"/admin/mcp/tools/{echo_id}/disable",
                          headers=ADMIN_HEADERS)
        assert dis.status_code == 200
        r = _invoke(client, echo_id, {"query": "hi"})
        assert r.status_code == 409

        # ── 13. 停用连接 → 其余工具也退出运行时 ──
        r = client.post(f"/admin/mcp/connections/{conn_id}/disable",
                        headers=ADMIN_HEADERS)
        assert r.status_code == 200
        overview = client.get("/admin/mcp/overview",
                              headers=ADMIN_HEADERS).json()
        assert "mcp.e2e_srv__write_record" not in overview["active_tools"]

        # ── 14. 持久化：DB 行存在（重启语义 = 快照从 DB 重读）──
        rows = _db_rows(
            "SELECT capability_slug, status FROM ai.mcp_tools "
            "WHERE connection_id = %(c)s", {"c": conn_id})
        assert {r["capability_slug"]: r["status"] for r in rows} == {
            "e2e_srv__echo": "disabled",
            # write_record 在换到 v2 server 后上游消失 → retired（步骤 11）
            "e2e_srv__write_record": "retired",
        }
        grants = _db_rows(
            "SELECT product_key, enabled FROM ai.mcp_tool_grants "
            "WHERE tool_id = %(t)s", {"t": echo_id})
        assert grants and grants[0]["product_key"] == "agent"

        # ── 15. 凭据密文落库（无明文）──
        cred = _db_rows(
            "SELECT secret_cipher, secret_fingerprint FROM "
            "ai.mcp_connection_credentials WHERE connection_id = %(c)s",
            {"c": conn_id})
        assert cred and SECRET_VALUE not in cred[0]["secret_cipher"]
        assert cred[0]["secret_cipher"].startswith("enc:") or cred[0]["secret_cipher"]

    def test_cross_tenant_isolation(self, client, mock_ports):
        """跨租户：连接与工具详情对他租户管理员 404。"""
        conn_id = _create_connection(client, mock_ports)
        _discover(client, conn_id)
        r = client.get(f"/admin/mcp/connections/{conn_id}",
                       headers=OTHER_TENANT_HEADERS)
        assert r.status_code == 404
        r = client.get(f"/admin/mcp/connections/{conn_id}/tools",
                       headers=OTHER_TENANT_HEADERS)
        assert r.status_code == 404
        # 他租户也不能删
        r = client.delete(f"/admin/mcp/connections/{conn_id}",
                          headers=OTHER_TENANT_HEADERS)
        assert r.status_code == 404

    def test_connection_failure_is_explicit(self, client, mock_ports):
        """连接异常 → 明确错误分类，不伪装成功（场景 8）。"""
        conn_id = _create_connection(
            client, mock_ports,
            base_url="http://127.0.0.1:1/mcp",  # 不可达端口
            name="e2e-dead")
        r = client.post(f"/admin/mcp/connections/{conn_id}/test",
                        headers=ADMIN_HEADERS)
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] is False
        assert body["error_class"] in ("connection_failed", "timeout",
                                       "handshake_failed")
        assert body["error"]
        # 连接状态落库为 error
        detail = client.get(f"/admin/mcp/connections/{conn_id}",
                            headers=ADMIN_HEADERS).json()
        assert detail["status"] == "error"
        assert detail["last_error"]

    def test_delete_blocked_by_references(self, client, mock_ports):
        """存在工具记录/授权时删除被拒（409），避免悬空引用。"""
        conn_id = _create_connection(client, mock_ports)
        _discover(client, conn_id)
        r = client.delete(f"/admin/mcp/connections/{conn_id}",
                          headers=ADMIN_HEADERS)
        assert r.status_code == 409
        assert "工具记录" in r.json()["message"]
        # 清理工具（停用不删行——用直接 DB 清理模拟管理员清理）后可删
        _db_exec("DELETE FROM ai.mcp_tools WHERE connection_id = %(c)s",
                 {"c": conn_id})
        r = client.delete(f"/admin/mcp/connections/{conn_id}",
                          headers=ADMIN_HEADERS)
        assert r.status_code == 200

    def test_refresh_from_db_survives_process_restart_semantics(
            self, client, mock_ports):
        """快照从 DB 全量重读：reset（模拟新进程）后 refresh 恢复一致视图。"""
        from backend.infra.mcp_registry import store as mcp_store

        conn_id = _create_connection(client, mock_ports)
        _discover(client, conn_id)
        tools = _tools_of(client, conn_id)
        _approve(client, tools["echo"]["id"])
        client.post(f"/admin/mcp/tools/{tools['echo']['id']}/grants",
                    headers=ADMIN_HEADERS, json={"product_key": "agent"})
        # 模拟新进程：清空内存快照 → 从 DB 重建
        mcp_store.reset_for_tests()
        assert not mcp_store.snapshot().tools
        import asyncio

        assert asyncio.run(mcp_store.refresh())
        snap = mcp_store.snapshot()
        assert "mcp.e2e_srv__echo" in snap.tools
        assert ("agent", "mcp.e2e_srv__echo", TENANT) in snap.grants


class TestReviewConcurrency:
    def test_stale_review_rejected_by_cas(self, client, mock_ports, monkeypatch):
        """E05：审核读取工具行之后、写库之前，再次发现改写了 content_hash
        ——旧审核必须被 CAS 拒绝（409），绝不能用旧摘要覆盖新内容并清掉
        漂移标记（否则未审核的新 Schema 会获得执行权限）。"""
        conn_id = _create_connection(client, mock_ports)
        _discover(client, conn_id)
        echo_id = _tools_of(client, conn_id)["echo"]["id"]

        # 审核员所见 = 发现之前的旧行（并发窗口：读取 → 发现改写 → 提交审核）
        stale_row = admin_mcp._load_tool(echo_id, TENANT)

        upd = client.put(
            f"/admin/mcp/connections/{conn_id}", headers=ADMIN_HEADERS,
            json={"base_url": f"http://127.0.0.1:{mock_ports['b']}/mcp"})
        assert upd.status_code == 200, upd.text
        _discover(client, conn_id)

        current = admin_mcp._load_tool(echo_id, TENANT)
        assert current["content_hash"] != stale_row["content_hash"]

        # 让本次 review 请求读到旧行（等价于读取发生在发现之前）
        orig_load = admin_mcp._load_tool

        def stale_loader(tid, tenant):
            return stale_row if tid == echo_id else orig_load(tid, tenant)

        monkeypatch.setattr(admin_mcp, "_load_tool", stale_loader)
        r = client.post(f"/admin/mcp/tools/{echo_id}/review",
                        headers=ADMIN_HEADERS,
                        json={"action": "approve",
                              "governance": {"operation": "read",
                                             "risk_level": "R1"},
                              "examples": ["a", "b"], "notes": "并发旧审核"})
        assert r.status_code == 409, r.text
        assert "已变化" in r.json()["message"]

        # 事实源未被旧审核污染：仍 pending、无 approved_hash、hash 保持新版
        row = _db_rows(
            "SELECT status, content_hash, approved_hash, schema_changed "
            "FROM ai.mcp_tools WHERE id = %(i)s", {"i": echo_id})[0]
        assert row["status"] == "pending"
        assert not row["approved_hash"]  # 列默认 ''，用 falsy 断言
        assert row["content_hash"] == current["content_hash"]

    def test_fresh_review_still_succeeds_after_cas(self, client, mock_ports):
        """CAS 不误伤正常路径：基于当前版本的审核照常通过。"""
        conn_id = _create_connection(client, mock_ports)
        _discover(client, conn_id)
        echo_id = _tools_of(client, conn_id)["echo"]["id"]
        _approve(client, echo_id)
        row = _db_rows(
            "SELECT status, approved_hash, content_hash "
            "FROM ai.mcp_tools WHERE id = %(i)s", {"i": echo_id})[0]
        assert row["status"] == "approved"
        assert row["approved_hash"] == row["content_hash"]


# ═══════════════════════════════════════════════════
# Batch 1：HTTP API Tool（统一注册表扩展，ADR-0011）
# ═══════════════════════════════════════════════════

def _build_rest_app():
    """最小 REST mock：订单/销售/库存端点（供 HTTP 工具出网与多工具路径）。"""
    from fastapi.responses import JSONResponse

    app = FastAPI()
    calls: list[tuple] = []
    # 可变的补货建议存储（PUT 后 GET 可见 → 验证跨工具数据传递）
    replenishments: dict[str, dict] = {}

    @app.get("/orders/{order_id}")
    def get_order(order_id: str, verbose: str = ""):
        calls.append(("GET", order_id, verbose))
        return {"order_id": order_id, "status": "shipped",
                "verbose": bool(verbose)}

    @app.post("/records")
    async def create_record(request: dict):
        calls.append(("POST", request.get("text", "")))
        return JSONResponse({"created": True, "text": request.get("text", "")},
                            status_code=201)

    @app.get("/sales/{sku}")
    def get_sales(sku: str, days: int = 30):
        calls.append(("GET-sales", sku, days))
        return {"sku": sku, "days": days, "sold": 42}

    @app.get("/inventory/{sku}")
    def get_inventory(sku: str):
        calls.append(("GET-inventory", sku))
        return {"sku": sku, "stock": 3}

    @app.put("/replenishment/{sku}")
    async def put_replenishment(sku: str, raw: Request):
        # body_from 语义：body 就是所引参数的 JSON 值（此处为整数数量）
        body = await raw.json()
        calls.append(("PUT-replenishment", sku, body))
        replenishments[sku] = {"quantity": body}
        return {"sku": sku, "planned": True, "quantity": body}

    @app.get("/replenishment/{sku}")
    def get_replenishment(sku: str):
        plan = replenishments.get(sku)
        if plan is None:
            return JSONResponse({"error": "not_found"}, status_code=404)
        return {"sku": sku, **plan}

    app.state.calls = calls
    app.state.replenishments = replenishments
    return app


class TestHttpApiTools:
    """HTTP API 工具全链路：连接 → 登记 → 审核 → 授权 → 调用 → 漂移。"""

    def test_http_tool_full_lifecycle(self, client, mock_ports):
        from backend.infra.mcp_registry import store as mcp_store

        # ── 1. 创建 http_api 连接 ──
        r = client.post("/admin/mcp/connections", headers=ADMIN_HEADERS, json={
            "name": "rest-api", "base_url": f"http://127.0.0.1:{mock_ports['rest']}",
            "transport": "http_api", "network_scope": "private", "enabled": True,
        })
        assert r.status_code == 200, r.text
        rest_conn = r.json()["id"]

        # ── 2. 登记 GET 工具（path 模板 + query 模板）──
        r = client.post(
            f"/admin/mcp/connections/{rest_conn}/tools/manual",
            headers=ADMIN_HEADERS,
            json={
                "tool_name": "get_order",
                "description": "查询订单状态",
                "invocation": {
                    "method": "GET",
                    "path": "/orders/{order_id}",
                    "query": {"verbose": "{verbose}"},
                },
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "order_id": {"type": "string"},
                        "verbose": {"type": "string"},
                    },
                    "required": ["order_id"],
                },
            })
        assert r.status_code == 200, r.text
        get_order_id = r.json()["tool_id"]
        assert r.json()["capability"] == "mcp.rest_api__get_order"
        assert r.json()["status"] == "pending"

        # ── 3. MCP 连接上手工登记被拒（transport 隔离）──
        mcp_conn = _create_connection(client, mock_ports)
        r = client.post(
            f"/admin/mcp/connections/{mcp_conn}/tools/manual",
            headers=ADMIN_HEADERS,
            json={"tool_name": "x", "invocation": {"method": "GET",
                                                   "path": "/x"}})
        assert r.status_code == 400
        assert r.json()["code"] == "TRANSPORT_MISMATCH"

        # ── 4. 非法 invocation（引用未声明参数）登记被拒 ──
        r = client.post(
            f"/admin/mcp/connections/{rest_conn}/tools/manual",
            headers=ADMIN_HEADERS,
            json={"tool_name": "bad", "invocation": {
                "method": "GET", "path": "/orders/{missing}"}})
        assert r.status_code == 400
        assert "未声明参数" in r.json()["message"]

        # ── 5. slug 冲突拒绝 ──
        r = client.post(
            f"/admin/mcp/connections/{rest_conn}/tools/manual",
            headers=ADMIN_HEADERS,
            json={"tool_name": "get_order",
                  "invocation": {"method": "GET", "path": "/orders/{order_id}"},
                  "input_schema": {"type": "object",
                                   "properties": {"order_id": {}}}})
        assert r.status_code == 409

        # ── 6. 审核 → 授权 → 只读测试调用（真实 HTTP 出网）──
        _approve(client, get_order_id)
        r = client.post(
            f"/admin/mcp/tools/{get_order_id}/grants",
            headers=ADMIN_HEADERS, json={"product_key": "agent"})
        assert r.status_code == 200, r.text
        r = _invoke(client, get_order_id, {"order_id": "ORD-9",
                                           "verbose": "1"})
        assert r.status_code == 200, r.text
        assert r.json()["tool_status"] == "success"
        assert r.json()["result"]["data"]["order_id"] == "ORD-9"
        assert r.json()["result"]["data"]["verbose"] is True

        # ── 7. pending 工具不出现在运行时快照 ──
        # （write_record 保持 pending，仅登记）
        r = client.post(
            f"/admin/mcp/connections/{rest_conn}/tools/manual",
            headers=ADMIN_HEADERS,
            json={"tool_name": "write_record", "description": "写入记录",
                  "invocation": {"method": "POST", "path": "/records",
                                 "body_from": "text"},
                  "input_schema": {"type": "object",
                                   "properties": {"text": {"type": "string"}},
                                   "required": ["text"]}})
        assert r.status_code == 200, r.text
        write_id = r.json()["tool_id"]
        r = _invoke(client, write_id, {"text": "x"})
        assert r.status_code == 409  # 未审核工具不可调用

        # ── 8. 编辑 approved 工具调用定义 → 漂移（退出运行时）──
        r = client.put(f"/admin/mcp/tools/{get_order_id}/invocation",
                       headers=ADMIN_HEADERS,
                       json={"description": "查询订单状态 v2",
                             "invocation": {"method": "GET",
                                            "path": "/orders/{order_id}"},
                             "input_schema": {
                                 "type": "object",
                                 "properties": {"order_id": {"type": "string"}},
                                 "required": ["order_id"]}})
        assert r.status_code == 200, r.text
        assert r.json()["schema_changed"] is True
        assert r.json()["version"] == 2
        r = _invoke(client, get_order_id, {"order_id": "ORD-9"})
        assert r.status_code == 409  # 漂移立即退出运行时

        # ── 9. 重审恢复 ──
        _approve(client, get_order_id)
        r = _invoke(client, get_order_id, {"order_id": "ORD-10"})
        assert r.status_code == 200, r.text
        assert r.json()["tool_status"] == "success"

        # ── 10. 持久化：invocation 落库、快照版本可追溯 ──
        rows = _db_rows(
            "SELECT invocation FROM ai.mcp_tools WHERE id = %(i)s",
            {"i": get_order_id})
        assert rows[0]["invocation"]["method"] == "GET"
        assert rows[0]["invocation"]["path"] == "/orders/{order_id}"
        snaps = _db_rows(
            "SELECT discovery_version, invocation FROM ai.mcp_tool_snapshots "
            "WHERE tool_id = %(i)s ORDER BY discovery_version",
            {"i": get_order_id})
        assert [s["discovery_version"] for s in snaps] == [1, 2]
        assert snaps[0]["invocation"]["query"] == {"verbose": "{verbose}"}
        assert not (snaps[1]["invocation"].get("query") or {})

        # 清理
        _db_exec("DELETE FROM ai.mcp_connections WHERE id = %(c)s",
                 {"c": rest_conn})
        _db_exec("DELETE FROM ai.mcp_connections WHERE id = %(c)s",
                 {"c": mcp_conn})
        mcp_store.reset_for_tests()


class TestHttpApiProbe:
    def test_http_api_connection_probe(self, client, mock_ports):
        """http_api 连接的 /test：HEAD 探活（不要求根路径有路由）。"""
        r = client.post("/admin/mcp/connections", headers=ADMIN_HEADERS, json={
            "name": "probe-api",
            "base_url": f"http://127.0.0.1:{mock_ports['rest']}",
            "transport": "http_api", "network_scope": "private"})
        assert r.status_code == 200, r.text
        conn_id = r.json()["id"]
        try:
            r = client.post(f"/admin/mcp/connections/{conn_id}/test",
                            headers=ADMIN_HEADERS)
            assert r.status_code == 200, r.text
            body = r.json()
            # mock REST 服务根路径无路由 → 404，探活验证可达性仍算成功
            assert body["ok"] is True
            assert body["transport"] == "http_api"
            detail = client.get(f"/admin/mcp/connections/{conn_id}",
                                headers=ADMIN_HEADERS).json()
            assert detail["status"] == "connected"
        finally:
            _db_exec("DELETE FROM ai.mcp_connections WHERE id = %(c)s",
                     {"c": conn_id})

    def test_http_api_probe_unreachable(self, client):
        """不可达端口：探活显式失败（ok=False + error_class），不伪装成功。"""
        r = client.post("/admin/mcp/connections", headers=ADMIN_HEADERS, json={
            "name": "probe-dead", "base_url": "http://127.0.0.1:1",
            "transport": "http_api", "network_scope": "private"})
        assert r.status_code == 200, r.text
        conn_id = r.json()["id"]
        try:
            r = client.post(f"/admin/mcp/connections/{conn_id}/test",
                            headers=ADMIN_HEADERS)
            assert r.status_code == 200, r.text
            body = r.json()
            assert body["ok"] is False
            assert body["error_class"] == "connection_failed"
            assert body["error"]
        finally:
            _db_exec("DELETE FROM ai.mcp_connections WHERE id = %(c)s",
                     {"c": conn_id})


# ═══════════════════════════════════════════════════
# Batch 2 收尾：多工具真实路径（销售 → 库存 → 补货，计划验收场景 E08）
# ═══════════════════════════════════════════════════

class TestMultiToolReplenishmentPath:
    """查询类多工具任务——授权的 HTTP API 组合在一次任务中传递结构化
    数据引用。

    路径：销售查询（GET）→ 库存查询（GET）→ 补货建议写入（PUT，
    写操作带强一致复核）→ 读回验证数据真实落上游。
    全部工具经能力包授权给 agent 产品。
    """

    def test_sales_to_inventory_to_replenishment(self, mock_ports,
                                                 monkeypatch):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from backend.core.request_context import (
            set_product_context,
            set_tool_idempotency_key,
            set_tool_tenant_id,
            set_tool_user_id,
        )
        from backend.infra.mcp_registry import store as mcp_store
        from backend.skills.mcp_dynamic.skill import _McpDynamicToolAdapter

        # 幂等旁路 patch 必须包住整个请求执行期（含 client.post），
        # 否则恢复真实幂等链路（Redis lease 在测试环境不可用 →
        # complete/fail 回写 ValueError → 500）。monkeypatch 作用域 =
        # 整个测试方法，天然满足。
        monkeypatch.setattr(
            admin_mcp, "run_governance_mutation",
            lambda req, op, oper, payload, cb: cb())
        monkeypatch.setattr(
            admin_bundles, "run_governance_mutation",
            lambda req, op, oper, payload, cb: cb())

        app = FastAPI()
        app.include_router(admin_mcp.router)
        app.include_router(admin_bundles.router)
        client = TestClient(app, raise_server_exceptions=False)

        base = f"http://127.0.0.1:{mock_ports['rest']}"
        # 治理门禁：写操作（连接/登记/审核/grant）全部要求幂等键，
        # 且相同键不同内容会被 IDEMPOTENCY_CONFLICT 拦截 → 按序号生成
        seq = [0]
        idem_prefix = f"path-e2e-{uuid.uuid4().hex[:8]}"

        def write_headers():
            seq[0] += 1
            return {**ADMIN_HEADERS,
                    "Idempotency-Key": f"{idem_prefix}-{seq[0]}"}

        # ── 1. http_api 连接 + 三个工具登记（读/读/写）──
        r = client.post("/admin/mcp/connections", headers=write_headers(), json={
            "name": "path-rest", "base_url": base,
            "transport": "http_api", "network_scope": "private"})
        assert r.status_code == 200, r.text
        conn_id = r.json()["id"]

        def _register(tool_name, method, path, props, required, body_from=None):
            invocation = {"method": method, "path": path}
            if body_from:
                invocation["body_from"] = body_from
            r = client.post(
                f"/admin/mcp/connections/{conn_id}/tools/manual",
                headers=write_headers(),
                json={"tool_name": tool_name, "description": tool_name,
                      "invocation": invocation,
                      "input_schema": {"type": "object",
                                       "properties": props,
                                       "required": required}})
            assert r.status_code == 200, r.text
            return r.json()["tool_id"]

        sales_id = _register("get_sales", "GET", "/sales/{sku}",
                             {"sku": {"type": "string"}}, ["sku"])
        stock_id = _register("get_inventory", "GET", "/inventory/{sku}",
                             {"sku": {"type": "string"}}, ["sku"])
        replenish_id = _register(
            "put_replenishment", "PUT", "/replenishment/{sku}",
            {"sku": {"type": "string"},
             "quantity": {"type": "integer"},
             "based_on_sold": {"type": "integer"}},
            ["sku", "quantity"], body_from="quantity")

        # ── 2. 审核（销售/库存 R1 读；补货 R2 写 → 强制用户确认）──
        def _approve(tool_id, operation="read", risk="R1"):
            gov = {"operation": operation, "risk_level": risk,
                   "confirmation_policy":
                       "user_confirmation" if risk in ("R2", "R3") else "none",
                   "planner_example": {"sku": "SKU-1"}}
            r = client.post(f"/admin/mcp/tools/{tool_id}/review",
                            headers=write_headers(),
                            json={"action": "approve", "governance": gov,
                                  "examples": ["查销售", "查库存数据"],
                                  "notes": "path-e2e"})
            assert r.status_code == 200, r.text

        _approve(sales_id)
        _approve(stock_id)
        _approve(replenish_id, "update", "R2")

        # ── 3. 授权给 agent 产品（写工具 → grants 表 = 强一致复核事实源）──
        for tid in (sales_id, stock_id, replenish_id):
            r = client.post(f"/admin/mcp/tools/{tid}/grants",
                            headers=write_headers(),
                            json={"product_key": "agent"})
            assert r.status_code == 200, r.text

        # ── 4. 能力包聚合三工具并授权（bundle 白名单链路）──
        r = client.post("/admin/capability-bundles", headers=write_headers(),
                        json={
                            "name": "补货分析包",
                            "description": "销售→库存→补货",
                            "domain": "mcp",
                            "capabilities": [
                                "mcp.path_rest__get_sales",
                                "mcp.path_rest__get_inventory",
                                "mcp.path_rest__put_replenishment"],
                        })
        assert r.status_code == 200, r.text
        bundle_id = r.json()["id"]
        r = client.post(f"/admin/capability-bundles/{bundle_id}/grants",
                        headers=write_headers(),
                        json={"product_key": "agent"})
        assert r.status_code == 200, r.text

        try:
            # ── 5. 快照刷新 + 产品上下文 = agent（走强一致复核的产品身份）──
            # 租户必须与 ADMIN_HEADERS 一致：工具/grants 行的 tenant_id 来自
            # 请求头；写操作的 DB 强一致复核按 (slug, tenant, product) 精确
            # 匹配——租户不一致会被拒绝（这正是租户隔离语义）。
            import asyncio
            assert asyncio.run(mcp_store.refresh())
            set_product_context("agent", "e2e-path")
            set_tool_tenant_id(ADMIN_HEADERS["X-Tenant-Id"])
            set_tool_user_id("u-path-e2e")
            set_tool_idempotency_key(f"{idem_prefix}-replenishment")

            # ── 6. 步骤一：销售查询（读）──
            sales = _McpDynamicToolAdapter("mcp.path_rest__get_sales").invoke(
                {"sku": "SKU-1"})
            assert sales["sold"] == 42

            # ── 7. 步骤二：库存查询（读），结果决定补货量 ──
            stock = _McpDynamicToolAdapter(
                "mcp.path_rest__get_inventory").invoke({"sku": "SKU-1"})
            assert stock["stock"] == 3
            quantity = max(sales["sold"] - stock["stock"], 0)

            # ── 8. 步骤三：补货写入（写操作 → 强一致复核放行）──
            result = _McpDynamicToolAdapter(
                "mcp.path_rest__put_replenishment").invoke(
                {"sku": "SKU-1", "quantity": quantity,
                 "based_on_sold": sales["sold"]})
            assert result["planned"] is True

            # ── 9. 读回验证数据真实落上游（非伪造成功）。
            # based_on_sold 不在 invocation 模板/body_from 中引用 → 不出网
            # （参数走私防护）；body 只含 body_from 所引的 quantity。
            # 读回直连 mock REST（绕平台工具链，独立确认上游状态）。
            import httpx

            r = httpx.get(f"{base}/replenishment/SKU-1", trust_env=False)
            assert r.status_code == 200, r.text
            plan = r.json()
            assert plan["quantity"] == quantity

            # ── 10. 撤销补货工具授权 → 写调用立即被强一致复核拦截 ──
            r = client.post(f"/admin/mcp/tools/{replenish_id}/grants",
                            headers=write_headers(),
                            json={"product_key": "agent", "revoke": True})
            assert r.status_code == 200, r.text
            from backend.infra.mcp_client import McpClientError

            with pytest.raises(McpClientError, match="写操作被拒绝"):
                _McpDynamicToolAdapter(
                    "mcp.path_rest__put_replenishment").invoke(
                    {"sku": "SKU-1", "quantity": 1, "based_on_sold": 1})
        finally:
            set_product_context("internal", "internal_call")
            set_tool_idempotency_key("")
            set_tool_tenant_id("")
            set_tool_user_id("")
            # 清理顺序与表名（116 迁移）：先 product_bundle_grants 再
            # bundles——bundle 被 grants 引用时（非 CASCADE 假设失效场景）
            # DELETE 异常会中断后续 connection 清理，留下悬空组合毒掉并行
            # suite 的 consistency 对账（v25/v26 run 实证）。表名以 116
            # 迁移为准：ai.product_bundle_grants（曾误写 capability_ 前缀
            # 直接 UndefinedTable 中断整个 finally）。
            _db_exec("DELETE FROM ai.product_bundle_grants WHERE bundle_id = %(b)s",
                     {"b": bundle_id})
            _db_exec("DELETE FROM ai.capability_bundles WHERE id = %(b)s",
                     {"b": bundle_id})
            _db_exec("DELETE FROM ai.mcp_connections WHERE id = %(c)s",
                     {"c": conn_id})
            mcp_store.reset_for_tests()
            client.close()


class TestConfigurationExport:
    def test_export_excludes_credentials_and_state(self, client, mock_ports):
        """配置导出：凭据/fingerprint/last4/审核状态绝不导出（Batch 4）。"""
        r = client.post("/admin/mcp/connections", headers=ADMIN_HEADERS, json={
            "name": "export-rest",
            "base_url": f"http://127.0.0.1:{mock_ports['rest']}",
            "transport": "http_api", "auth_type": "static_bearer",
            "secret": f"sk-export-{uuid.uuid4().hex}",
            "network_scope": "private"})
        assert r.status_code == 200, r.text
        conn_id = r.json()["id"]
        try:
            r = client.get("/admin/mcp/export", headers=ADMIN_HEADERS)
            assert r.status_code == 200, r.text
            data = r.json()
            assert data["version"] == 1
            conns = [c for c in data["connections"]
                     if c["name"] == "export-rest"]
            assert conns, "导出应包含连接声明"
            c = conns[0]
            # 声明字段导出
            assert c["base_url"].startswith("http://127.0.0.1:")
            assert c["transport"] == "http_api"
            assert c["auth_type"] == "static_bearer"
            # 凭据红线：全文不含密钥/指纹/last4
            raw = str(data)
            assert "sk-export-" not in raw
            assert "secret_cipher" not in raw
            assert "fingerprint" not in raw
            assert "last4" not in raw
            # 运行时状态不导出
            assert "enabled" not in c and "status" not in c
        finally:
            _db_exec("DELETE FROM ai.mcp_connections WHERE id = %(c)s",
                     {"c": conn_id})

    def test_create_and_update_reject_url_embedded_credentials(
            self, client, mock_ports):
        """连接创建/更新入口拒绝内嵌凭据（userinfo / 凭据型 query /
        fragment）——凭据必须走凭据中心（PR #115 Codex P1）。"""
        base = f"http://127.0.0.1:{mock_ports['rest']}/mcp"
        for bad_url in (
            f"http://user:pass@127.0.0.1:{mock_ports['rest']}/mcp",
            f"{base}?api_key=sk-embedded",
            f"{base}?token=abc&region=cn",
            f"{base}#frag",
        ):
            r = client.post("/admin/mcp/connections", headers=ADMIN_HEADERS,
                            json={
                                "name": f"cred-{uuid.uuid4().hex[:6]}",
                                "base_url": bad_url,
                                "transport": "http_api",
                                "auth_type": "none",
                                "network_scope": "private"})
            assert r.status_code == 400, (bad_url, r.text)

        # 合法 URL（非敏感 query）可创建；更新为内嵌凭据被拒
        r = client.post("/admin/mcp/connections", headers=ADMIN_HEADERS, json={
            "name": "cred-guard-clean",
            "base_url": f"{base}?region=cn",
            "transport": "http_api", "auth_type": "none",
            "network_scope": "private"})
        assert r.status_code == 200, r.text
        conn_id = r.json()["id"]
        try:
            r = client.put(f"/admin/mcp/connections/{conn_id}",
                           headers=ADMIN_HEADERS,
                           json={"base_url": f"{base}?api_key=sk-x"})
            assert r.status_code == 400, r.text
            # 不改 URL 的其他更新不受影响
            r = client.put(f"/admin/mcp/connections/{conn_id}",
                           headers=ADMIN_HEADERS, json={"enabled": False})
            assert r.status_code == 200, r.text
        finally:
            _db_exec("DELETE FROM ai.mcp_connections WHERE id = %(c)s",
                     {"c": conn_id})

    def test_export_sanitizes_legacy_url_credentials(self, client, mock_ports):
        """历史行（绕过入口直接落库）导出前净化：剔除 userinfo/凭据 query/
        fragment，保留 host 与非敏感参数；无法净化的连接拒绝导出
        （PR #115 Codex P1）。"""
        rest_port = mock_ports["rest"]
        legacy_id = f"mcp_conn_{uuid.uuid4().hex[:12]}"
        _db_exec(
            """
            INSERT INTO ai.mcp_connections
                (id, name, base_url, transport, auth_type, network_scope,
                 enabled, status, tenant_id, created_by, updated_by)
            VALUES (%(id)s, 'legacy-cred-conn', %(url)s, 'http_api', 'none',
                    'private', false, 'never_connected', %(tenant)s,
                    'legacy', 'legacy')
            """,
            {"id": legacy_id,
             "url": (f"http://legacy:p%40ss@127.0.0.1:{rest_port}"
                     "/mcp?api_key=sk-legacy-xyz&region=cn#frag"),
             "tenant": TENANT})
        broken_id = f"mcp_conn_{uuid.uuid4().hex[:12]}"
        _db_exec(
            """
            INSERT INTO ai.mcp_connections
                (id, name, base_url, transport, auth_type, network_scope,
                 enabled, status, tenant_id, created_by, updated_by)
            VALUES (%(id)s, 'legacy-broken-conn', 'http://', 'http_api',
                    'none', 'private', false, 'never_connected',
                    %(tenant)s, 'legacy', 'legacy')
            """,
            {"id": broken_id, "tenant": TENANT})
        try:
            r = client.get("/admin/mcp/export", headers=ADMIN_HEADERS)
            assert r.status_code == 200, r.text
            data = r.json()

            conns = {c["name"]: c for c in data["connections"]}
            assert "legacy-cred-conn" in conns
            cleaned = conns["legacy-cred-conn"]["base_url"]
            assert cleaned == (f"http://127.0.0.1:{rest_port}"
                               "/mcp?region=cn")
            raw = str(data)
            # 密钥与 userinfo 任何形态都不得出现在导出物中
            assert "sk-legacy-xyz" not in raw
            assert "legacy:p%40ss" not in raw
            assert "p%40ss@" not in raw
            assert "api_key=" not in raw
            # 剔除行为透明可审计
            redacted = {item["name"]: item["removed"]
                        for item in data["redacted_connections"]}
            assert redacted.get("legacy-cred-conn") == [
                "userinfo", "query:api_key"]

            # 无法净化的连接拒绝导出，不携带 URL
            assert "legacy-broken-conn" not in conns
            rejected = {item["name"]: item["reason"]
                        for item in data["rejected_connections"]}
            assert "legacy-broken-conn" in rejected
        finally:
            _db_exec(
                "DELETE FROM ai.mcp_connections WHERE id = ANY(%(ids)s)",
                {"ids": [legacy_id, broken_id]})


class TestToolDomainGrantBoundary:
    """决策 #15 硬隔离补全（Batch 5）：审核登记 governance.domain 后，
    跨域专属动态工具的产品授权被服务端拒绝。"""

    def test_domain_tagged_tool_grant_boundary(self, client, mock_ports):
        from backend.infra.mcp_registry import store as mcp_store

        conn_id = _create_connection(client, mock_ports, name="domain-srv")
        try:
            _discover(client, conn_id)
            echo_id = _tools_of(client, conn_id)["echo"]["id"]

            # travel 域工具：agent / customer_service 授权均被拒
            _approve(client, echo_id, domain="travel")
            for product in ("agent", "customer_service"):
                r = client.post(f"/admin/mcp/tools/{echo_id}/grants",
                                headers=ADMIN_HEADERS,
                                json={"product_key": product})
                assert r.status_code == 400, (product, r.text)
                assert "业务域硬隔离" in r.json()["message"]

            # general 域工具：正常授权
            _approve(client, echo_id, domain="general")
            r = client.post(f"/admin/mcp/tools/{echo_id}/grants",
                            headers=ADMIN_HEADERS,
                            json={"product_key": "agent"})
            assert r.status_code == 200, r.text

            # cs 域工具：customer_service 可授权，agent 被拒
            _approve(client, echo_id, domain="cs")
            r = client.post(f"/admin/mcp/tools/{echo_id}/grants",
                            headers=ADMIN_HEADERS,
                            json={"product_key": "customer_service"})
            assert r.status_code == 200, r.text
            r = client.post(f"/admin/mcp/tools/{echo_id}/grants",
                            headers=ADMIN_HEADERS,
                            json={"product_key": "agent"})
            assert r.status_code == 400, r.text
        finally:
            _db_exec("DELETE FROM ai.mcp_connections WHERE id = %(c)s",
                     {"c": conn_id})
            mcp_store.reset_for_tests()

    def test_invalid_domain_label_rejected_at_review(self, client, mock_ports):
        conn_id = _create_connection(client, mock_ports, name="domain-bad")
        try:
            _discover(client, conn_id)
            echo_id = _tools_of(client, conn_id)["echo"]["id"]
            r = client.post(f"/admin/mcp/tools/{echo_id}/review",
                            headers=ADMIN_HEADERS,
                            json={"action": "approve",
                                  "governance": {
                                      "operation": "read",
                                      "risk_level": "R1",
                                      "confirmation_policy": "none",
                                      "domain": "not-a-domain"},
                                  "examples": ["示例一", "示例二"],
                                  "notes": ""})
            assert r.status_code == 400, r.text
            assert "domain 非法" in r.json()["message"]
        finally:
            _db_exec("DELETE FROM ai.mcp_connections WHERE id = %(c)s",
                     {"c": conn_id})
