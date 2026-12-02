"""CSTicket ORM model — customer_service.tickets（migration 036，批次C）。

统一工单：投诉工单（此前仅内存模拟）与转人工单（handoffs.ticket_id 游离
字符串）收编落库。字段语义见 migration 文件头注释。
"""
from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB

from backend.customer_service.models.conversation import CSBase


def _now():
    return datetime.now(timezone.utc)


TICKET_TYPES = ("complaint", "handoff", "inquiry", "repair")
TICKET_STATUSES = ("open", "processing", "pending_user", "resolved", "closed")
TICKET_SOURCES = ("ai", "agent", "user")
TICKET_PRIORITIES = ("low", "medium", "high", "critical")

# 状态机（线性，无回环；复用 BusinessRuleError 报非法流转）
VALID_TICKET_TRANSITIONS: dict[str, frozenset[str]] = {
    "open": frozenset({"processing", "pending_user", "resolved", "closed"}),
    "processing": frozenset({"pending_user", "resolved", "closed"}),
    "pending_user": frozenset({"processing", "resolved", "closed"}),
    "resolved": frozenset({"closed"}),
    "closed": frozenset(),
}


class CSTicket(CSBase):
    __tablename__ = "tickets"
    __table_args__ = (
        Index("uq_cs_tickets_tenant_ticket_id", "tenant_id", "ticket_id",
              unique=True),
        Index("idx_cs_tickets_user_status", "tenant_id", "user_id", "status",
              "created_at"),
        Index("idx_cs_tickets_tenant_status", "tenant_id", "status",
              "priority", "created_at"),
        Index("idx_cs_tickets_conversation", "conversation_id"),
        {"schema": "customer_service"},
    )

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    ticket_id = Column(String(64), nullable=False)
    tenant_id = Column(String(64), nullable=False, default="default")
    type = Column(String(30), nullable=False, default="inquiry")
    status = Column(String(30), nullable=False, default="open")
    source = Column(String(30), nullable=False, default="ai")
    conversation_id = Column(String(64), nullable=False)
    user_id = Column(String(64), nullable=False)
    handoff_id = Column(String(64), nullable=True)
    assigned_agent_id = Column(String(64), nullable=True)
    priority = Column(String(10), nullable=False, default="medium")
    title = Column(String(200), nullable=False, default="")
    description = Column(Text, nullable=True)
    resolution = Column(Text, nullable=True)
    severity = Column(String(20), nullable=True)
    created_at = Column(DateTime(timezone=True), default=_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now,
                        nullable=False)
    resolved_at = Column(DateTime(timezone=True), nullable=True)
    closed_at = Column(DateTime(timezone=True), nullable=True)


class CSTimeoutTicketSummaryJob(CSBase):
    """超时工单摘要的持久任务；只保存消息引用，不复制客户原文。"""

    __tablename__ = "timeout_ticket_summary_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'completed', 'superseded')",
            name="ck_cs_timeout_summary_status",
        ),
        CheckConstraint(
            "attempt_count >= 0", name="ck_cs_timeout_summary_attempts",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "ticket_id"],
            [
                "customer_service.tickets.tenant_id",
                "customer_service.tickets.ticket_id",
            ],
            ondelete="CASCADE",
            name="fk_cs_timeout_ticket_summary_jobs_ticket",
        ),
        Index(
            "idx_cs_timeout_summary_pending",
            "next_attempt_at",
            "lease_until",
            postgresql_where=text("status = 'pending'"),
        ),
        {"schema": "customer_service"},
    )

    tenant_id = Column(String(64), primary_key=True)
    ticket_id = Column(String(64), primary_key=True)
    conversation_id = Column(String(64), nullable=False)
    message_ids = Column(JSONB, nullable=False, default=list)
    fallback_hash = Column(String(64), nullable=False)
    footer = Column(Text, nullable=True)
    status = Column(String(16), nullable=False, default="pending")
    attempt_count = Column(Integer, nullable=False, default=0)
    next_attempt_at = Column(
        DateTime(timezone=True), nullable=False, default=_now,
    )
    lease_until = Column(DateTime(timezone=True), nullable=True)
    last_error_code = Column(String(64), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_now)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=_now)
    completed_at = Column(DateTime(timezone=True), nullable=True)
