"""P7 坐席 offer API 错误映射测试（方案 §六 P7 完成标准的 403/409/404）。

不走 TestClient（避免拉起全量 app 依赖），直接调用路由函数：
- 身份闸用 monkeypatch 的 ``resolve_identity`` + repository 反查；
- 服务层异常用 monkeypatch 的 ``offers`` 函数抛出；
- 断言路由把它们映射到正确的 HTTPException 状态码。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend.app.api.routes import cs_agent_offers as routes
from backend.customer_service.dispatch import offers as offers_service
from backend.customer_service.dispatch import repository
from backend.observability.tracer import trace_collector


class _FakeRequest:
    def __init__(self, *, auth_type: str = "", headers: dict | None = None) -> None:
        self.headers = dict(headers or {})
        if auth_type:
            self.headers["X-Auth-Type"] = auth_type


def _identity(roles=("agent",), user_id="user-1", tenant_id="tenant-a"):
    from backend.app.api.identity import Identity

    return Identity(
        user_id=user_id,
        user_name="agent-user",
        auth_type="jwt",
        source="header",
        roles=tuple(roles),
        tenant_id=tenant_id,
    )


@pytest.fixture
def bound_agent(monkeypatch: pytest.MonkeyPatch):
    """当前用户已绑定启用坐席 agent-1（cs_role=agent）。"""

    async def find_agent(*_a, **_k):
        return "agent-1"

    async def find_role(*_a, **_k):
        return "agent"

    monkeypatch.setattr(repository, "find_enabled_agent_id", find_agent)
    monkeypatch.setattr(repository, "find_agent_role", find_role)
    return monkeypatch


def _agent_context() -> routes.AgentContext:
    return routes.AgentContext(
        agent_id="agent-1",
        tenant_id="tenant-a",
        user_id="user-1",
        cs_role="agent",
        platform_roles=("agent",),
    )


class _Txn:
    """P3 事务统一后 route 走 ``async with session.begin():`` 的假事务。"""

    async def __aenter__(self):
        return None

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _Session:
    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    def begin(self) -> _Txn:
        return _Txn()


@pytest.fixture(autouse=True)
def _isolate_action_traces(monkeypatch):
    finished = []
    trace_collector.clear_for_test()

    def _finish(record, *_args, **_kwargs):
        finished.append(record)
        trace_collector.bind(None)

    monkeypatch.setattr(
        trace_collector,
        "finish",
        _finish,
    )
    yield finished
    trace_collector.clear_for_test()


# ── 身份闸 ──────────────────────────────────────────────────


async def test_api_key_channel_is_rejected(bound_agent) -> None:
    request = _FakeRequest(auth_type="api-key")

    with pytest.raises(HTTPException) as exc_info:
        await routes._resolve_agent_id(request, _Session())

    assert exc_info.value.status_code == 403


async def test_unbound_user_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        routes, "resolve_identity", lambda request: _identity()
    )

    async def no_agent(*_a, **_k):
        return None

    monkeypatch.setattr(repository, "find_enabled_agent_id", no_agent)

    with pytest.raises(HTTPException) as exc_info:
        await routes._resolve_agent_id(_FakeRequest(), _Session())

    assert exc_info.value.status_code == 403
    assert "未绑定" in exc_info.value.detail


# ── accept/decline 错误映射 ─────────────────────────────────


async def test_accept_maps_service_errors(bound_agent, monkeypatch) -> None:
    async def conversation_id(*_args, **_kwargs):
        return "conversation-synthetic"

    monkeypatch.setattr(
        repository, "find_handoff_conversation_id", conversation_id,
    )

    async def forbidden(*_a, **_k):
        raise offers_service.OfferForbidden("not yours")

    async def stale(*_a, **_k):
        raise offers_service.OfferStale("stale")

    async def missing(*_a, **_k):
        raise offers_service.OfferNotFound("gone")

    cases = [(forbidden, 403), (stale, 409), (missing, 404)]
    for impl, expected in cases:
        monkeypatch.setattr(offers_service, "accept_offer", impl)
        with pytest.raises(HTTPException) as exc_info:
            await routes.accept_offer(
                "hd-1",
                routes.OfferActionBody(offer_version=1),
                context=_agent_context(),
                session=_Session(),
            )
        assert exc_info.value.status_code == expected


async def test_accept_replay_records_trace_without_duplicate_service_write(
    bound_agent, monkeypatch, _isolate_action_traces,
) -> None:
    """接单成功只写一次；重放得到 409 和独立拒绝 Trace，不重复业务写。"""
    async def conversation_id(*_args, **_kwargs):
        return "conversation-synthetic"

    state = {"accepted": False, "writes": 0}

    async def accept(*_args, **_kwargs):
        if state["accepted"]:
            raise offers_service.OfferStale("工单已由本坐席接单")
        state["accepted"] = True
        state["writes"] += 1
        return SimpleNamespace(
            handoff_id="handoff-synthetic",
            conversation_id="conversation-synthetic",
            handoff_state="human_active",
            assignment_version=4,
            offer_expires_at=None,
            agent_id="agent-1",
        )

    monkeypatch.setattr(
        repository, "find_handoff_conversation_id", conversation_id,
    )
    monkeypatch.setattr(offers_service, "accept_offer", accept)

    accepted = await routes.accept_offer(
        "handoff-synthetic",
        routes.OfferActionBody(offer_version=4),
        context=_agent_context(),
        session=_Session(),
    )
    assert accepted.handoff_state == "human_active"

    with pytest.raises(HTTPException) as replay:
        await routes.accept_offer(
            "handoff-synthetic",
            routes.OfferActionBody(offer_version=4),
            context=_agent_context(),
            session=_Session(),
        )

    assert replay.value.status_code == 409
    assert state["writes"] == 1
    assert len(_isolate_action_traces) == 2
    assert all(
        trace.session_id == "conversation-synthetic"
        for trace in _isolate_action_traces
    )
    statuses = [trace.spans[-1].status for trace in _isolate_action_traces]
    assert statuses == ["success", "rejected"]


async def test_supervisor_reassign_trace_uses_conversation_and_assignment_ids(
    monkeypatch, _isolate_action_traces,
) -> None:
    from backend.customer_service.dispatch import offers as service

    async def enabled_agent(*_args, **_kwargs):
        return "supervisor-1"

    async def supervisor_role(*_args, **_kwargs):
        return "supervisor"

    async def conversation_id(*_args, **_kwargs):
        return "conversation-synthetic"

    result = SimpleNamespace(
        handoff_id="handoff-synthetic",
        conversation_id="conversation-synthetic",
        handoff_state="agent_offered",
        assignment_version=5,
        offer_expires_at=None,
        agent_id="target-agent",
    )

    async def reassign(*_args, **_kwargs):
        return result

    monkeypatch.setattr(routes, "AsyncSessionLocal", _Session)
    monkeypatch.setattr(routes, "resolve_identity", lambda _request: _identity())
    monkeypatch.setattr(repository, "find_enabled_agent_id", enabled_agent)
    monkeypatch.setattr(repository, "find_agent_role", supervisor_role)
    monkeypatch.setattr(repository, "find_handoff_conversation_id", conversation_id)
    monkeypatch.setattr(service, "reassign_handoff", reassign)

    response = await routes.reassign_handoff(
        "handoff-synthetic",
        routes.ReassignBody(target_agent_id="target-agent", reason="合成原因"),
        request=_FakeRequest(),
        session=_Session(),
    )

    assert response.assignment_version == 5
    assert len(_isolate_action_traces) == 1
    trace = _isolate_action_traces[0]
    assert trace.session_id == "conversation-synthetic"
    assert trace.spans[-1].status == "success"
    assert trace.spans[-1].output["handoff_id"] == "handoff-synthetic"
    assert trace.spans[-1].output["assignment_version"] == 5


async def test_supervisor_reassign_database_failure_records_error_trace(
    monkeypatch, _isolate_action_traces,
) -> None:
    async def enabled_agent(*_args, **_kwargs):
        return "supervisor-1"

    async def supervisor_role(*_args, **_kwargs):
        return "supervisor"

    async def conversation_id(*_args, **_kwargs):
        raise routes.MemoryDatabaseUnavailable("synthetic database failure")

    service_calls = []

    async def reassign(*_args, **_kwargs):
        service_calls.append(True)
        raise AssertionError("数据库查询失败后不得调用重派服务")

    monkeypatch.setattr(routes, "AsyncSessionLocal", _Session)
    monkeypatch.setattr(routes, "resolve_identity", lambda _request: _identity())
    monkeypatch.setattr(repository, "find_enabled_agent_id", enabled_agent)
    monkeypatch.setattr(repository, "find_agent_role", supervisor_role)
    monkeypatch.setattr(repository, "find_handoff_conversation_id", conversation_id)
    monkeypatch.setattr(offers_service, "reassign_handoff", reassign)

    with pytest.raises(HTTPException) as failure:
        await routes.reassign_handoff(
            "handoff-synthetic",
            routes.ReassignBody(target_agent_id="target-agent", reason="合成原因"),
            request=_FakeRequest(),
            session=_Session(),
        )

    assert failure.value.status_code == 503
    assert not service_calls
    assert len(_isolate_action_traces) == 1
    trace = _isolate_action_traces[0]
    assert trace.spans[-1].status == "error"
    assert trace.spans[-1].output["error_type"] == "MemoryDatabaseUnavailable"


async def test_agent_transfer_business_rejection_has_trace_and_no_event_write(
    monkeypatch, _isolate_action_traces,
) -> None:
    from importlib import import_module

    class _ActionSession(_Session):
        def __init__(self, rows):
            self.rows = iter(rows)

        async def execute(self, _query):
            row = next(self.rows)
            return SimpleNamespace(scalar_one_or_none=lambda: row)

    target = SimpleNamespace(status="online")
    handoff = SimpleNamespace(
        handoff_id="handoff-synthetic",
        assigned_agent_id="other-agent",
        handoff_state="human_active",
    )
    events = []
    service_calls = []
    outbox = import_module("backend.customer_service.handoff.dispatch.outbox")
    monkeypatch.setattr(outbox, "append_event", lambda *_a, **kw: events.append(kw))

    async def reassign(*_args, **_kwargs):
        service_calls.append(True)
        raise AssertionError("未分配坐席不应进入重派服务")

    monkeypatch.setattr(offers_service, "reassign_handoff", reassign)
    with pytest.raises(HTTPException) as denied:
        await routes.transfer_conversation(
            "conversation-synthetic",
            routes.TransferBody(target_agent_id="target-agent", reason="合成转接"),
            context=_agent_context(),
            session=_ActionSession([target, handoff]),
        )

    assert denied.value.status_code == 403
    assert not service_calls
    assert not events
    assert len(_isolate_action_traces) == 1
    trace = _isolate_action_traces[0]
    assert trace.session_id == "conversation-synthetic"
    assert trace.spans[-1].status == "rejected"


async def test_agent_transfer_success_links_trace_and_transfer_event(
    monkeypatch, _isolate_action_traces,
) -> None:
    from importlib import import_module

    class _ActionSession(_Session):
        def __init__(self, rows):
            self.rows = iter(rows)

        async def execute(self, _query):
            row = next(self.rows)
            return SimpleNamespace(scalar_one_or_none=lambda: row)

    target = SimpleNamespace(status="online")
    handoff = SimpleNamespace(
        handoff_id="handoff-synthetic",
        assigned_agent_id="agent-1",
        handoff_state="human_active",
    )
    result = SimpleNamespace(
        handoff_id="handoff-synthetic",
        conversation_id="conversation-synthetic",
        handoff_state="agent_offered",
        assignment_version=6,
    )
    events = []
    outbox = import_module("backend.customer_service.handoff.dispatch.outbox")
    monkeypatch.setattr(outbox, "append_event", lambda *_a, **kw: events.append(kw))

    async def reassign(*_args, **_kwargs):
        return result

    monkeypatch.setattr(offers_service, "reassign_handoff", reassign)
    response = await routes.transfer_conversation(
        "conversation-synthetic",
        routes.TransferBody(target_agent_id="target-agent", reason="合成转接"),
        context=_agent_context(),
        session=_ActionSession([target, handoff]),
    )

    assert response["handoff_state"] == "agent_offered"
    assert len(events) == 1
    assert events[0]["type"] == "conversation.transfer_requested"
    assert len(_isolate_action_traces) == 1
    trace = _isolate_action_traces[0]
    assert trace.session_id == "conversation-synthetic"
    assert trace.spans[-1].status == "success"
    assert trace.spans[-1].output["handoff_id"] == "handoff-synthetic"
    assert trace.spans[-1].output["assignment_version"] == 6


async def test_decline_maps_service_errors(bound_agent, monkeypatch) -> None:
    async def forbidden(*_a, **_k):
        raise offers_service.OfferForbidden("not yours")

    async def stale(*_a, **_k):
        raise offers_service.OfferStale("stale")

    monkeypatch.setattr(offers_service, "decline_offer", forbidden)
    with pytest.raises(HTTPException) as exc_info:
        await routes.decline_offer(
            "hd-1", routes.OfferActionBody(), context=_agent_context(), session=_Session()
        )
    assert exc_info.value.status_code == 403

    monkeypatch.setattr(offers_service, "decline_offer", stale)
    with pytest.raises(HTTPException) as exc_info:
        await routes.decline_offer(
            "hd-1", routes.OfferActionBody(), context=_agent_context(), session=_Session()
        )
    assert exc_info.value.status_code == 409


# ── 重派权限 ────────────────────────────────────────────────


async def test_reassign_requires_supervisor_role(
    bound_agent, monkeypatch: pytest.MonkeyPatch
) -> None:
    """普通 agent 角色（且非平台 admin）重派 → 403。"""
    monkeypatch.setattr(routes, "AsyncSessionLocal", _Session)
    monkeypatch.setattr(
        routes, "resolve_identity", lambda request: _identity(roles=("agent",))
    )
    request = _FakeRequest()

    with pytest.raises(HTTPException) as exc_info:
        await routes.reassign_handoff(
            "hd-1", routes.ReassignBody(), request=request, session=_Session()
        )

    assert exc_info.value.status_code == 403


async def test_reassign_by_platform_admin_without_agent_profile(
    bound_agent, monkeypatch
) -> None:
    """平台 admin 没有坐席档案也可重派（审计留痕身份）。"""
    from backend.customer_service.dispatch import repository as repo

    async def no_agent(*_a, **_k):
        return None

    async def admin_role(*_a, **_k):
        return None

    monkeypatch.setattr(repo, "find_enabled_agent_id", no_agent)
    monkeypatch.setattr(repo, "find_agent_role", admin_role)
    monkeypatch.setattr(
        routes,
        "resolve_identity",
        lambda request: _identity(roles=("admin",)),
    )

    request = _FakeRequest()

    # 身份能过闸（不 403）；后续服务层行为不在本用例范围。
    agent_id, tenant_id, _user, roles = await routes._resolve_agent_id(
        request, _Session(), allow_unbound_admin=True
    )
    assert roles == ("admin",)
    assert tenant_id == "tenant-a"
