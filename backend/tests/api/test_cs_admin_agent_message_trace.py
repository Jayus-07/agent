"""坐席人工回复必须落库并关联同次请求的服务端 Trace。"""

from __future__ import annotations

from contextlib import contextmanager
from importlib import import_module
import threading
from types import SimpleNamespace

import pytest

from backend.app.api.routes import cs_admin
from backend.app.api.routes.cs_admin_subroutes import handoff as handoff_routes
from backend.customer_service.trace import trace_customer_service_action
from backend.observability.tracer import trace_collector
from backend.observability.trace_store_pg import PostgresTraceStore


class _Transaction:
    async def __aenter__(self):
        return None

    async def __aexit__(self, *_args):
        return False


class _Database:
    def __init__(self, handoff_row):
        self.handoff_row = handoff_row
        self.added = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    def begin(self):
        return _Transaction()

    async def execute(self, _query):
        return SimpleNamespace(
            scalar_one_or_none=lambda: self.handoff_row,
        )

    def add(self, value):
        self.added.append(value)

    async def flush(self):
        return None


@pytest.mark.asyncio
async def test_agent_reply_message_and_trace_share_same_request(monkeypatch):
    """人工消息的 trace_id 必须等于本次成功请求真实创建并收口的 Trace。"""
    finished_traces = []
    outbox_events = []
    database = _Database(SimpleNamespace(
        handoff_id="handoff-synthetic",
        conversation_id="conversation-synthetic",
        user_id="user-synthetic",
        tenant_id="tenant-synthetic",
        handoff_state="human_active",
    ))
    class _ConversationManager:
        def __init__(self, _db):
            pass

        async def get_or_create(self, *_args, **_kwargs):
            return SimpleNamespace(assigned_agent_id="agent-synthetic"), False

    async def _resolve_agent(_request, _body_agent_id):
        return "agent-synthetic", "tenant-synthetic"

    def _finish_trace(record, *_args, **_kwargs):
        finished_traces.append(record)
        trace_collector.bind(None)

    def _append_event(_db, **kwargs):
        outbox_events.append(kwargs)

    monkeypatch.setattr(
        "backend.memory.database.AsyncSessionLocal", lambda: database,
    )
    monkeypatch.setattr(
        "backend.customer_service.managers.conversation_manager.ConversationManager",
        _ConversationManager,
    )
    outbox = import_module("backend.customer_service.handoff.dispatch.outbox")
    monkeypatch.setattr(outbox, "append_event", _append_event)
    monkeypatch.setattr(
        cs_admin, "_resolve_agent_identity_and_tenant", _resolve_agent,
    )
    monkeypatch.setattr(trace_collector, "finish", _finish_trace)
    trace_collector.clear_for_test()

    try:
        response = await handoff_routes.post_agent_message(
            "conversation-synthetic",
            handoff_routes.AgentMessageRequest(content="合成客服回复"),
            request=SimpleNamespace(),
        )

        assert len(finished_traces) == 1
        trace = finished_traces[0]
        from backend.customer_service.models.message import CSMessage

        persisted = [row for row in database.added if isinstance(row, CSMessage)]
        assert len(persisted) == 1
        assert response.message_id == persisted[0].message_id
        assert persisted[0].trace_id == trace.id
        assert persisted[0].sender_type == "human_agent"
        assert persisted[0].content == "合成客服回复"
        assert trace.session_id == "conversation-synthetic"
        assert any(
            span.status == "success" and span.metrics.get("action") == "agent_reply"
            for span in trace.spans
        )
        assert len(outbox_events) == 1
        assert outbox_events[0]["type"] == "message.created"
    finally:
        trace_collector.clear_for_test()


def test_action_trace_reuses_existing_trace_and_filters_sensitive_fields():
    """已有请求 Trace 只加 Span；业务关联不把回复原文写入 Trace。"""
    trace_collector.clear_for_test()
    parent = trace_collector.start(
        question="",
        session_id="outer-synthetic-session",
        workflow_name="synthetic_parent",
    )

    try:
        with trace_customer_service_action(
            "agent_reply",
            session_id="conversation-synthetic",
            input_fields={
                "message_id": "message-synthetic",
                "content": "不得进入追踪的合成原文",
            },
        ) as action_trace:
            action_trace.set_output(message_id="message-synthetic")

        assert action_trace.trace_id == parent.id
        assert trace_collector.current() is parent
        assert parent.session_id == "outer-synthetic-session"
        assert parent.tags["customer_service_session_ids"] == [
            "conversation-synthetic",
        ]
        assert len(parent.spans) == 1
        assert parent.spans[0].input == {
            "domain": "customer_service",
            "action": "agent_reply",
            "message_id": "message-synthetic",
        }
        assert "不得进入追踪的合成原文" not in str(parent.spans[0].input)
        assert "不得进入追踪的合成原文" not in str(parent.spans[0].output)
    finally:
        trace_collector.clear_for_test()


def test_trace_store_lists_session_ids_without_opening_a_database(monkeypatch):
    """会话 Trace 查找只执行参数化查询，定向测试不初始化数据库。"""
    store = PostgresTraceStore.__new__(PostgresTraceStore)
    store._lock = threading.Lock()
    store._table = "test_trace_store"
    captured = {}

    class _Connection:
        pass

    class _Cursor:
        def fetchall(self):
            return [{"trace_id": "trace-action"}, {"trace_id": "trace-reply"}]

    @contextmanager
    def _connection():
        yield _Connection()

    def _execute(_connection, sql, params):
        captured["sql"] = sql
        captured["params"] = params
        return _Cursor()

    monkeypatch.setattr(store, "_conn", _connection)
    monkeypatch.setattr(store, "_exec", _execute)

    assert store.list_ids_by_session_id("conversation-synthetic") == [
        "trace-action",
        "trace-reply",
    ]
    sql = captured["sql"]
    assert "session_id = %s" in sql
    assert "customer_service_session_ids" in sql
    assert captured["params"][1] == "conversation-synthetic"
    assert captured["params"][2] == '["conversation-synthetic"]'


@pytest.mark.asyncio
async def test_claim_route_records_same_conversation_trace(monkeypatch):
    finished = []

    async def _resolve_identity(_request, _agent_id):
        return "agent-synthetic", "tenant-synthetic"

    async def _claim(conversation_id, agent_id, _tenant_id, _run_sync):
        return {
            "conversation_id": conversation_id,
            "handoff_state": "human_active",
            "agent_id": agent_id,
            "already_claimed": False,
        }

    def _finish(record, *_args, **_kwargs):
        finished.append(record)
        trace_collector.bind(None)

    monkeypatch.setattr(
        cs_admin, "_resolve_agent_identity_and_tenant", _resolve_identity,
    )
    monkeypatch.setattr(cs_admin, "_async_claim", _claim)
    monkeypatch.setattr(trace_collector, "finish", _finish)
    trace_collector.clear_for_test()

    try:
        result = await handoff_routes.claim_conversation(
            "conversation-synthetic",
            handoff_routes.ClaimRequest(agent_id=""),
            request=SimpleNamespace(),
        )

        assert result["handoff_state"] == "human_active"
        assert len(finished) == 1
        assert finished[0].session_id == "conversation-synthetic"
        assert finished[0].spans[-1].metrics["action"] == "agent_claim"
        assert finished[0].spans[-1].status == "success"
    finally:
        trace_collector.clear_for_test()
