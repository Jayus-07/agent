"""坐席回复断线重试必须复用同一业务消息。"""

from __future__ import annotations

from importlib import import_module
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend.app.api.routes import cs_admin
from backend.app.api.routes.cs_admin_subroutes import handoff as handoff_routes
from backend.observability.tracer import trace_collector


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
        return SimpleNamespace(scalar_one_or_none=lambda: self.handoff_row)

    def add(self, value):
        self.added.append(value)

    async def flush(self):
        return None


@pytest.mark.asyncio
async def test_agent_reply_retry_after_lost_response_writes_one_message(monkeypatch):
    """同键同内容重试复用结果；相同文案的新键仍是另一条回复。"""
    from backend.customer_service.models.message import CSMessage
    from backend.shared.idempotency import (
        IdempotencyExecutor,
        IdempotencyKey,
        IdempotencyUnavailable,
        MemoryIdempotencyStore,
    )

    finished = []
    outbox_events = []
    idempotency_scopes = []
    current_agent = {"id": "agent-synthetic"}
    database = _Database(SimpleNamespace(
        conversation_id="conversation-synthetic",
        user_id="user-synthetic",
        tenant_id="tenant-synthetic",
        handoff_state="human_active",
    ))
    ledger = MemoryIdempotencyStore()

    class _ConversationManager:
        def __init__(self, _db):
            pass

        async def get_or_create(self, *_args, **_kwargs):
            return SimpleNamespace(
                assigned_agent_id=current_agent["id"],
            ), False

    async def _resolve_agent(_request, _body_agent_id):
        return current_agent["id"], "tenant-synthetic"

    identity = SimpleNamespace(
        authenticated=True,
        user_id="user-synthetic",
        tenant_id="tenant-synthetic",
    )

    def _finish_trace(record, *_args, **_kwargs):
        finished.append(record)
        trace_collector.bind(None)

    def _append_event(_db, **kwargs):
        outbox_events.append(kwargs)

    def _run_with_synthetic_ledger(
        operation,
        payload,
        callback,
        *,
        tenant_id,
        actor_id,
        client_key,
    ):
        idempotency_scopes.append((
            operation, tenant_id, actor_id, client_key,
        ))
        key = IdempotencyKey(
            tenant_id=tenant_id,
            actor_id=actor_id,
            operation=operation,
            client_key=client_key,
        )
        return IdempotencyExecutor(ledger).execute(key, payload, callback)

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
    monkeypatch.setattr(
        "backend.app.api.identity.resolve_identity", lambda _request: identity,
    )
    idempotency = import_module("backend.shared.idempotency")
    monkeypatch.setattr(
        idempotency,
        "run_idempotent_operation_for_identity",
        _run_with_synthetic_ledger,
    )
    monkeypatch.setattr(trace_collector, "finish", _finish_trace)
    trace_collector.clear_for_test()

    request = SimpleNamespace(headers={"Idempotency-Key": "reply-op-synthetic"})
    try:
        first = await handoff_routes.post_agent_message(
            "conversation-synthetic",
            handoff_routes.AgentMessageRequest(content="合成的坐席回复"),
            request=request,
        )
        # 模拟服务端已提交、客户端未收到响应，使用原操作标识重试。
        retry = await handoff_routes.post_agent_message(
            "conversation-synthetic",
            handoff_routes.AgentMessageRequest(content="合成的坐席回复"),
            request=request,
        )

        persisted = [row for row in database.added if isinstance(row, CSMessage)]
        assert len(persisted) == 1
        assert first.message_id == retry.message_id == persisted[0].message_id
        assert len(outbox_events) == 1
        assert persisted[0].trace_id == finished[0].id
        assert finished[1].id != finished[0].id
        assert finished[1].tags["idempotency.decision"] == "replayed"
        assert finished[1].spans[-1].output["reused"] is True
        assert idempotency_scopes[0] == idempotency_scopes[1]
        assert idempotency_scopes[0][:3] == (
            "cs_agent_message_send", "tenant-synthetic", "user-synthetic",
        )
        assert "reply-op-synthetic" not in idempotency_scopes[0][3]

        # 同键不同正文是冲突；不得多写消息、事件或覆盖原 Trace。
        with pytest.raises(HTTPException) as conflict:
            await handoff_routes.post_agent_message(
                "conversation-synthetic",
                handoff_routes.AgentMessageRequest(content="不同的合成回复"),
                request=request,
            )
        assert conflict.value.status_code == 409
        persisted = [row for row in database.added if isinstance(row, CSMessage)]
        assert len(persisted) == 1
        assert len(outbox_events) == 1
        assert finished[2].spans[-1].status == "rejected"

        # 新的一次主动发送即使文案相同，也必须使用新键产生新消息。
        new_send = await handoff_routes.post_agent_message(
            "conversation-synthetic",
            handoff_routes.AgentMessageRequest(content="合成的坐席回复"),
            request=SimpleNamespace(headers={
                "Idempotency-Key": "reply-op-synthetic-2",
            }),
        )
        persisted = [row for row in database.added if isinstance(row, CSMessage)]
        assert new_send.message_id != first.message_id
        assert len(persisted) == 2
        assert len(outbox_events) == 2

        def _ledger_unavailable(*_args, **_kwargs):
            raise IdempotencyUnavailable("synthetic ledger unavailable")

        monkeypatch.setattr(
            idempotency,
            "run_idempotent_operation_for_identity",
            _ledger_unavailable,
        )
        with pytest.raises(HTTPException) as unavailable:
            await handoff_routes.post_agent_message(
                "conversation-synthetic",
                handoff_routes.AgentMessageRequest(content="存储失败的合成回复"),
                request=SimpleNamespace(headers={
                    "Idempotency-Key": "reply-op-unavailable",
                }),
            )
        assert unavailable.value.status_code == 503
        persisted = [row for row in database.added if isinstance(row, CSMessage)]
        assert len(persisted) == 2
        assert len(outbox_events) == 2

        # 业务事务已提交、幂等终态存储随后失败时，重试必须停在“不确定”，不能重跑回调。
        class _FailingResultStore:
            def get(self, *_args, **_kwargs):
                return None

            def complete(self, *_args, **_kwargs):
                raise RuntimeError("synthetic result-store failure")

            def fail(self, *_args, **_kwargs):
                return None

        def _run_with_failing_result_store(
            operation,
            payload,
            callback,
            *,
            tenant_id,
            actor_id,
            client_key,
        ):
            key = IdempotencyKey(
                tenant_id=tenant_id,
                actor_id=actor_id,
                operation=operation,
                client_key=client_key,
            )
            return IdempotencyExecutor(
                ledger, result_store=_FailingResultStore(),
            ).execute(key, payload, callback)

        monkeypatch.setattr(
            idempotency,
            "run_idempotent_operation_for_identity",
            _run_with_failing_result_store,
        )
        failed_result_store_request = SimpleNamespace(headers={
            "Idempotency-Key": "reply-op-result-store-failure",
        })
        with pytest.raises(HTTPException) as result_store_failed:
            await handoff_routes.post_agent_message(
                "conversation-synthetic",
                handoff_routes.AgentMessageRequest(content="已提交但回执存储失败"),
                request=failed_result_store_request,
            )
        assert result_store_failed.value.status_code == 503
        persisted_after_uncertain_commit = [
            row for row in database.added if isinstance(row, CSMessage)
        ]
        assert len(persisted_after_uncertain_commit) == 3
        assert len(outbox_events) == 3

        with pytest.raises(HTTPException) as uncertain_retry:
            await handoff_routes.post_agent_message(
                "conversation-synthetic",
                handoff_routes.AgentMessageRequest(content="已提交但回执存储失败"),
                request=failed_result_store_request,
            )
        assert uncertain_retry.value.status_code == 503
        persisted_after_retry = [
            row for row in database.added if isinstance(row, CSMessage)
        ]
        assert len(persisted_after_retry) == 3
        assert len(outbox_events) == 3
    finally:
        trace_collector.clear_for_test()


def test_agent_reply_client_key_scope_is_stable_and_specific():
    """会话与坐席不同，客户端相同键也进入不同隔离空间。"""
    from backend.app.api.routes.cs_admin_subroutes.handoff import (
        _agent_reply_client_key_scope,
    )

    key = _agent_reply_client_key_scope(
        "conversation-synthetic", "agent-synthetic", "reply-op-synthetic",
    )
    assert key == _agent_reply_client_key_scope(
        "conversation-synthetic", "agent-synthetic", "reply-op-synthetic",
    )
    assert key != _agent_reply_client_key_scope(
        "conversation-other", "agent-synthetic", "reply-op-synthetic",
    )
    assert key != _agent_reply_client_key_scope(
        "conversation-synthetic", "agent-other", "reply-op-synthetic",
    )
    assert "reply-op-synthetic" not in key


def test_agent_reply_refresh_status_is_actor_scoped_and_hides_message_result(monkeypatch):
    """刷新恢复只读状态摘要；消息正文与结果载荷仍由会话历史接口提供。"""
    import asyncio

    from backend.app.api.identity import Identity
    from backend.app.api.routes import idempotency

    observed = {}
    status = {
        "client_key": "scoped-key-synthetic",
        "operation": "cs_agent_message_send",
        "status": "succeeded",
        "attempt": 1,
        "error_code": None,
        "has_result": True,
        "created_at": "2026-12-08T00:00:00+00:00",
        "updated_at": "2026-12-08T00:00:01+00:00",
        "expires_at": None,
        "result": {
            "message_id": "message-synthetic",
            "content": "不得从状态接口返回的合成正文",
        },
    }

    class _Store:
        def get_status(self, **kwargs):
            observed.update(kwargs)
            return status

    monkeypatch.setattr(idempotency, "_store", lambda: _Store())
    monkeypatch.setattr(
        idempotency,
        "require_identity",
        lambda _request: Identity(
            user_id="agent-user-synthetic",
            tenant_id="tenant-synthetic",
            auth_type="jwt",
            source="header",
        ),
    )

    result = asyncio.run(
        idempotency.get_operation_status("scoped-key-synthetic", object()),
    )

    assert observed == {
        "tenant_id": "tenant-synthetic",
        "actor_id": "agent-user-synthetic",
        "client_key": "scoped-key-synthetic",
    }
    assert result["operation"] == "cs_agent_message_send"
    assert result["status"] == "succeeded"
    assert result["has_result"] is True
    assert "result" not in result
    assert "message_id" not in result
    assert "不得从状态接口返回的合成正文" not in str(result)


@pytest.mark.parametrize(
    ("stored_status", "error_code", "expected_status", "has_result"),
    [
        ("succeeded", None, "succeeded", True),
        ("failed", "INTERNAL_ERROR", "failed", False),
        ("failed", "IDEMPOTENCY_UNCERTAIN", "uncertain", False),
        ("running", None, "running", False),
    ],
)
def test_agent_reply_status_store_maps_terminal_and_unknown_states_offline(
    stored_status, error_code, expected_status, has_result,
):
    """假连接覆盖状态映射，不调用 PostgreSQL。"""
    from datetime import datetime, timezone

    from backend.shared.idempotency import PostgresIdempotencyResultStore

    now = datetime(2026, 12, 8, tzinfo=timezone.utc)

    class _Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, _query, _params):
            return None

        def fetchone(self):
            result = {"message_id": "message-synthetic"} if has_result else None
            return (
                "cs_agent_message_send",
                stored_status,
                error_code,
                1,
                now,
                now,
                None,
                result,
            )

    class _Connection:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def cursor(self):
            return _Cursor()

    store = PostgresIdempotencyResultStore(connection_factory=_Connection)
    result = store.get_status(
        tenant_id="tenant-synthetic",
        actor_id="agent-user-synthetic",
        client_key="scoped-key-synthetic",
    )

    assert result is not None
    assert result["operation"] == "cs_agent_message_send"
    assert result["status"] == expected_status
    assert result["has_result"] is has_result
    assert "result" not in result
