"""管理员取消停滞任务的离线回归测试。"""

from __future__ import annotations

from types import SimpleNamespace

from backend.models.task import TaskStatus


class _Cursor:
    def __init__(self, result):
        self.result = result
        self.sql = ""
        self.args = ()

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def execute(self, sql, args):
        self.sql = sql
        self.args = args

    def fetchone(self):
        return self.result


class _Connection:
    def __init__(self, cursor):
        self._cursor = cursor

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def cursor(self):
        return self._cursor


def test_orphan_cancel_uses_atomic_status_age_and_lease_guard(monkeypatch):
    from backend.services import task_service

    cursor = _Cursor(("task-1",))
    monkeypatch.setattr(task_service, "ensure_schema", lambda: None)
    monkeypatch.setattr(
        task_service, "_pooled_conn", lambda: _Connection(cursor))

    cancelled = task_service.mark_cancelled_if_orphaned_running(
        "task-1", stale_after_seconds=300)

    assert cancelled
    assert "WHERE id = %s AND status = %s" in cursor.sql
    assert "updated_at < now()" in cursor.sql
    assert "lease_expires_at IS NULL OR lease_expires_at <= now()" in cursor.sql
    assert "RETURNING id" in cursor.sql
    assert cursor.args == (
        TaskStatus.CANCELLED.value,
        "管理员撤销：任务无有效执行租约且状态停滞",
        "ADMIN_FORCE_CANCEL",
        "task-1",
        TaskStatus.RUNNING.value,
        "300",
    )


def test_orphan_cancel_reports_cas_lost_race(monkeypatch):
    from backend.services import task_service

    cursor = _Cursor(None)
    monkeypatch.setattr(task_service, "ensure_schema", lambda: None)
    monkeypatch.setattr(
        task_service, "_pooled_conn", lambda: _Connection(cursor))

    cancelled = task_service.mark_cancelled_if_orphaned_running(
        "task-1", stale_after_seconds=300)

    assert not cancelled


def test_force_cancel_closes_only_orphaned_running_task(monkeypatch):
    from backend.config.tasks import TASK_LEASE_TTL_SECONDS
    from backend.services import task_service
    from backend.tasks import task_manager

    running = SimpleNamespace(status=TaskStatus.RUNNING)
    cancelled = SimpleNamespace(status=TaskStatus.CANCELLED)
    rows = iter((running, cancelled))
    monkeypatch.setattr(task_service, "get_task", lambda _task_id: next(rows))
    monkeypatch.setattr(task_manager, "request_cancel", lambda _task_id: True)
    monkeypatch.setattr(
        task_service, "mark_cancelled_if_orphaned_running",
        lambda _task_id, *, stale_after_seconds: (
            stale_after_seconds == TASK_LEASE_TTL_SECONDS),
    )
    monkeypatch.setattr(
        task_service, "reap_zombie_running",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError(
            "取消流程不应使用忽略租约状态的通用收尸")),
    )
    events = []
    monkeypatch.setattr(task_manager, "clear_flags", lambda _task_id: None)
    monkeypatch.setattr(
        task_manager, "publish_event",
        lambda task_id, event, **payload: events.append(
            (task_id, event, payload)),
    )

    result = task_manager.force_cancel_task("task-1")

    assert result == {"flag": True, "forced": True, "status": "CANCELLED"}
    assert events == [(
        "task-1", "cancelled",
        {"message": "管理员撤销：无有效租约的停滞任务已收口"},
    )]


def test_force_cancel_leaves_fresh_running_task_to_worker(monkeypatch):
    from backend.services import task_service
    from backend.tasks import task_manager

    running = SimpleNamespace(status=TaskStatus.RUNNING)
    rows = iter((running, running))
    monkeypatch.setattr(task_service, "get_task", lambda _task_id: next(rows))
    monkeypatch.setattr(task_manager, "request_cancel", lambda _task_id: True)
    monkeypatch.setattr(
        task_service, "mark_cancelled_if_orphaned_running",
        lambda _task_id, *, stale_after_seconds: False,
    )
    monkeypatch.setattr(
        task_manager, "clear_flags",
        lambda _task_id: (_ for _ in ()).throw(AssertionError(
            "有效运行任务不能清取消标志")),
    )
    monkeypatch.setattr(
        task_manager, "publish_event",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError(
            "有效运行任务等待 Worker 节点边界，不提前广播终态")),
    )

    result = task_manager.force_cancel_task("task-1")

    assert result == {"flag": True, "forced": False, "status": "RUNNING"}
