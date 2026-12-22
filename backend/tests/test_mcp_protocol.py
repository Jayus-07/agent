"""标准 MCP 协议端点单测（mcp_servers/protocol_app.py）

覆盖:
  1. 协议握手：initialize / notifications/initialized（stateless + JSON 响应）
  2. tools/list：工具清单与 manager 注册一致，inputSchema 参数展开正确
  3. tools/call：参数透传到 MCPServer.call_tool，返回内容可解析
  4. 鉴权：fail-closed 语义（无 key 503 / 错 key 401 / 对 key 200）
  5. 工具名冲突检测
"""
import json
import time

import pytest
from fastapi.testclient import TestClient

from mcp_servers.manager import MCPManager, MCPServer
from mcp_servers.oauth import MCPUserIdentity
from mcp_servers.protocol_app import (
    _emit_tool_audit,
    _make_tool_fn,
    _transport_security,
    build_protocol_app,
)

_JSON_HEADERS = {"Accept": "application/json, text/event-stream"}


@pytest.fixture(autouse=True)
def _transport_allowlist(monkeypatch):
    """协议测试使用专属 Host/Origin，不关闭 SDK 安全中间件。"""
    monkeypatch.setattr("backend.config.ENVIRONMENT", "testing")
    monkeypatch.setenv("MCP_ALLOWED_HOSTS", "testserver")
    monkeypatch.setenv("MCP_ALLOWED_ORIGINS", "http://testserver")


# ==================== 测试用假 MCPServer ====================

class FakeRAGServer(MCPServer):
    name = "rag"
    description = "假 RAG server"

    def list_tools(self) -> list:
        return [
            {
                "name": "search_knowledge",
                "description": "知识库检索",
                "parameters": {
                    "question": {"type": "string", "required": True, "description": "问题"},
                    "kb_id": {
                        "type": "string", "required": False,
                        "default": "default", "enum": ["default", "cs_faq"],
                    },
                    "limit": {
                        "type": "integer", "required": False, "default": 10,
                        "minimum": 1, "maximum": 20,
                    },
                },
            },
        ]

    def call_tool(self, tool_name: str, params: dict):
        assert tool_name == "search_knowledge"
        return {"answer": f"mock:{params['question']}", "kb_id": params.get("kb_id")}


@pytest.fixture()
def client(monkeypatch):
    """构建注入 FakeRAGServer 的协议应用（鉴权豁免，专注协议行为）。"""
    monkeypatch.setattr("backend.config.API_KEY", "")
    monkeypatch.setattr("backend.config.ALLOW_UNAUTHENTICATED", True)
    mgr = MCPManager()
    mgr.register(FakeRAGServer())
    app = build_protocol_app(mgr)
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def captured_protocol_traces(monkeypatch):
    """截获现有 TraceWriter 入队边界，不创建存储或连接数据库。"""
    from backend.observability.tracer import trace_collector

    queued = []

    class CapturingQueue:
        def enqueue(self, record):
            queued.append(record)

    trace_collector.clear_for_test()
    monkeypatch.setattr(
        trace_collector,
        "_backfill_usage_from_store",
        lambda _record: None,
    )
    monkeypatch.setattr(
        trace_collector,
        "_record_prometheus",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        "backend.observability.trace_writer.get_trace_write_queue",
        lambda: CapturingQueue(),
    )
    yield queued
    trace_collector.clear_for_test()


def _rpc(method: str, params: dict | None = None, rpc_id: int | None = 1) -> dict:
    body = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        body["params"] = params
    if rpc_id is not None:
        body["id"] = rpc_id
    return body


def test_mcp_tool_audit_is_structured_and_omits_payload(monkeypatch):
    entries = []

    class AuditLogger:
        def info(self, message):
            entries.append(message)

    monkeypatch.setattr(
        "mcp_servers.protocol_app.logger",
        AuditLogger(),
    )
    _emit_tool_audit(
        tool_name="sql_query",
        schema_fingerprint="schema123",
        audit_metadata={"operation": "read", "risk": "R1", "approval": "none"},
        status="succeeded",
        error_code="",
        output={"rows": [{"private": "must-not-log"}], "total": 1},
        started=time.perf_counter() - 0.01,
        identity=MCPUserIdentity(
            user_id="user-7",
            tenant_id="tenant-z",
            client_id="desktop-client",
        ),
    )

    record = json.loads(entries[0].split("[MCP-Audit-Tool] ", 1)[1])
    assert record["actor_id"] == "user-7"
    assert record["tenant_id"] == "tenant-z"
    assert record["client_id"] == "desktop-client"
    assert record["tool"] == "sql_query"
    assert record["schema_fingerprint"] == "schema123"
    assert record["risk"] == "R1"
    assert record["output_items"] == 1
    assert record["call_depth"] == 1
    assert "must-not-log" not in entries[0]


# ==================== 1-3. 协议行为 ====================

class TestProtocol:
    def test_initialize_handshake(self, client):
        resp = client.post(
            "/mcp", json=_rpc(
                "initialize",
                {"protocolVersion": "2025-06-18", "capabilities": {},
                 "clientInfo": {"name": "test", "version": "0"}},
            ), headers=_JSON_HEADERS,
        )
        assert resp.status_code == 200
        result = resp.json()["result"]
        assert result["serverInfo"]["name"] == "agent-platform"

    def test_tools_list_parity_and_schema(self, client):
        client.post("/mcp", json=_rpc("initialize", {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "t", "version": "0"},
        }), headers=_JSON_HEADERS)
        resp = client.post("/mcp", json=_rpc("tools/list"), headers=_JSON_HEADERS)
        assert resp.status_code == 200
        tools = resp.json()["result"]["tools"]
        assert [t["name"] for t in tools] == ["search_knowledge"]

        schema = tools[0]["inputSchema"]["properties"]
        assert "question" in schema and "kb_id" in schema
        assert tools[0]["inputSchema"]["required"] == ["question"]
        assert schema["kb_id"]["enum"] == ["default", "cs_faq"]
        assert schema["limit"]["minimum"] == 1
        assert schema["limit"]["maximum"] == 20

    def test_tools_call_executes_server(self, client):
        resp = client.post("/mcp", json=_rpc("tools/call", {
            "name": "search_knowledge",
            "arguments": {"question": "退货流程", "kb_id": "cs_faq"},
        }), headers=_JSON_HEADERS)
        assert resp.status_code == 200
        payload = resp.json()["result"]
        assert payload.get("isError") in (False, None)
        text = payload["content"][0]["text"]
        data = json.loads(text)
        assert data["answer"] == "mock:退货流程"
        assert data["kb_id"] == "cs_faq"

    def test_tools_call_persists_redacted_trace_with_response_id(
        self, client, captured_protocol_traces,
    ):
        marker = "MCP_PRIVATE_ARGUMENT_SHOULD_NOT_TRACE"
        response = client.post(
            "/mcp",
            json=_rpc("tools/call", {
                "name": "search_knowledge",
                "arguments": {"question": marker},
            }),
            headers=_JSON_HEADERS,
        )

        assert response.status_code == 200
        assert marker in response.text
        assert len(captured_protocol_traces) == 1
        record = captured_protocol_traces[0]
        assert record.id == response.headers["X-Trace-ID"]
        assert len(record.id) == 12
        assert record.workflow_name == "mcp_protocol"
        assert record.question == "MCP tools/call"
        assert record.status == "success"
        assert len(record.spans) == 1
        span = record.spans[0]
        assert span.input == {"tool_name": "search_knowledge"}
        assert span.output == {"status": "succeeded"}
        assert marker not in str({
            "question": record.question,
            "answer": record.answer_preview,
            "error": record.error,
            "metadata": record.metadata,
            "tags": record.tags,
            "span_input": span.input,
            "span_output": span.output,
        })

    def test_tools_call_persists_safe_failure_trace(self, monkeypatch,
                                                    captured_protocol_traces):
        monkeypatch.setattr("backend.config.API_KEY", "")
        monkeypatch.setattr("backend.config.ALLOW_UNAUTHENTICATED", True)
        marker = "MCP_PRIVATE_EXCEPTION_SHOULD_NOT_TRACE"

        class BrokenServer(FakeRAGServer):
            def call_tool(self, tool_name: str, params: dict):
                raise RuntimeError(marker)

        manager = MCPManager()
        manager.register(BrokenServer())
        app = build_protocol_app(manager)
        with TestClient(app) as test_client:
            response = test_client.post(
                "/mcp",
                json=_rpc("tools/call", {
                    "name": "search_knowledge",
                    "arguments": {"question": "synthetic failure"},
                }),
                headers=_JSON_HEADERS,
            )

        assert response.status_code == 200
        assert "internal_error" in response.text
        assert marker not in response.text
        assert len(captured_protocol_traces) == 1
        record = captured_protocol_traces[0]
        assert record.id == response.headers["X-Trace-ID"]
        assert record.status == "failed"
        assert record.error == {
            "type": "mcp_tool_error",
            "error_code": "internal_error",
        }
        assert len(record.spans) == 1
        assert record.spans[0].status == "error"
        assert record.spans[0].output == {
            "status": "failed",
            "error_code": "internal_error",
        }
        assert marker not in str({
            "question": record.question,
            "answer": record.answer_preview,
            "error": record.error,
            "metadata": record.metadata,
            "span_input": record.spans[0].input,
            "span_output": record.spans[0].output,
        })

    def test_tools_call_rejects_arguments_outside_schema(self, client):
        response = client.post(
            "/mcp",
            json=_rpc("tools/call", {
                "name": "search_knowledge",
                "arguments": {"question": "退货流程", "limit": 21},
            }),
            headers=_JSON_HEADERS,
        )
        assert response.status_code == 200
        result = response.json()["result"]
        assert result["isError"] is True
        assert "超出定义范围" in result["content"][0]["text"]

    def test_tools_call_rejects_enum_value_with_repair_hint(self, client):
        response = client.post(
            "/mcp",
            json=_rpc("tools/call", {
                "name": "search_knowledge",
                "arguments": {"question": "synthetic", "kb_id": "unknown-kb"},
            }),
            headers=_JSON_HEADERS,
        )
        assert response.status_code == 200
        result = response.json()["result"]
        assert result["isError"] is True
        error_text = result["content"][0]["text"]
        assert "参数类型或允许值不符合定义" in error_text
        assert "kb_id" in error_text
        assert "unknown-kb" not in error_text

    def test_tools_call_missing_required_returns_repairable_error(self, client):
        response = client.post(
            "/mcp",
            json=_rpc("tools/call", {
                "name": "search_knowledge",
                "arguments": {"kb_id": "cs_faq"},
            }),
            headers=_JSON_HEADERS,
        )
        assert response.status_code == 200
        result = response.json()["result"]
        assert result["isError"] is True
        prefix, separator, payload_text = result["content"][0]["text"].partition(": ")
        assert separator and prefix == "Error executing tool search_knowledge"
        payload = json.loads(payload_text)
        assert payload["error_code"] == "invalid_arguments"
        assert "question" in payload["reason"]
        assert "question" in payload["next_step"]
        assert payload["trace_id"]
        assert "Field required" not in payload_text

    def test_tools_call_internal_error_is_stable_and_not_retryable(self, monkeypatch):
        from fastapi.testclient import TestClient

        monkeypatch.setattr("backend.config.API_KEY", "secret-key")
        monkeypatch.setattr("backend.config.ALLOW_UNAUTHENTICATED", False)

        class BrokenServer(FakeRAGServer):
            def call_tool(self, tool_name, params):
                raise RuntimeError("internal detail must stay hidden")

        mgr = MCPManager()
        mgr.register(BrokenServer())
        app = build_protocol_app(mgr)
        with TestClient(app) as client:
            response = client.post(
                "/mcp",
                json=_rpc("tools/call", {
                    "name": "search_knowledge",
                    "arguments": {"question": "库存情况"},
                }),
                headers={
                    **_JSON_HEADERS,
                    "X-API-Key": "secret-key",
                },
            )

        assert response.status_code == 200
        result = response.json()["result"]
        assert result["isError"] is True
        payload_text = result["content"][0]["text"]
        payload = json.loads(payload_text.split(": ", 1)[1])
        assert payload["error_code"] == "internal_error"
        assert payload["retryable"] is False
        assert "不要自动重复执行" in payload["next_step"]
        assert payload["trace_id"]
        assert "RuntimeError" not in payload_text
        assert "internal detail" not in payload_text


# ==================== 4. 鉴权（fail-closed） ====================

class TestAuth:
    def test_no_config_rejected(self, monkeypatch):
        monkeypatch.setattr("backend.config.API_KEY", "")
        monkeypatch.setattr("backend.config.ALLOW_UNAUTHENTICATED", False)
        mgr = MCPManager()
        mgr.register(FakeRAGServer())
        app = build_protocol_app(mgr)
        with TestClient(app) as c:
            resp = c.post("/mcp", json=_rpc("tools/list"), headers=_JSON_HEADERS)
            assert resp.status_code == 503
            assert resp.json()["error"] == "AuthNotConfigured"

    def test_wrong_key_401(self, monkeypatch):
        monkeypatch.setattr("backend.config.API_KEY", "secret-key")
        mgr = MCPManager()
        mgr.register(FakeRAGServer())
        app = build_protocol_app(mgr)
        with TestClient(app) as c:
            resp = c.post("/mcp", json=_rpc("tools/list"),
                          headers={**_JSON_HEADERS, "X-API-Key": "wrong"})
            assert resp.status_code == 401
            resp = c.post("/mcp", json=_rpc("tools/list"),
                          headers={**_JSON_HEADERS, "X-API-Key": "secret-key"})
            assert resp.status_code == 200

    def test_health_skips_auth(self, monkeypatch):
        monkeypatch.setattr("backend.config.API_KEY", "secret-key")
        mgr = MCPManager()
        mgr.register(FakeRAGServer())
        app = build_protocol_app(mgr)
        with TestClient(app) as c:
            assert c.get("/health").status_code == 200


class TestTransportSecurity:
    def test_allowed_host_and_origin_are_explicit(self):
        settings = _transport_security()
        assert settings.enable_dns_rebinding_protection is True
        assert settings.allowed_hosts == ["testserver"]
        assert settings.allowed_origins == ["http://testserver"]

    @pytest.mark.parametrize("environment", ["staging", "production"])
    def test_deployment_without_host_allowlist_fails_closed(
        self, monkeypatch, environment,
    ):
        monkeypatch.setattr("backend.config.ENVIRONMENT", environment)
        monkeypatch.delenv("MCP_ALLOWED_HOSTS", raising=False)
        with pytest.raises(RuntimeError, match="MCP_ALLOWED_HOSTS"):
            _transport_security()

    def test_disallowed_origin_is_rejected_before_rpc(self, client):
        response = client.post(
            "/mcp",
            json=_rpc("tools/list"),
            headers={
                **_JSON_HEADERS,
                "Origin": "https://untrusted.example",
            },
        )
        assert response.status_code == 403


# ==================== 5. 冲突检测 ====================

class TestConflicts:
    def test_duplicate_tool_name_raises(self):
        class AnotherServerWithSameTool(MCPServer):
            """server 名不同（不会被 manager 覆盖）但工具名与 rag 冲突。"""
            name = "other"
            description = "同名工具的另一 server"

            def list_tools(self):
                return [{"name": "search_knowledge", "description": "x", "parameters": {}}]

            def call_tool(self, tool_name, params):
                return {}

        mgr = MCPManager()
        mgr.register(FakeRAGServer())
        mgr.register(AnotherServerWithSameTool())
        with pytest.raises(ValueError, match="工具名冲突"):
            build_protocol_app(mgr)


# ==================== 签名构造 ====================

class TestMakeToolFn:
    def test_signature_from_parameters(self):
        fn = _make_tool_fn(FakeRAGServer(), "search_knowledge", FakeRAGServer.list_tools(self)[0]["parameters"])
        import inspect

        sig = inspect.signature(fn)
        assert list(sig.parameters) == ["question", "kb_id", "limit"]
        # 内部签名容许缺参进入统一 Schema 校验器；tools/list 仍声明为必填。
        assert sig.parameters["question"].default is None
        assert sig.parameters["kb_id"].default == "default"
        assert sig.parameters["limit"].default == 10

    def test_kwargs_forwarded_to_call_tool(self):
        # PR#27 返修：_fn 改 async + to_thread（FastMCP loop 内执行同步
        # call_tool 会撞上治理链的 asyncio.run），契约不变，调用改异步驱动。
        import asyncio

        server = FakeRAGServer()
        fn = _make_tool_fn(server, "search_knowledge", FakeRAGServer.list_tools(server)[0]["parameters"])
        assert asyncio.run(fn(question="hi"))["answer"] == "mock:hi"
