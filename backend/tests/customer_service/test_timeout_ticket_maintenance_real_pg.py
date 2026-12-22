"""真实 PostgreSQL：维护扫描超时关单只登记一张关联工单。"""
from __future__ import annotations

import asyncio
import os
import uuid
from datetime import datetime, timedelta, timezone

import psycopg2
import pytest
from sqlalchemy import delete, select

from backend.config.database import MEMORY_DB_CONFIG
from backend.customer_service.models.conversation import CSConversation
from backend.customer_service.models.event import CSEvent
from backend.customer_service.models.handoff import CSHandoff
from backend.customer_service.models.message import CSMessage
from backend.customer_service.models.ticket import (
    CSTicket,
    CSTimeoutTicketSummaryJob,
)


def _require_isolated_timeout_pg() -> None:
    """仅允许显式指定的客服超时测试库，禁止误连共享或生产库。"""
    if os.getenv("CS_TIMEOUT_TICKET_PG_TEST") != "1":
        pytest.skip("需显式启用 CS_TIMEOUT_TICKET_PG_TEST=1 才运行真实 PG 回归")

    config = MEMORY_DB_CONFIG
    database = str(config.get("dbname", "")).lower()
    host = str(config.get("host", "")).lower()
    if not (
        database.startswith("cs_timeout_")
        and database.endswith("_test")
        and host == "cs-timeout-pg"
    ):
        pytest.fail("真实 PG 回归只允许隔离容器 cs-timeout-pg 的 cs_timeout_*_test 库")

    try:
        with psycopg2.connect(**config, connect_timeout=2) as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT current_database()")
                actual_database = str(cursor.fetchone()[0]).lower()
                cursor.execute(
                    "SELECT to_regclass('customer_service.handoffs'), "
                    "to_regclass('customer_service.conversations'), "
                    "to_regclass('customer_service.messages'), "
                    "to_regclass('customer_service.tickets'), "
                    "to_regclass('customer_service.events'), "
                    "to_regclass('customer_service.timeout_ticket_summary_jobs')"
                )
                tables = cursor.fetchone()
    except Exception as exc:  # pragma: no cover - 环境缺失路径
        pytest.fail(f"指定的隔离 PostgreSQL 不可用：{type(exc).__name__}")

    if actual_database != database:
        pytest.fail("隔离 PostgreSQL 实际库名与显式配置不一致")
    if not tables or any(table is None for table in tables):
        pytest.fail("隔离 PostgreSQL 尚未应用客服超时关单所需迁移")


def test_timeout_maintenance_creates_one_persisted_linked_ticket() -> None:
    """同一超时会话重复扫描，只留一张工单和一条用户通知。"""
    _require_isolated_timeout_pg()

    from backend.config import customer_service as cs_config
    from backend.customer_service.maintenance import scan_handoff_timeouts
    from backend.customer_service.managers.message_manager import MessageManager
    from backend.memory.database import AsyncSessionLocal

    assert cs_config.CS_TIMEOUT_TICKET_SUMMARY_ENABLED is False

    suffix = uuid.uuid4().hex[:12]
    tenant_id = f"cs-timeout-tenant-{suffix}"
    conversation_id = f"cs-timeout-conv-{suffix}"
    handoff_id = f"cs-timeout-handoff-{suffix}"
    user_id = f"cs-timeout-user-{suffix}"
    trace_id = f"cs-timeout-trace-{suffix}"
    now = datetime.now(timezone.utc)
    timeout_seconds = max(30, int(cs_config.CS_HANDOFF_TIMEOUT_SECONDS))

    async def seed() -> None:
        async with AsyncSessionLocal() as session, session.begin():
            session.add(CSConversation(
                conversation_id=conversation_id,
                user_id=user_id,
                tenant_id=tenant_id,
                conversation_status="open",
                handling_mode="waiting_human",
                created_at=now - timedelta(seconds=timeout_seconds + 5),
            ))
            await session.flush()
            session.add(CSHandoff(
                handoff_id=handoff_id,
                conversation_id=conversation_id,
                user_id=user_id,
                tenant_id=tenant_id,
                handoff_state="waiting_human",
                trigger_type="user_request",
                trigger_reason="合成客服超时回归",
                total_deadline_at=now - timedelta(seconds=2),
                created_at=now - timedelta(seconds=timeout_seconds + 5),
            ))
            await session.flush()
            await MessageManager(session).create(
                conversation_id,
                "合成测试消息：查询配送进度。",
                sender_type="user",
                trace_id=trace_id,
                metadata={"test_fixture": "cs_timeout_ticket_pg"},
            )

    async def read_back() -> dict:
        async with AsyncSessionLocal() as session:
            handoff = (
                await session.execute(
                    select(CSHandoff).where(CSHandoff.handoff_id == handoff_id)
                )
            ).scalar_one()
            conversation = (
                await session.execute(
                    select(CSConversation).where(
                        CSConversation.conversation_id == conversation_id
                    )
                )
            ).scalar_one()
            tickets = (
                await session.execute(
                    select(CSTicket).where(
                        CSTicket.tenant_id == tenant_id,
                        CSTicket.handoff_id == handoff_id,
                    )
                )
            ).scalars().all()
            messages = (
                await session.execute(
                    select(CSMessage).where(
                        CSMessage.conversation_id == conversation_id,
                        CSMessage.sender_type == "system",
                        CSMessage.metadata_["kind"].as_string()
                        == "handoff_timeout_ticket",
                    )
                )
            ).scalars().all()
            events = (
                await session.execute(
                    select(CSEvent).where(
                        CSEvent.conversation_id == conversation_id,
                        CSEvent.type == "conversation.handoff_closed",
                    )
                )
            ).scalars().all()
            breaches = (
                await session.execute(
                    select(CSEvent).where(
                        CSEvent.conversation_id == conversation_id,
                        CSEvent.type == "sla.breach",
                    )
                )
            ).scalars().all()
            summary_jobs = (
                await session.execute(
                    select(CSTimeoutTicketSummaryJob).where(
                        CSTimeoutTicketSummaryJob.tenant_id == tenant_id,
                    )
                )
            ).scalars().all()
            source_messages = (
                await session.execute(
                    select(CSMessage).where(
                        CSMessage.conversation_id == conversation_id,
                        CSMessage.sender_type == "user",
                    )
                )
            ).scalars().all()
            return {
                "handoff": handoff,
                "conversation": conversation,
                "tickets": tickets,
                "messages": messages,
                "events": events,
                "breaches": breaches,
                "summary_jobs": summary_jobs,
                "source_messages": source_messages,
            }

    async def cleanup() -> None:
        async with AsyncSessionLocal() as session, session.begin():
            await session.execute(delete(CSTimeoutTicketSummaryJob).where(
                CSTimeoutTicketSummaryJob.tenant_id == tenant_id,
            ))
            await session.execute(delete(CSTicket).where(
                CSTicket.tenant_id == tenant_id,
                CSTicket.handoff_id == handoff_id,
            ))
            await session.execute(delete(CSEvent).where(
                CSEvent.conversation_id == conversation_id,
            ))
            await session.execute(delete(CSMessage).where(
                CSMessage.conversation_id == conversation_id,
            ))
            await session.execute(delete(CSHandoff).where(
                CSHandoff.tenant_id == tenant_id,
                CSHandoff.handoff_id == handoff_id,
            ))
            await session.execute(delete(CSConversation).where(
                CSConversation.tenant_id == tenant_id,
                CSConversation.conversation_id == conversation_id,
            ))

    try:
        asyncio.run(seed())

        first = scan_handoff_timeouts()
        assert first["ok"] is True
        assert first["count"] == 1
        assert [item["handoff_id"] for item in first["closed"]] == [handoff_id]

        second = scan_handoff_timeouts()
        assert second["ok"] is True
        assert second["closed"] == []

        persisted = asyncio.run(read_back())
        assert persisted["handoff"].handoff_state == "closed"
        assert persisted["handoff"].closed_reason
        assert persisted["conversation"].handling_mode == "ai"
        assert len(persisted["tickets"]) == 1

        ticket = persisted["tickets"][0]
        assert ticket.status == "open"
        assert ticket.conversation_id == conversation_id
        assert ticket.user_id == user_id
        ticket_id = ticket.ticket_id
        assert ticket_id in persisted["handoff"].closed_reason

        assert len(persisted["messages"]) == 1
        notice = persisted["messages"][0]
        assert notice.metadata_["ticket_id"] == ticket_id
        assert ticket_id in notice.content

        assert len(persisted["events"]) == 1
        close_event = persisted["events"][0]
        assert close_event.handoff_id == handoff_id
        assert close_event.payload["ticket_id"] == ticket_id
        assert close_event.payload["notify_user"] is True
        assert close_event.outbox_status == "pending"
        assert len(persisted["breaches"]) == 1
        assert persisted["breaches"][0].payload["ticket_id"] == ticket_id

        assert len(persisted["summary_jobs"]) == 1
        assert persisted["summary_jobs"][0].status == "pending"
        assert len(persisted["source_messages"]) == 1
        assert persisted["source_messages"][0].trace_id == trace_id
    finally:
        asyncio.run(cleanup())
