import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy.sql import Select, Update

from backend.customer_service.handoff.dispatch import reaper
from backend.customer_service.models.message import CSMessage
from backend.customer_service.models.ticket import (
    CSTicket,
    CSTimeoutTicketSummaryJob,
)
from scripts.init_db import MIGRATION_TARGETS, discover_migrations

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return self

    def all(self):
        return list(self._rows)

    def scalar_one_or_none(self):
        return self._rows[0] if self._rows else None


class _Transaction:
    async def __aenter__(self):
        return self

    async def __aexit__(self, _exc_type, _exc, _traceback):
        return False


class _SummaryDb:
    def __init__(self, job):
        self.job = job
        self.now = NOW
        self.claim_statements = []
        self.ticket_updates = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, _exc_type, _exc, _traceback):
        return False

    def begin(self):
        return _Transaction()

    async def execute(self, statement):
        if isinstance(statement, Select):
            if statement._limit_clause is not None:
                self.claim_statements.append(statement)
                due = (
                    self.job.status == "pending"
                    and self.job.next_attempt_at <= self.now
                    and (
                        self.job.lease_until is None
                        or self.job.lease_until <= self.now
                    )
                )
                return _Rows([self.job] if due else [])
            entity = statement.column_descriptions[0].get("entity")
            if entity is CSTimeoutTicketSummaryJob:
                return _Rows([self.job])
            if entity is CSTicket:
                return _Rows([self.ticket])
            if entity is CSMessage or entity is None:
                return _Rows([(1, "订单迟迟没发货")])
        if isinstance(statement, Update):
            self.ticket_updates += 1
            params = statement.compile().params
            self.ticket.title = params["title"]
            self.ticket.description = params["description"]
            return SimpleNamespace(rowcount=1)
        raise AssertionError(f"unexpected statement: {type(statement)!r}")


def _job():
    title = "人工超时留言：订单迟迟没发货"
    description = "[超时降级] 订单迟迟没发货\n（会话 conv-1）"
    return SimpleNamespace(
        tenant_id="tenant-a",
        ticket_id="GD-20261202-ABCD",
        conversation_id="conv-1",
        message_ids=[1],
        fallback_hash=reaper._timeout_ticket_fallback_hash(title, description),
        footer="（会话 conv-1）",
        status="pending",
        attempt_count=0,
        next_attempt_at=NOW - timedelta(seconds=1),
        lease_until=None,
        last_error_code=None,
        updated_at=NOW,
        completed_at=None,
    )


def _ticket(job):
    return SimpleNamespace(
        tenant_id=job.tenant_id,
        ticket_id=job.ticket_id,
        status="open",
        title="人工超时留言：订单迟迟没发货",
        description="[超时降级] 订单迟迟没发货\n（会话 conv-1）",
    )


@pytest.mark.asyncio
async def test_failed_summary_retries_and_success_updates_existing_ticket(
    monkeypatch,
):
    job = _job()
    db = _SummaryDb(job)
    db.ticket = _ticket(job)
    now = NOW
    monkeypatch.setattr(reaper, "_now", lambda: now)
    monkeypatch.setattr(
        "backend.memory.database.AsyncSessionLocal", lambda: db,
    )
    monkeypatch.setattr(reaper, "_compress_request_sync", lambda _texts: None)

    attempted = await reaper.process_pending_timeout_ticket_summaries(
        tenant_id=job.tenant_id, ticket_ids=[job.ticket_id], limit=1,
    )

    assert attempted == 1
    assert job.status == "pending"
    assert job.message_ids == [1]
    assert job.last_error_code == "summary_unavailable"
    assert job.lease_until is None
    assert job.next_attempt_at == NOW + timedelta(seconds=30)

    now = job.next_attempt_at
    db.now = now
    monkeypatch.setattr(
        reaper, "_compress_request_sync", lambda _texts: "订单一直没有发货",
    )
    attempted = await reaper.process_pending_timeout_ticket_summaries(
        tenant_id=job.tenant_id, ticket_ids=[job.ticket_id], limit=1,
    )

    assert attempted == 1
    assert job.status == "completed"
    assert job.message_ids == []
    assert db.ticket_updates == 1
    assert db.ticket.title == "人工超时留言：订单一直没有发货"
    assert "订单一直没有发货" in db.ticket.description
    assert all(
        statement._for_update_arg.skip_locked
        for statement in db.claim_statements
    )

    assert await reaper.process_pending_timeout_ticket_summaries(
        tenant_id=job.tenant_id, ticket_ids=[job.ticket_id], limit=1,
    ) == 0
    assert db.ticket_updates == 1


@pytest.mark.asyncio
async def test_parallel_summary_scans_claim_only_once(monkeypatch):
    job = _job()
    db = _SummaryDb(job)
    db.ticket = _ticket(job)
    calls = 0
    monkeypatch.setattr(reaper, "_now", lambda: NOW)
    monkeypatch.setattr(
        "backend.memory.database.AsyncSessionLocal", lambda: db,
    )

    def summarize(_texts):
        nonlocal calls
        calls += 1
        return "订单一直没有发货"

    monkeypatch.setattr(reaper, "_compress_request_sync", summarize)
    first, second = await asyncio.gather(
        reaper.process_pending_timeout_ticket_summaries(limit=1),
        reaper.process_pending_timeout_ticket_summaries(limit=1),
    )

    assert first + second == 1
    assert calls == 1
    assert len(db.claim_statements) == 2


@pytest.mark.asyncio
async def test_pending_summary_retry_is_scheduled_without_waiting(monkeypatch):
    started = asyncio.Event()
    release = asyncio.Event()

    async def wait_for_release():
        started.set()
        await release.wait()

    monkeypatch.setattr(
        reaper, "_pending_summary_scan_task", None,
    )
    monkeypatch.setattr(
        reaper, "_summary_tasks", set(),
    )
    monkeypatch.setattr(
        reaper, "process_pending_timeout_ticket_summaries", wait_for_release,
    )

    reaper.start_pending_timeout_ticket_summaries()
    first_task = reaper._pending_summary_scan_task
    reaper.start_pending_timeout_ticket_summaries()

    assert reaper._pending_summary_scan_task is first_task
    assert first_task is not None
    await asyncio.wait_for(started.wait(), timeout=1)
    assert not first_task.done()
    release.set()
    await first_task


def test_retry_backoff_is_bounded():
    assert reaper._summary_retry_delay(1) == timedelta(seconds=30)
    assert reaper._summary_retry_delay(100) == timedelta(seconds=900)


def test_summary_switch_off_skips_model_scheduling(monkeypatch):
    from backend.config import customer_service as cs_config

    monkeypatch.setattr(cs_config, "CS_TIMEOUT_TICKET_SUMMARY_ENABLED", False)
    monkeypatch.setattr(reaper, "_summary_tasks", set())
    monkeypatch.setattr(reaper, "_pending_summary_scan_task", None)
    monkeypatch.setattr(
        reaper.asyncio,
        "create_task",
        lambda *_args, **_kwargs: pytest.fail("关闭摘要时不应调度模型任务"),
    )
    job = SimpleNamespace(ticket_id="synthetic-ticket")
    session = SimpleNamespace(info={reaper._SUMMARY_JOBS: [job]})

    reaper.start_committed_timeout_summaries(session)
    reaper.start_pending_timeout_ticket_summaries()

    assert session.info[reaper._SUMMARY_JOBS] == [job]
    assert reaper._summary_tasks == set()
    assert reaper._pending_summary_scan_task is None


def test_summary_migration_is_registered_for_customer_service_smoke():
    migration = "159_cs_timeout_ticket_summary_jobs.sql"
    ordered, unregistered = discover_migrations()

    assert unregistered == []
    assert MIGRATION_TARGETS[migration] == "memory"
    assert migration in [name for name, _target in ordered]


@pytest.mark.asyncio
async def test_summary_does_not_overwrite_agent_edited_ticket(monkeypatch):
    job = _job()
    db = _SummaryDb(job)
    db.ticket = _ticket(job)
    db.ticket.title = "坐席已补充订单信息"
    monkeypatch.setattr(reaper, "_now", lambda: NOW)
    monkeypatch.setattr(
        "backend.memory.database.AsyncSessionLocal", lambda: db,
    )

    await reaper._finish_timeout_summary_job(job, "模型生成的摘要")

    assert job.status == "superseded"
    assert db.ticket_updates == 0
