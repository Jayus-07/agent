"""P7 reaper 测试：过期 offer 回收、超预算终态关闭、超总等待期关闭。

reaper 是纯时间驱动的状态机边（方案 §五），与 dispatcher / offers 共用
``conversations → handoffs`` 加锁顺序。测试覆盖：

- 30 秒 offer 超时、attempt 预算未用尽 → 回队列（``released``）
- attempt ≥ 5 或超 600 秒总等待 → 终态关闭 + 会话恢复 AI（``closed``）
- ``waiting_human`` 超总等待期 → 关闭（P6 遗留的 Q5 终态）
- 锁竞争（``SKIP LOCKED``）→ 计入 ``contended``，不改任何行
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from backend.customer_service.dispatch import reaper, repository
from backend.customer_service.models.assignment import CSAssignment
from backend.customer_service.models.conversation import CSConversation
from backend.customer_service.models.event import CSEvent
from backend.customer_service.models.handoff import CSHandoff

NOW = datetime(2026, 9, 20, 12, 0, tzinfo=timezone.utc)
TENANT = "tenant-a"

EXPIRED_AT = NOW - timedelta(seconds=5)


def _handoff(**overrides) -> CSHandoff:
    values = dict(
        handoff_id="hd-1",
        conversation_id="conv-1",
        user_id="user-1",
        tenant_id=TENANT,
        handoff_state="agent_offered",
        trigger_type="explicit_request",
        priority=50,
        assignment_version=2,
        attempt_count=1,
        assigned_agent_id="agent-1",
        offered_at=EXPIRED_AT - timedelta(seconds=30),
        offer_expires_at=EXPIRED_AT,
        created_at=NOW - timedelta(seconds=120),
        updated_at=EXPIRED_AT,
        total_deadline_at=NOW + timedelta(seconds=480),
    )
    values.update(overrides)
    return CSHandoff(**values)


def _conversation(**overrides) -> CSConversation:
    values = dict(
        conversation_id="conv-1",
        user_id="user-1",
        tenant_id=TENANT,
        conversation_status="open",
        handling_mode="waiting_human",
        assigned_agent_id="agent-1",
    )
    values.update(overrides)
    return CSConversation(**values)


def _assignment(**overrides) -> CSAssignment:
    values = dict(
        tenant_id=TENANT,
        handoff_id="hd-1",
        conversation_id="conv-1",
        agent_id="agent-1",
        state="offered",
        attempt_no=1,
        offer_version=2,
        offered_at=EXPIRED_AT - timedelta(seconds=30),
        offer_expires_at=EXPIRED_AT,
        assigned_by="cs_dispatcher",
        assigned_at=EXPIRED_AT - timedelta(seconds=30),
    )
    values.update(overrides)
    return CSAssignment(**values)


class Scenario:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.handoff = _handoff()
        self.conversation = _conversation()
        self.assignments = [_assignment()]
        self.expired_candidates: list[tuple[str, str, str]] = [
            (TENANT, "hd-1", "conv-1")
        ]
        self.overdue_candidates: list[tuple[str, str, str]] = []
        self.session = FakeSession()
        self.calls: list[str] = []
        self._install(monkeypatch)

    def _install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        async def list_expired(*_a, **_k):
            self.calls.append("list_expired")
            return list(self.expired_candidates)

        async def list_overdue(*_a, **_k):
            self.calls.append("list_overdue")
            return list(self.overdue_candidates)

        async def lock_conversation(*_a, **_k):
            self.calls.append("lock_conversation")
            return self.conversation

        async def lock_expired_handoff(*_a, **_k):
            self.calls.append("lock_expired_handoff")
            return self.handoff

        async def lock_overdue_handoff(*_a, **_k):
            self.calls.append("lock_overdue_handoff")
            return self.handoff

        async def lock_assignments(*_a, **_k):
            self.calls.append("lock_assignments")
            return list(self.assignments)

        monkeypatch.setattr(repository, "list_expired_offer_candidates", list_expired)
        monkeypatch.setattr(repository, "list_overdue_waiting_candidates", list_overdue)
        monkeypatch.setattr(repository, "lock_conversation", lock_conversation)
        monkeypatch.setattr(
            repository, "lock_expired_offer_handoff", lock_expired_handoff
        )
        monkeypatch.setattr(
            repository, "lock_overdue_waiting_handoff", lock_overdue_handoff
        )
        monkeypatch.setattr(
            repository, "lock_active_assignments_for_handoff", lock_assignments
        )

    def events(self) -> list[CSEvent]:
        # reaper 不持有 session 引用；事件通过 repository 捕获不方便，
        # 这里改为检查 handoff/conversation/assignment 的状态 + monkeypatch
        # outbox.append_event 的调用记录由用例按需安装。
        return []


@pytest.fixture
def scenario(monkeypatch: pytest.MonkeyPatch) -> Scenario:
    return Scenario(monkeypatch)


class _Txn:
    def __init__(self, session: "FakeSession") -> None:
        self._session = session

    async def __aenter__(self) -> "FakeSession":
        return self._session

    async def __aexit__(self, exc_type, _exc, _tb) -> bool:
        return False


class _EmptyResult:
    """execute() 的空结果：scalars().all()=[]、scalar()=0（B 案消息查询/计数面）。"""

    def scalars(self) -> "_EmptyResult":
        return self

    def all(self) -> list:
        return []

    def first(self):
        return None

    def scalar(self):
        return 0

    def scalar_one_or_none(self):
        return None


class FakeSession:
    """reaper 不开事务（事务边界由 worker 持有），但 outbox 需要 add 面。"""

    def __init__(self) -> None:
        self.added: list[object] = []
        self.info: dict = {}

    def add(self, obj: object) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        return None

    async def execute(self, *_a, **_k) -> _EmptyResult:
        return _EmptyResult()


async def test_expired_offer_is_released_back_to_queue(scenario: Scenario) -> None:
    result = await reaper.reap_expired_offers(scenario.session, now=NOW, limit=50)

    assert result == reaper.ReapResult(scanned=1, released=1)
    assert scenario.handoff.handoff_state == "waiting_human"
    assert scenario.handoff.assigned_agent_id is None
    assert scenario.handoff.offered_at is None
    assert scenario.handoff.offer_expires_at is None
    assert scenario.handoff.updated_at == NOW

    assert scenario.assignments[0].state == "expired"
    assert scenario.assignments[0].unassigned_at == NOW

    assert scenario.conversation.assigned_agent_id is None
    assert scenario.conversation.handling_mode == "waiting_human"
    # 锁序：会话先于工单。
    assert scenario.calls.index("lock_conversation") < scenario.calls.index(
        "lock_expired_handoff"
    )


async def test_expired_offer_with_exhausted_attempts_is_closed(
    scenario: Scenario,
) -> None:
    scenario.handoff.attempt_count = 5

    result = await reaper.reap_expired_offers(scenario.session, now=NOW, limit=50)

    assert result.closed == 1
    assert result.released == 0
    assert scenario.handoff.handoff_state == "closed"
    assert "max_attempts" in (scenario.handoff.closed_reason or "")
    assert scenario.handoff.assigned_agent_id is None
    # 恢复 AI：会话回 AI 处理、坐席归属清空（「通知用户并恢复 AI」）。
    assert scenario.conversation.handling_mode == "ai"
    assert scenario.conversation.assigned_agent_id is None
    assert scenario.assignments[0].state == "expired"


async def test_expired_offer_past_total_deadline_is_closed(
    scenario: Scenario,
) -> None:
    scenario.handoff.attempt_count = 1
    scenario.handoff.total_deadline_at = NOW - timedelta(seconds=1)

    result = await reaper.reap_expired_offers(scenario.session, now=NOW, limit=50)

    assert result.closed == 1
    assert "total_deadline" in (scenario.handoff.closed_reason or "")


async def test_contended_conversation_is_counted_and_untouched(
    scenario: Scenario, monkeypatch
) -> None:
    async def locked(*_a, **_k):
        return None

    monkeypatch.setattr(repository, "lock_conversation", locked)

    result = await reaper.reap_expired_offers(scenario.session, now=NOW, limit=50)

    assert result == reaper.ReapResult(scanned=1, contended=1)
    assert scenario.handoff.handoff_state == "agent_offered"
    assert "lock_expired_handoff" not in scenario.calls


async def test_overdue_waiting_handoff_is_closed(scenario: Scenario) -> None:
    scenario.expired_candidates = []
    scenario.overdue_candidates = [(TENANT, "hd-2", "conv-1")]
    scenario.handoff = _handoff(
        handoff_id="hd-2",
        handoff_state="waiting_human",
        assigned_agent_id=None,
        total_deadline_at=NOW - timedelta(seconds=1),
    )
    scenario.assignments = []

    result = await reaper.reap_overdue_waiting(scenario.session, now=NOW, limit=50)

    assert result.closed == 1
    assert scenario.handoff.handoff_state == "closed"
    assert "total_deadline" in (scenario.handoff.closed_reason or "")
    assert scenario.conversation.handling_mode == "ai"


async def test_reap_once_runs_expired_before_overdue(scenario: Scenario, monkeypatch) -> None:
    scenario.overdue_candidates = [(TENANT, "hd-2", "conv-1")]

    # STOP CS-A P0-5：reap_once 追加了 human_active 自愈阶段（本用例只锁
    # expired→overdue 的顺序语义，recovery 由专测覆盖，此处桩空）
    async def _noop_recovery(session, *, now, limit):
        return reaper.ReapResult()

    monkeypatch.setattr(reaper, "reap_stale_human_active", _noop_recovery)

    result = await reaper.reap_once(scenario.session, now=NOW)

    assert result.scanned == 2
    assert result.released == 1
    assert result.closed == 1
    # 顺序不可颠倒：agent_offered 的超期行必须先被 expired 阶段看到。
    assert scenario.calls.index("list_expired") < scenario.calls.index("list_overdue")


async def test_reaper_close_writes_outbox_event(
    scenario: Scenario, monkeypatch
) -> None:
    """终态关闭必须落 outbox 事件（P8 relay 负责投递给用户/坐席）。"""
    appended: list[dict] = []

    def fake_append(session, **kwargs):
        appended.append(kwargs)
        return None

    monkeypatch.setattr(reaper.outbox, "append_event", fake_append)
    scenario.handoff.attempt_count = 5

    await reaper.reap_expired_offers(scenario.session, now=NOW, limit=50)

    assert len(appended) == 1
    call = appended[0]
    assert call["type"] == "conversation.handoff_closed"
    assert call["payload"]["resume_ai"] is True
    assert call["payload"]["notify_user"] is True
    assert call["payload"]["reason"] == "max_attempts"
    assert call["actor_user_id"] == "cs_reaper"


async def test_reaper_release_writes_expired_event(
    scenario: Scenario, monkeypatch
) -> None:
    appended: list[dict] = []

    def fake_append(session, **kwargs):
        appended.append(kwargs)
        return None

    monkeypatch.setattr(reaper.outbox, "append_event", fake_append)

    await reaper.reap_expired_offers(scenario.session, now=NOW, limit=50)

    assert len(appended) == 1
    call = appended[0]
    assert call["type"] == "conversation.offer_expired"
    assert call["payload"]["previous_agent_id"] == "agent-1"
    assert call["payload"]["attempt_count"] == 1


async def test_release_records_reject_for_auto_busy(
    scenario: Scenario, monkeypatch
) -> None:
    """2026-09-21 审查 #4 回归：offer 超时回收计入自动置忙计数。

    43fe77e 声称「拒单/超时达阈值 → 置忙」，但 record_agent_reject
    只接了主动拒单路径，reaper 超时回收零调用 —— 坐席最常见的不响应
    形态（超时）对 auto-busy 永不生效。
    """
    rejects: list[tuple[str, str]] = []

    async def fake_record(tenant_id: str, agent_id: str) -> bool:
        rejects.append((tenant_id, agent_id))
        return False

    monkeypatch.setattr(reaper.agent_busy, "record_agent_reject", fake_record)

    await reaper.reap_expired_offers(scenario.session, now=NOW, limit=50)

    assert rejects == [(TENANT, "agent-1")]


async def test_release_does_not_record_metric_before_commit(
    scenario: Scenario, monkeypatch
) -> None:
    """2026-09-21 审查 #17 回归：指标统一由 run_tick 在提交后记录。

    reaper 事务内打点会在回滚路径超报（且与 run_tick 的打点双计）。
    """
    recorded: list[str] = []
    monkeypatch.setattr(
        "backend.observability.metrics.record_cs_reaped",
        lambda action: recorded.append(action),
    )

    await reaper.reap_expired_offers(scenario.session, now=NOW, limit=50)

    assert recorded == []


# ── B 案（2026-10-08）：总等待期超时 → 压缩诉求 + 登记留言工单 + 用户通知 ──


def _ticket_of(session) -> object | None:
    from backend.customer_service.models.ticket import CSTicket

    for obj in session.added:
        if isinstance(obj, CSTicket):
            return obj
    return None


def _notice_of(session) -> object | None:
    from backend.customer_service.models.message import CSMessage

    for obj in session.added:
        if isinstance(obj, CSMessage) and obj.sender_type == "system":
            return obj
    return None


async def test_total_deadline_creates_ticket_and_notice(scenario: Scenario) -> None:
    """超时关单登记 GD- 工单 + 用户通知消息 + closed_reason/outbox 带单号。"""
    scenario.overdue_candidates = [(TENANT, "hd-1", "conv-1")]

    result = await reaper.reap_overdue_waiting(scenario.session, now=NOW, limit=50)

    assert result.closed == 1
    ticket = _ticket_of(scenario.session)
    assert ticket is not None, "超时关单必须登记留言工单"
    assert ticket.type == "handoff" and ticket.status == "open"
    assert ticket.ticket_id.startswith("GD-")
    assert ticket.handoff_id == "hd-1" and ticket.user_id == "user-1"

    reason = scenario.handoff.closed_reason or ""
    assert ticket.ticket_id in reason, "closed_reason 必须带工单号"

    notice = _notice_of(scenario.session)
    assert notice is not None, "必须有用户可见的工单通知消息"
    assert ticket.ticket_id in notice.content
    assert (notice.metadata_ or {}).get("kind") == "handoff_timeout_ticket"

    events = [o for o in scenario.session.added if isinstance(o, CSEvent)]
    assert any(
        (e.payload or {}).get("ticket_id") == ticket.ticket_id for e in events
    ), "outbox 事件必须带 ticket_id"


async def test_timeout_uses_handoff_ticket_id_if_mirror_is_not_written(
    scenario: Scenario,
) -> None:
    """回收器抢在首次工单镜像写入前运行时，也沿用 handoff 预留 ID。"""
    scenario.handoff.ticket_id = "HANDOFF-RACE"
    scenario.overdue_candidates = [(TENANT, "hd-1", "conv-1")]

    result = await reaper.reap_overdue_waiting(
        scenario.session, now=NOW, limit=50,
    )

    ticket = _ticket_of(scenario.session)
    assert result.closed == 1
    assert ticket is not None
    assert ticket.ticket_id == "HANDOFF-RACE"
    assert ticket.handoff_id == "hd-1"
    assert ticket.ticket_id in (scenario.handoff.closed_reason or "")


async def test_total_deadline_reuses_initial_handoff_ticket(
    scenario: Scenario,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """已存在的 AI 转人工工单应原位升级，不能再造第二张超时工单。"""
    from backend.customer_service.models.ticket import (
        CSTicket,
        CSTimeoutTicketSummaryJob,
    )

    scenario.handoff.ticket_id = "HANDOFF-EXISTING"
    scenario.handoff.trigger_reason = "用户请求人工服务"
    scenario.overdue_candidates = [(TENANT, "hd-1", "conv-1")]
    initial_ticket = CSTicket(
        ticket_id="HANDOFF-EXISTING",
        tenant_id=TENANT,
        type="handoff",
        status="open",
        source="ai",
        conversation_id="conv-1",
        user_id="user-1",
        handoff_id=None,
        priority="medium",
        title="人工转接：explicit_request",
        description="用户请求人工服务",
    )

    class UserMessages(_EmptyResult):
        def all(self):
            return [SimpleNamespace(id=101, content="订单迟迟没发货")]

    class ExistingTicket(_EmptyResult):
        def scalar_one_or_none(self):
            return initial_ticket

    scenario.session.execute = AsyncMock(
        side_effect=[
            UserMessages(), ExistingTicket(), _EmptyResult(), _EmptyResult(),
        ],
    )
    monkeypatch.setattr(
        reaper,
        "_enrich_timeout_ticket",
        AsyncMock(),
    )

    result = await reaper.reap_overdue_waiting(
        scenario.session, now=NOW, limit=50,
    )

    added_tickets = [
        row for row in scenario.session.added if isinstance(row, CSTicket)
    ]
    jobs = [
        row for row in scenario.session.added
        if isinstance(row, CSTimeoutTicketSummaryJob)
    ]
    assert result.closed == 1
    assert added_tickets == [], "超时处理必须复用首次转人工工单"
    assert initial_ticket.ticket_id == "HANDOFF-EXISTING"
    assert initial_ticket.handoff_id == "hd-1"
    assert initial_ticket.title == "人工超时留言：订单迟迟没发货"
    assert "订单迟迟没发货" in (initial_ticket.description or "")
    assert len(jobs) == 1
    assert jobs[0].ticket_id == initial_ticket.ticket_id
    assert initial_ticket.ticket_id in (scenario.handoff.closed_reason or "")
    assert initial_ticket.ticket_id in _notice_of(scenario.session).content


async def test_total_deadline_reuses_complaint_ticket_without_overwriting(
    scenario: Scenario,
) -> None:
    """投诉升级已有关联工单时复用原号和内容，不插入同号 handoff 行。"""
    from backend.customer_service.models.ticket import CSTicket

    scenario.handoff.ticket_id = "COMPLAINT-EXISTING"
    scenario.overdue_candidates = [(TENANT, "hd-1", "conv-1")]
    complaint_ticket = CSTicket(
        ticket_id="COMPLAINT-EXISTING",
        tenant_id=TENANT,
        type="complaint",
        status="open",
        source="ai",
        conversation_id="conv-1",
        user_id="user-1",
        handoff_id=None,
        priority="high",
        title="投诉工单（high）：商品破损",
        description="用户反馈收到的商品破损。",
        severity="high",
    )

    class ExistingTicket(_EmptyResult):
        def scalar_one_or_none(self):
            return complaint_ticket

    scenario.session.execute = AsyncMock(
        side_effect=[
            _EmptyResult(), ExistingTicket(), _EmptyResult(), _EmptyResult(),
        ],
    )

    result = await reaper.reap_overdue_waiting(
        scenario.session, now=NOW, limit=50,
    )

    added_tickets = [
        row for row in scenario.session.added if isinstance(row, CSTicket)
    ]
    assert result.closed == 1
    assert added_tickets == []
    assert complaint_ticket.type == "complaint"
    assert complaint_ticket.handoff_id == "hd-1"
    assert complaint_ticket.status == "open"
    assert complaint_ticket.priority == "high"
    assert complaint_ticket.title == "投诉工单（high）：商品破损"
    assert complaint_ticket.description == "用户反馈收到的商品破损。"
    assert complaint_ticket.ticket_id in (scenario.handoff.closed_reason or "")
    assert complaint_ticket.ticket_id in _notice_of(scenario.session).content


async def test_timeout_reuse_does_not_overwrite_agent_edited_ticket(
    scenario: Scenario,
) -> None:
    """已被坐席编辑的工单只补关联，不覆盖人工记录或排队摘要覆盖。"""
    from backend.customer_service.models.ticket import (
        CSTicket,
        CSTimeoutTicketSummaryJob,
    )

    scenario.handoff.ticket_id = "HANDOFF-EDITED"
    scenario.overdue_candidates = [(TENANT, "hd-1", "conv-1")]
    edited_ticket = CSTicket(
        ticket_id="HANDOFF-EDITED",
        tenant_id=TENANT,
        type="handoff",
        status="processing",
        source="agent",
        conversation_id="conv-1",
        user_id="user-1",
        handoff_id=None,
        priority="high",
        title="坐席已核实订单信息",
        description="等待用户补充订单号。",
    )

    class ExistingTicket(_EmptyResult):
        def scalar_one_or_none(self):
            return edited_ticket

    scenario.session.execute = AsyncMock(
        side_effect=[
            _EmptyResult(), ExistingTicket(), _EmptyResult(), _EmptyResult(),
        ],
    )

    result = await reaper.reap_overdue_waiting(
        scenario.session, now=NOW, limit=50,
    )

    added_tickets = [
        row for row in scenario.session.added if isinstance(row, CSTicket)
    ]
    jobs = [
        row for row in scenario.session.added
        if isinstance(row, CSTimeoutTicketSummaryJob)
    ]
    assert result.closed == 1
    assert added_tickets == []
    assert edited_ticket.handoff_id == "hd-1"
    assert edited_ticket.status == "processing"
    assert edited_ticket.priority == "high"
    assert edited_ticket.title == "坐席已核实订单信息"
    assert edited_ticket.description == "等待用户补充订单号。"
    assert jobs == []


async def test_repeated_timeout_scan_creates_only_one_ticket(
    scenario: Scenario, monkeypatch,
) -> None:
    from backend.customer_service.models.ticket import CSTicket

    scenario.overdue_candidates = [(TENANT, "hd-1", "conv-1")]
    scenario.handoff = _handoff(
        handoff_state="waiting_human",
        assigned_agent_id=None,
        total_deadline_at=NOW - timedelta(seconds=1),
    )
    scenario.assignments = []

    async def lock_only_waiting(*_args, **_kwargs):
        if scenario.handoff.handoff_state != "waiting_human":
            return None
        return scenario.handoff

    monkeypatch.setattr(
        repository, "lock_overdue_waiting_handoff", lock_only_waiting,
    )

    first = await reaper.reap_overdue_waiting(
        scenario.session, now=NOW, limit=50,
    )
    second = await reaper.reap_overdue_waiting(
        scenario.session, now=NOW, limit=50,
    )

    tickets = [
        row for row in scenario.session.added if isinstance(row, CSTicket)
    ]
    assert first.closed == 1
    assert second.closed == 0
    assert len(tickets) == 1


async def test_ticket_priority_alias_mapping(scenario: Scenario) -> None:
    """handoffs 宽松 priority 域收敛到 tickets 合法枚举。"""
    from backend.customer_service.models.ticket import TICKET_PRIORITIES

    scenario.handoff.priority = "P2"
    scenario.overdue_candidates = [(TENANT, "hd-1", "conv-1")]
    await reaper.reap_overdue_waiting(scenario.session, now=NOW, limit=50)
    ticket = _ticket_of(scenario.session)
    assert ticket is not None and ticket.priority in TICKET_PRIORITIES

    # int/未知值（历史脏数据）一律 medium，不抛错
    scenario.handoff.priority = 50
    scenario.session.added.clear()
    scenario.overdue_candidates = [(TENANT, "hd-1", "conv-1")]
    await reaper.reap_overdue_waiting(scenario.session, now=NOW, limit=50)
    ticket2 = _ticket_of(scenario.session)
    assert ticket2 is not None and ticket2.priority == "medium"


async def test_timeout_ticket_does_not_wait_for_summary(
    scenario: Scenario, monkeypatch,
) -> None:
    from backend.customer_service.models.ticket import CSTimeoutTicketSummaryJob

    class UserMessages(_EmptyResult):
        def all(self):
            return [SimpleNamespace(id=101, content="订单迟迟没发货")]

    scenario.session.execute = AsyncMock(return_value=UserMessages())
    scenario.overdue_candidates = [(TENANT, "hd-1", "conv-1")]
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_summary(_job):
        started.set()
        await release.wait()

    monkeypatch.setattr(reaper, "_enrich_timeout_ticket", slow_summary)
    result = await reaper.reap_overdue_waiting(scenario.session, now=NOW, limit=50)
    assert result.closed == 1
    assert "订单迟迟没发货" in _ticket_of(scenario.session).description
    jobs = [
        row for row in scenario.session.added
        if isinstance(row, CSTimeoutTicketSummaryJob)
    ]
    assert len(jobs) == 1, "摘要任务必须和超时工单在同一事务登记"
    assert jobs[0].ticket_id == _ticket_of(scenario.session).ticket_id
    assert jobs[0].message_ids == [101]
    assert not started.is_set()

    reaper.start_committed_timeout_summaries(scenario.session)
    try:
        await asyncio.wait_for(started.wait(), timeout=1)
        assert scenario.handoff.handoff_state == "closed"
    finally:
        release.set()
        await asyncio.gather(*reaper._summary_tasks)


async def test_ticket_description_reports_actual_deadline(
    scenario: Scenario, monkeypatch,
) -> None:
    """工单文案读 handoff 行实际 deadline（单一事实源），不读本容器 env。

    2026-11-23 定案：total_deadline_at 由 app 写入、reaper 只认 DB 值——
    此前文案读 dispatcher 的 env（120s）而实际 30s，文案与行为矛盾。
    """
    # handoff 行：等了 120s 到期（_handoff 默认 created_at=NOW-120s）
    scenario.handoff.created_at = NOW - timedelta(seconds=120)
    scenario.handoff.total_deadline_at = NOW
    # env 漂移为 600s：文案仍必须报实际 120s
    monkeypatch.setattr(reaper, "CS_HANDOFF_TIMEOUT_SECONDS", 600)
    scenario.overdue_candidates = [(TENANT, "hd-1", "conv-1")]

    await reaper.reap_overdue_waiting(scenario.session, now=NOW, limit=50)

    ticket = _ticket_of(scenario.session)
    assert ticket is not None
    assert "等待人工 120s 无人接入" in (ticket.description or "")
    assert "600" not in (ticket.description or "")
