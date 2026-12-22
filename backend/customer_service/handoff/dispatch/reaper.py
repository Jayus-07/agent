"""dispatch/reaper.py — 过期 offer 回收与工单终态（P7）。

状态机里由**时间**驱动的两条边（方案 §五）：

    agent_offered ──30 秒超时──▶ waiting_human         （attempt 未用尽）
    agent_offered ──超过 5 次或 600 秒──▶ closed       （通知用户并恢复 AI）
    waiting_human ──超过 600 秒──▶ closed              （P6 刻意跳过的 Q5 归此）

为什么必须每秒跑：方案 §六 P7 完成标准要求「过期后 2 秒内释放并重派」。
worker 的 tick 间隔是 1 秒，reaper 排在同 tick 派单之前，因此
「回收 → 同一 tick 立刻重新派单」在正常情况下是同秒完成。

多副本安全：候选无锁读出，逐行按 ``conversations → handoffs`` 顺序取锁
（与 P4 入池、P6 派单、P7 接单完全同序），锁内复核状态，拿不到锁
（``SKIP LOCKED``）就跳过等下一轮。**不使用任何 Redis 协调**。
"""
from __future__ import annotations

import asyncio
import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.config.cs_dispatch import (
    CS_HUMAN_ACTIVE_OFFLINE_TIMEOUT_SECONDS,
    CS_MAX_DISPATCH_ATTEMPTS,
    CS_REAPER_BATCH_LIMIT,
)
from backend.config.customer_service import CS_HANDOFF_TIMEOUT_SECONDS
from backend.customer_service.handoff.dispatch import (
    agent_busy,
    outbox,
    presence,
    repository,
)
from backend.shared.logger import logger

EVENT_OFFER_EXPIRED = "conversation.offer_expired"
EVENT_HANDOFF_CLOSED = "conversation.handoff_closed"
EVENT_HUMAN_ACTIVE_RECOVERED = "conversation.human_active_recovered"

REASON_OFFER_TIMEOUT = "offer_timeout"
REASON_MAX_ATTEMPTS = "max_attempts"
REASON_TOTAL_DEADLINE = "total_deadline"
REASON_AGENT_OFFLINE = "agent_offline_recovery"


@dataclass(frozen=True)
class ReapResult:
    """一轮 reaper 的结果（worker 观测与测试共用）。"""

    scanned: int = 0
    released: int = 0
    closed: int = 0
    contended: int = 0
    recovered: int = 0  # STOP CS-A P0-5：human_active 离线自愈送回重派数


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ── B 案（2026-10-08 拍板）：总等待期到点不再干等——压缩诉求、登记留言
# 工单（24h 回访承诺）、把工单号作为会话消息告知用户。先保存原文摘要，
# 再由 dispatcher 在事务提交后通过 LLM 代理优化工单摘要。

@dataclass(frozen=True)
class TimeoutSummary:
    ticket_id: str
    tenant_id: str
    user_texts: list[str]
    footer: str
    fallback_hash: str
    attempt_count: int = 0


_SUMMARY_JOBS = "cs_timeout_summary_jobs"
_MAX_SUMMARY_TASKS = 4
_SUMMARY_BATCH_LIMIT = 4
_SUMMARY_LEASE_SECONDS = 300
_SUMMARY_RETRY_BASE_SECONDS = 30
_SUMMARY_RETRY_MAX_SECONDS = 900
_summary_tasks: set[asyncio.Task] = set()
_pending_summary_scan_task: asyncio.Task | None = None


_COMPRESS_PROMPT = (
    "以下是用户在客服会话中的几条消息。请把它们合并压缩成一句不超过60字的"
    "中文诉求陈述（保留订单号/金额等关键事实），只输出压缩结果，不要任何前缀：\n"
)


def _compress_request_sync(user_texts: list[str]) -> str | None:
    """LLM 压缩诉求；线程级限时，任何失败返回 None（调用方降级拼接）。"""
    try:
        from langchain_core.messages import HumanMessage

        from backend.config.customer_service import CS_COMPLAINT_LLM_TIMEOUT_MS
        from backend.infra.async_utils import sync_call_with_timeout
        from backend.infra.llm import llm  # 代理：限流/韧性/llm_usage 记账

        joined = "\n".join(f"- {t[:120]}" for t in user_texts[-8:])
        timeout_s = CS_COMPLAINT_LLM_TIMEOUT_MS / 1000.0
        response = sync_call_with_timeout(
            llm.invoke, timeout_s, [HumanMessage(content=_COMPRESS_PROMPT + joined)],
        )
        text = (response.content or "").strip()
        if text.startswith("```"):
            text = text.strip("`").lstrip("json").strip()
        return text[:200] or None
    except Exception as e:
        logger.warning(f"[Reaper] 诉求压缩失败，降级原文拼接: {e}")
        return None


async def _enrich_timeout_ticket(job: TimeoutSummary) -> None:
    """立即尝试摘要；任务状态先落库，失败后维护扫描器可续跑。"""
    try:
        await process_pending_timeout_ticket_summaries(
            tenant_id=job.tenant_id,
            ticket_ids=[job.ticket_id],
            limit=1,
        )
    except Exception:
        # 认领租约到期后会由维护扫描器重新认领；不回滚已提交工单。
        logger.warning("[Reaper] 工单摘要任务失败，将在租约到期后续跑", exc_info=True)


def _summary_retry_delay(attempt_count: int) -> timedelta:
    """有限退避并封顶，避免模型故障期间高速重试或永久放弃工单。"""
    exponent = max(0, min(int(attempt_count) - 1, 20))
    seconds = min(
        _SUMMARY_RETRY_BASE_SECONDS * (2 ** exponent),
        _SUMMARY_RETRY_MAX_SECONDS,
    )
    return timedelta(seconds=seconds)


async def _claim_timeout_summary_jobs(
    *, tenant_id: str | None, ticket_ids: list[str] | None, limit: int,
) -> list[TimeoutSummary]:
    """用行锁与租约认领到期任务，多扫描器不会同时处理同一工单。"""
    from backend.customer_service.models.message import CSMessage
    from backend.customer_service.models.ticket import CSTimeoutTicketSummaryJob
    from backend.memory.database import AsyncSessionLocal

    now = _now()
    async with AsyncSessionLocal() as session, session.begin():
        statement = (
            select(CSTimeoutTicketSummaryJob)
            .where(
                CSTimeoutTicketSummaryJob.status == "pending",
                CSTimeoutTicketSummaryJob.next_attempt_at <= now,
                or_(
                    CSTimeoutTicketSummaryJob.lease_until.is_(None),
                    CSTimeoutTicketSummaryJob.lease_until <= now,
                ),
            )
            .order_by(
                CSTimeoutTicketSummaryJob.next_attempt_at,
                CSTimeoutTicketSummaryJob.created_at,
            )
            .limit(max(1, min(limit, _SUMMARY_BATCH_LIMIT)))
            .with_for_update(skip_locked=True)
        )
        if tenant_id is not None:
            statement = statement.where(
                CSTimeoutTicketSummaryJob.tenant_id == tenant_id
            )
        if ticket_ids is not None:
            statement = statement.where(
                CSTimeoutTicketSummaryJob.ticket_id.in_(ticket_ids)
            )
        rows = (await session.execute(statement)).scalars().all()
        jobs: list[TimeoutSummary] = []
        for row in rows:
            row.attempt_count = int(row.attempt_count or 0) + 1
            row.lease_until = now + timedelta(seconds=_SUMMARY_LEASE_SECONDS)
            row.updated_at = now
            message_ids = [int(message_id) for message_id in row.message_ids or []]
            message_rows = (
                await session.execute(
                    select(CSMessage.id, CSMessage.content)
                    .where(
                        CSMessage.id.in_(message_ids),
                        CSMessage.conversation_id == row.conversation_id,
                        CSMessage.sender_type == "user",
                        CSMessage.private.is_(False),
                    )
                    .order_by(CSMessage.id.asc())
                )
            ).all() if message_ids else []
            message_texts = {
                int(message_id): content
                for message_id, content in message_rows
                if content
            }
            user_texts = [
                message_texts[message_id]
                for message_id in message_ids
                if message_id in message_texts
            ]
            if not user_texts:
                row.status = "superseded"
                row.message_ids = []
                row.lease_until = None
                row.completed_at = now
                row.updated_at = now
                continue
            jobs.append(TimeoutSummary(
                ticket_id=row.ticket_id,
                tenant_id=row.tenant_id,
                user_texts=user_texts,
                footer=row.footer or "",
                fallback_hash=row.fallback_hash,
                attempt_count=row.attempt_count,
            ))
    return jobs


async def _finish_timeout_summary_job(
    job: TimeoutSummary, summary: str | None,
) -> None:
    """提交摘要或安排重试；用 attempt_count 阻止过期认领者覆盖新结果。"""
    from backend.customer_service.models.ticket import (
        CSTicket,
        CSTimeoutTicketSummaryJob,
    )
    from backend.memory.database import AsyncSessionLocal

    now = _now()
    async with AsyncSessionLocal() as session, session.begin():
        ticket = None
        if summary:
            ticket = (
                await session.execute(
                    select(CSTicket)
                    .where(
                        CSTicket.tenant_id == job.tenant_id,
                        CSTicket.ticket_id == job.ticket_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
        current = (
            await session.execute(
                select(CSTimeoutTicketSummaryJob)
                .where(
                    CSTimeoutTicketSummaryJob.tenant_id == job.tenant_id,
                    CSTimeoutTicketSummaryJob.ticket_id == job.ticket_id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if (
            current is None
            or current.status != "pending"
            or current.attempt_count != job.attempt_count
        ):
            return

        if summary:
            can_update_ticket = bool(
                ticket is not None
                and ticket.status == "open"
                and _timeout_ticket_fallback_hash(
                    ticket.title or "", ticket.description or "",
                ) == job.fallback_hash
            )
            result = None
            if can_update_ticket:
                result = await session.execute(
                    update(CSTicket)
                    .where(
                        CSTicket.tenant_id == job.tenant_id,
                        CSTicket.ticket_id == job.ticket_id,
                        CSTicket.status == "open",
                        CSTicket.title == ticket.title,
                        CSTicket.description == ticket.description,
                    )
                    .values(
                        title=f"人工超时留言：{summary[:60]}",
                        description=f"[超时降级] {summary}\n{job.footer}",
                    )
                )
            current.status = (
                "completed" if result is not None and result.rowcount
                else "superseded"
            )
            current.message_ids = []
            current.footer = None
            current.completed_at = now
            current.last_error_code = None
        else:
            current.next_attempt_at = now + _summary_retry_delay(
                job.attempt_count,
            )
            current.last_error_code = "summary_unavailable"
        current.lease_until = None
        current.updated_at = now


def _timeout_ticket_fallback_hash(title: str, description: str) -> str:
    """用摘要指纹识别人工已改过的工单，队列表不重复存客户原文。"""
    payload = f"{title}\0{description}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


async def _run_claimed_timeout_summary(job: TimeoutSummary) -> None:
    summary = await asyncio.to_thread(_compress_request_sync, job.user_texts)
    await _finish_timeout_summary_job(job, summary)


async def process_pending_timeout_ticket_summaries(
    *,
    tenant_id: str | None = None,
    ticket_ids: list[str] | None = None,
    limit: int = _SUMMARY_BATCH_LIMIT,
) -> int:
    """处理已提交的摘要工作；失败保留在数据库中供后续维护扫描续跑。"""
    jobs = await _claim_timeout_summary_jobs(
        tenant_id=tenant_id, ticket_ids=ticket_ids, limit=limit,
    )
    if not jobs:
        return 0
    await asyncio.gather(*(_run_claimed_timeout_summary(job) for job in jobs))
    return len(jobs)


async def _resume_pending_timeout_ticket_summaries() -> None:
    """在后台续跑持久摘要任务，不阻塞维护扫描和 SLA 告警广播。"""
    try:
        await process_pending_timeout_ticket_summaries()
    except Exception:
        logger.warning(
            "[Reaper] 续跑超时工单摘要失败，将在后续扫描重试",
            exc_info=True,
        )


def start_pending_timeout_ticket_summaries() -> None:
    """非阻塞地启动一次续跑；任务仍处理中时合并重复调度。"""
    global _pending_summary_scan_task

    from backend.config.customer_service import CS_TIMEOUT_TICKET_SUMMARY_ENABLED

    if not CS_TIMEOUT_TICKET_SUMMARY_ENABLED:
        return

    if (
        _pending_summary_scan_task is not None
        and not _pending_summary_scan_task.done()
    ):
        return
    if len(_summary_tasks) >= _MAX_SUMMARY_TASKS:
        logger.info("[Reaper] 摘要并发已满，持久任务留待下轮维护扫描")
        return

    task = asyncio.create_task(_resume_pending_timeout_ticket_summaries())
    _pending_summary_scan_task = task
    _summary_tasks.add(task)
    task.add_done_callback(_summary_tasks.discard)


def start_committed_timeout_summaries(session: AsyncSession) -> None:
    """事务提交后立即尝试；持久任务由维护扫描器负责失败续跑。"""
    from backend.config.customer_service import CS_TIMEOUT_TICKET_SUMMARY_ENABLED

    if not CS_TIMEOUT_TICKET_SUMMARY_ENABLED:
        return

    for job in session.info.pop(_SUMMARY_JOBS, []):
        if len(_summary_tasks) >= _MAX_SUMMARY_TASKS:
            logger.info("[Reaper] 摘要任务达到并发上限，保留工单诉求: %s", job.ticket_id)
            continue
        task = asyncio.create_task(_enrich_timeout_ticket(job))
        _summary_tasks.add(task)
        task.add_done_callback(_summary_tasks.discard)


async def _build_timeout_ticket(
    session: AsyncSession,
    *,
    tenant_id: str,
    handoff,
    now: datetime,
) -> tuple[str, str]:
    """在关单事务中登记工单，数据库写入失败时由调用方回滚并重试。"""
    from backend.customer_service.models.message import CSMessage
    from backend.customer_service.models.ticket import (
        CSTicket,
        CSTimeoutTicketSummaryJob,
    )

    rows = (
        await session.execute(
            select(CSMessage)
            .where(
                CSMessage.conversation_id == handoff.conversation_id,
                CSMessage.sender_type == "user",
                CSMessage.private.is_(False),
            )
            .order_by(CSMessage.created_at.desc())
            .limit(8)
        )
    ).scalars().all()
    user_texts = [row.content for row in reversed(rows) if row.content]
    fallback = "；".join(t[:60] for t in user_texts[-3:]) or "用户请求人工服务（会话原文缺失）"

    # handoffs.priority 是宽松字符串域（"medium"/"P2"/历史 int），收敛到
    # tickets 的合法枚举（TICKET_PRIORITIES），未知值一律 medium。
    raw_priority = str(handoff.priority or "medium")
    ticket_priority = {"P0": "critical", "P1": "high", "P2": "medium", "P3": "low"}.get(
        raw_priority, raw_priority,
    )
    if ticket_priority not in ("low", "medium", "high", "critical"):
        ticket_priority = "medium"

    # 超时配置统一（2026-11-23 定案）：文案读 handoff 行的实际 deadline
    # 差值（单一事实源），不再读本容器 env——deadline 由 app 写入，此前
    # dispatcher env=120 与实际 30s 漂移，工单文案误导用户与坐席。
    waited_seconds = CS_HANDOFF_TIMEOUT_SECONDS
    try:
        if handoff.total_deadline_at and handoff.created_at:
            waited_seconds = max(1, round(
                (handoff.total_deadline_at - handoff.created_at).total_seconds(),
            ))
    except (TypeError, ValueError):
        pass
    title = f"人工超时留言：{fallback[:60]}"
    footer = f"（会话 {handoff.conversation_id}，等待人工 {waited_seconds}s 无人接入）"
    description = f"[超时降级] {fallback}\n{footer}"
    handoff_key = str(handoff.handoff_id)
    initial_ticket_id = str(handoff.ticket_id or "").strip()
    ticket_match = CSTicket.handoff_id == handoff_key
    if initial_ticket_id:
        ticket_match = or_(
            ticket_match,
            CSTicket.ticket_id == initial_ticket_id,
        )
    existing_ticket = (
        await session.execute(
            select(CSTicket)
            .where(
                CSTicket.tenant_id == tenant_id,
                ticket_match,
            )
            .order_by(CSTicket.created_at.asc(), CSTicket.id.asc())
            .limit(1)
            .with_for_update()
        )
    ).scalar_one_or_none()

    should_enrich = existing_ticket is None
    if existing_ticket is None:
        # handoff 行先提交、初始工单后写入。若回收器刚好抢在镜像工单
        # 写入前运行，必须占用行里预留的 ticket_id，避免生成第二个 ID。
        ticket_id = initial_ticket_id or (
            f"GD-{now:%Y%m%d}-{secrets.token_hex(2).upper()}"
        )
        existing_ticket = CSTicket(
            ticket_id=ticket_id,
            tenant_id=tenant_id,
            type="handoff",
            status="open",
            source="ai",
            conversation_id=str(handoff.conversation_id),
            user_id=str(handoff.user_id or ""),
            handoff_id=handoff_key,
            priority=ticket_priority,
            title=title,
            description=description,
        )
        session.add(existing_ticket)
    else:
        ticket_id = str(existing_ticket.ticket_id)
        initial_title = f"人工转接：{handoff.trigger_type}"
        initial_description = (
            str(handoff.trigger_reason)[:2000]
            if handoff.trigger_reason else None
        )
        # 只有未被坐席编辑的初始 AI 工单才替换成超时摘要并排队续写；
        # 已有人工作业的工单只补齐关联，不覆盖坐席内容。
        should_enrich = bool(
            existing_ticket.type == "handoff"
            and existing_ticket.status == "open"
            and existing_ticket.source == "ai"
            and existing_ticket.title == initial_title
            and existing_ticket.description == initial_description
        )
        existing_ticket.handoff_id = handoff_key
        existing_ticket.conversation_id = str(handoff.conversation_id)
        if handoff.user_id:
            existing_ticket.user_id = str(handoff.user_id)
        if should_enrich:
            existing_ticket.priority = ticket_priority
            existing_ticket.title = title
            existing_ticket.description = description

    await session.flush()
    message_ids = [
        int(row.id) for row in reversed(rows)
        if row.content and getattr(row, "id", None) is not None
    ]
    if should_enrich and user_texts and message_ids:
        fallback_hash = _timeout_ticket_fallback_hash(title, description)
        job = TimeoutSummary(
            ticket_id=ticket_id,
            tenant_id=tenant_id,
            user_texts=[],
            footer=footer,
            fallback_hash=fallback_hash,
        )
        session.add(CSTimeoutTicketSummaryJob(
            tenant_id=tenant_id,
            ticket_id=ticket_id,
            conversation_id=str(handoff.conversation_id),
            message_ids=message_ids,
            fallback_hash=fallback_hash,
            footer=footer,
        ))
        session.info.setdefault(_SUMMARY_JOBS, []).append(
            job
        )
    return ticket_id, fallback


def _terminal_reason(handoff, now: datetime) -> str | None:
    """工单是否该走终态关闭；返回原因，留在队列则返回 ``None``。"""
    if int(handoff.attempt_count or 0) >= CS_MAX_DISPATCH_ATTEMPTS:
        return REASON_MAX_ATTEMPTS
    if handoff.total_deadline_at is not None and handoff.total_deadline_at <= now:
        return REASON_TOTAL_DEADLINE
    return None


async def _release_assignment(
    session: AsyncSession,
    *,
    tenant_id: str,
    handoff_id: str,
    state: str,
    now: datetime,
) -> list[str]:
    """把该工单的活动 assignment 逐条终结；返回被解除的坐席 ID。"""
    released_agents: list[str] = []
    for assignment in await repository.lock_active_assignments_for_handoff(
        session, tenant_id=tenant_id, handoff_id=handoff_id
    ):
        assignment.state = state
        assignment.unassigned_at = now
        if assignment.agent_id:
            released_agents.append(str(assignment.agent_id))
    return released_agents


async def _close_handoff(
    session: AsyncSession,
    *,
    tenant_id: str,
    handoff,
    conversation,
    reason: str,
    now: datetime,
) -> None:
    """终态关闭：工单 closed、会话恢复 AI、活动 assignment 终结、广播事件。"""
    released_agents = await _release_assignment(
        session,
        tenant_id=tenant_id,
        handoff_id=handoff.handoff_id,
        state="expired",
        now=now,
    )

    previous_agent_id = handoff.assigned_agent_id
    handoff.handoff_state = "closed"
    # P3 SLA 分级：总等待期到点的关闭即 breach（与 warning 的扫描告警
    # 同一套 sla_level 口径；通知中心据事件展示升级告警）。
    sla_breach = reason == REASON_TOTAL_DEADLINE
    if sla_breach:
        handoff.sla_level = "breach"
    ticket_id: str | None = None
    request_summary = ""
    if reason == REASON_TOTAL_DEADLINE:
        # B 案（2026-10-08）：总等待期到点 → 登记留言工单（24h 回访承诺），
        # 把工单号写进 closed_reason 与会话通知消息，不再只留一句模糊话术。
        ticket_id, request_summary = await _build_timeout_ticket(
            session, tenant_id=tenant_id, handoff=handoff, now=now,
        )
        handoff.closed_reason = (
            f"total_deadline:人工坐席繁忙，已登记留言工单 {ticket_id}，"
            f"客服 24 小时内回访"
        )
    else:
        handoff.closed_reason = f"{reason}:超时未接单，已恢复 AI 服务"
    handoff.closed_at = now
    handoff.updated_at = now
    handoff.assigned_agent_id = None
    handoff.offered_at = None
    handoff.offer_expires_at = None

    if conversation is not None:
        # 「通知用户并恢复 AI」——会话回到 AI 处理，坐席归属清空。
        conversation.handling_mode = "ai"
        conversation.assigned_agent_id = None
        conversation.updated_at = now
        if ticket_id:
            from sqlalchemy import text

            from backend.customer_service.managers.message_manager import MessageManager

            row = (
                await session.execute(
                    text("SELECT phone FROM auth.users WHERE id::text = :uid LIMIT 1"),
                    {"uid": str(handoff.user_id or "")},
                )
            ).first()
            raw_phone = str(row[0] or "") if row else ""
            masked_phone = (
                f"{raw_phone[:3]}****{raw_phone[7:]}" if len(raw_phone) == 11 else ""
            )
            if masked_phone:
                contact_line = (
                    f"⏱ 客服将在 24 小时内回访。回访手机号是 {masked_phone} 吗？"
                    f"（回复「可以」，或直接发我正确的号码）"
                )
            else:
                contact_line = (
                    "⏱ 客服将在 24 小时内回访。如需电话回访，"
                    "请直接回复您的手机号。"
                )
            notice = (
                f"很抱歉，人工坐席暂时都无法接入。已为您整理工单：\n"
                f"📋 工单号：{ticket_id}\n"
                f"💬 诉求：{request_summary}\n"
                f"{contact_line}\n"
                f"您也可以继续问我其他问题～"
            )
            await MessageManager(session).create(
                str(handoff.conversation_id), notice, sender_type="system",
                metadata={"kind": "handoff_timeout_ticket", "ticket_id": ticket_id},
            )

    outbox.append_event(
        session,
        tenant_id=tenant_id,
        conversation_id=handoff.conversation_id,
        type=EVENT_HANDOFF_CLOSED,
        payload={
            "conversation_id": handoff.conversation_id,
            "handoff_id": handoff.handoff_id,
            "tenant_id": tenant_id,
            "reason": reason,
            "notify_user": True,
            "resume_ai": True,
            "previous_agent_id": previous_agent_id,
            "released_agent_ids": released_agents,
            "attempt_count": int(handoff.attempt_count or 0),
            "ticket_id": ticket_id,
            "sla_level": "breach" if sla_breach else None,
        },
        handoff_id=handoff.handoff_id,
        actor_user_id="cs_reaper",
        now=now,
    )
    if sla_breach:
        outbox.append_event(
            session,
            tenant_id=tenant_id,
            conversation_id=handoff.conversation_id,
            type="sla.breach",
            payload={
                "conversation_id": handoff.conversation_id,
                "handoff_id": handoff.handoff_id,
                "level": "breach",
                "closed_reason": str(handoff.closed_reason or ""),
                "ticket_id": ticket_id,
            },
            handoff_id=handoff.handoff_id,
            actor_user_id="cs_reaper",
            now=now,
        )


async def _release_offer(
    session: AsyncSession,
    *,
    tenant_id: str,
    handoff,
    conversation,
    now: datetime,
) -> None:
    """把过期 offer 放回等待队列（attempt 预算未用尽）。"""
    released_agents = await _release_assignment(
        session,
        tenant_id=tenant_id,
        handoff_id=handoff.handoff_id,
        state="expired",
        now=now,
    )

    previous_agent_id = handoff.assigned_agent_id
    handoff.handoff_state = "waiting_human"
    handoff.assigned_agent_id = None
    handoff.offered_at = None
    handoff.offer_expires_at = None
    handoff.updated_at = now

    if conversation is not None:
        conversation.assigned_agent_id = None
        conversation.handling_mode = "waiting_human"
        conversation.updated_at = now

    # 审查 #4：超时回收与主动拒单同语义 —— 计入自动置忙计数
    # （record_agent_reject 自身 fail-open，Redis 故障不影响回收事务）。
    # 指标不在这里打点：提交由 reap_stage 完成，run_tick 在提交后统一
    # 记 record_cs_reaped，避免回滚路径指标超报/双计（审查 #17）。
    for agent_id in released_agents:
        await agent_busy.record_agent_reject(tenant_id, agent_id)

    outbox.append_event(
        session,
        tenant_id=tenant_id,
        conversation_id=handoff.conversation_id,
        type=EVENT_OFFER_EXPIRED,
        payload={
            "conversation_id": handoff.conversation_id,
            "handoff_id": handoff.handoff_id,
            "tenant_id": tenant_id,
            "reason": REASON_OFFER_TIMEOUT,
            # 当事坐席据此在本工单上进入冷却期（dispatcher 侧排除）
            "previous_agent_id": previous_agent_id,
            "released_agent_ids": released_agents,
            "attempt_count": int(handoff.attempt_count or 0),
        },
        handoff_id=handoff.handoff_id,
        actor_user_id="cs_reaper",
        now=now,
    )


async def reap_expired_offers(
    session: AsyncSession,
    *,
    now: datetime,
    limit: int,
) -> ReapResult:
    """回收过期 offer：能重派就回队列，预算用尽就终态关闭。"""
    candidates = await repository.list_expired_offer_candidates(
        session, now=now, limit=limit
    )
    released = closed = contended = 0

    for tenant_id, handoff_id, conversation_id in candidates:
        # 加锁顺序必须是 conversations → handoffs（与 P4 入池、P6 派单、
        # P7 接单同序）；候选阶段的无锁读只用来拿到 conversation_id 定序。
        conversation = await repository.lock_conversation(
            session, tenant_id=tenant_id, conversation_id=conversation_id
        )
        if conversation is None:
            contended += 1
            continue

        handoff = await repository.lock_expired_offer_handoff(
            session, tenant_id=tenant_id, handoff_id=handoff_id, now=now
        )
        if handoff is None:
            contended += 1
            continue

        reason = _terminal_reason(handoff, now)
        if reason is None:
            await _release_offer(
                session,
                tenant_id=tenant_id,
                handoff=handoff,
                conversation=conversation,
                now=now,
            )
            released += 1
        else:
            await _close_handoff(
                session,
                tenant_id=tenant_id,
                handoff=handoff,
                conversation=conversation,
                reason=reason,
                now=now,
            )
            closed += 1

    return ReapResult(
        scanned=len(candidates),
        released=released,
        closed=closed,
        contended=contended,
    )


async def close_overdue_waiting_handoff(
    session: AsyncSession,
    *,
    tenant_id: str,
    handoff_id: str,
    conversation_id: str,
    now: datetime,
):
    """按统一锁序关单，锁内复核等待状态与期限。"""
    conversation = await repository.lock_conversation(
        session, tenant_id=tenant_id, conversation_id=conversation_id,
    )
    if conversation is None:
        return None

    handoff = await repository.lock_overdue_waiting_handoff(
        session, tenant_id=tenant_id, handoff_id=handoff_id, now=now,
    )
    if handoff is None or handoff.conversation_id != conversation_id:
        return None

    await _close_handoff(
        session, tenant_id=tenant_id, handoff=handoff, conversation=conversation,
        reason=REASON_TOTAL_DEADLINE, now=now,
    )
    return handoff


async def reap_overdue_waiting(
    session: AsyncSession,
    *,
    now: datetime,
    limit: int,
    closed_items: list[dict] | None = None,
) -> ReapResult:
    """关闭超过总等待期的排队工单。"""
    candidates = await repository.list_overdue_waiting_candidates(
        session, now=now, limit=limit
    )
    closed = 0

    for tenant_id, handoff_id, conversation_id in candidates:
        handoff = await close_overdue_waiting_handoff(
            session, tenant_id=tenant_id, handoff_id=handoff_id,
            conversation_id=conversation_id, now=now,
        )
        if handoff is None:
            continue
        closed += 1
        if closed_items is not None:
            closed_items.append({
                "handoff_id": handoff_id,
                "user_id": handoff.user_id,
                "conversation_id": conversation_id,
                "handoff_state": handoff.handoff_state,
            })

    return ReapResult(
        scanned=len(candidates), closed=closed, contended=len(candidates) - closed,
    )


async def reap_stale_human_active(
    session: AsyncSession,
    *,
    now: datetime,
    limit: int,
) -> ReapResult:
    """STOP CS-A P0-5：human_active 坐席离线自愈。

    条件（全部满足才恢复）：
      handoff_state == human_active
      AND assigned 坐席 presence 离线（Redis，fail-closed：查不了不恢复）
      AND 最后一条坐席消息/工单更新距今超过 CS_HUMAN_ACTIVE_OFFLINE_TIMEOUT_SECONDS
      AND 锁内 CAS（state + assigned_agent_id + assignment_version）仍成立
      AND 锁后复核 grace 期内没有坐席新消息（防「判掉线瞬间坐席正在回复」）

    恢复行为（E2）：human_active → waiting_human，清理 assignment（released，
    不排除该坐席本单——恢复上线可重新认领）、assignment_version+1、
    total_deadline 顺延一个完整窗口，dispatcher 下一 tick 自动重派。
    不直接落 ai_active：用户主动进入人工服务后优先继续找人工；重派预算
    耗尽后由既有 reaper 终态关闭并通知用户。
    """
    from backend.customer_service.handoff.lifecycle import transition_handoff

    candidates = await repository.list_human_active_candidates(
        session, now=now - timedelta(seconds=CS_HUMAN_ACTIVE_OFFLINE_TIMEOUT_SECONDS),
        limit=limit,
    )
    if not candidates:
        return ReapResult()

    scanned = contended = recovered = 0
    # presence 按租户批量判定；Redis 不可用（None）= fail-closed，本租户候选全部跳过
    by_tenant: dict[str, list[dict]] = {}
    for cand in candidates:
        by_tenant.setdefault(cand["tenant_id"], []).append(cand)

    for tenant_id, tenant_candidates in by_tenant.items():
        agent_ids = sorted({c["assigned_agent_id"] for c in tenant_candidates})
        online = await presence.online_agent_ids(tenant_id=tenant_id, agent_ids=agent_ids)
        if online is None:
            logger.warning(
                "[cs-reaper] presence unavailable, skip human_active recovery (tenant=%s)",
                tenant_id,
            )
            contended += len(tenant_candidates)
            continue

        for cand in tenant_candidates:
            scanned += 1
            if cand["assigned_agent_id"] in online:
                continue  # 坐席其实在线（候选时间粗筛误伤）

            # 加锁顺序 conversations → handoffs（与全模块约定一致）
            conversation = await repository.lock_conversation(
                session, tenant_id=tenant_id,
                conversation_id=cand["conversation_id"],
            )
            if conversation is None:
                contended += 1
                continue
            handoff = await repository.lock_stale_human_active_handoff(
                session,
                tenant_id=tenant_id,
                handoff_id=cand["handoff_id"],
                assigned_agent_id=cand["assigned_agent_id"],
                assignment_version=cand["assignment_version"],
            )
            if handoff is None:
                contended += 1
                continue

            # 锁内 grace 复核：候选预读后坐席又发了消息 → 放弃本轮恢复
            last_agent_msg_at = await repository.last_human_agent_message_at(
                session, conversation_id=cand["conversation_id"],
            )
            reference = last_agent_msg_at or handoff.updated_at or now
            if (now - reference).total_seconds() < CS_HUMAN_ACTIVE_OFFLINE_TIMEOUT_SECONDS:
                contended += 1
                continue

            await transition_handoff(
                session,
                tenant_id=tenant_id,
                handoff=handoff,
                conversation=conversation,
                target_state="waiting_human",
                clear_assigned_agent=True,
                bump_assignment_version=True,
                release_assignments="released",
                clear_offer_fields=True,
                event_type=EVENT_HUMAN_ACTIVE_RECOVERED,
                event_payload={
                    "reason": REASON_AGENT_OFFLINE,
                    "previous_agent_id": cand["assigned_agent_id"],
                    "offline_timeout_seconds": CS_HUMAN_ACTIVE_OFFLINE_TIMEOUT_SECONDS,
                    "notify_user": True,
                    # 自愈=主管重派同语义：重新计满重派窗口（不立即触发终态）
                    "deadline_extended": True,
                },
                actor_user_id="cs_reaper",
                now=now,
            )
            # 自愈后重新计满总等待期（与 reassign_handoff 同语义），否则
            # 人工已处理很久的工单回到队列下一 tick 就被 overdue 关闭。
            handoff.total_deadline_at = now + timedelta(
                seconds=_handoff_timeout_seconds()
            )
            recovered += 1

    return ReapResult(scanned=scanned, recovered=recovered, contended=contended)


def _handoff_timeout_seconds() -> int:
    from backend.config.customer_service import CS_HANDOFF_TIMEOUT_SECONDS

    return int(CS_HANDOFF_TIMEOUT_SECONDS)


async def reap_once(
    session: AsyncSession,
    *,
    now: datetime | None = None,
    limit: int | None = None,
) -> ReapResult:
    """一轮回收：先处理过期 offer，再关超期排队工单，最后自愈离线人工。

    顺序不可颠倒：``agent_offered`` 的行若已超总期限，需要先被
    ``reap_expired_offers`` 以 ``max_attempts``/``total_deadline`` 关闭；
    反过来先跑 ``reap_overdue_waiting`` 会漏掉这些行（它们状态不是
    ``waiting_human``）。human_active 自愈放最后：它消费 presence 且
    会让工单重新入队，前两段的终态判定先执行避免同轮重复处理。
    """
    now = now or _now()
    batch = limit if limit is not None else CS_REAPER_BATCH_LIMIT

    expired = await reap_expired_offers(session, now=now, limit=batch)
    overdue = await reap_overdue_waiting(session, now=now, limit=batch)
    recovered = await reap_stale_human_active(session, now=now, limit=batch)
    return ReapResult(
        scanned=expired.scanned + overdue.scanned + recovered.scanned,
        released=expired.released,
        closed=expired.closed + overdue.closed,
        contended=expired.contended + overdue.contended + recovered.contended,
        recovered=recovered.recovered,
    )
