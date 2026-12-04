"""Agent 长任务的 MCP 委托凭证不进入任务输入或图状态。"""
from __future__ import annotations

import os
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.security import delegated_token_context as delegated
from backend.security import task_delegation


def test_app_startup_initializes_task_storage_schema(monkeypatch):
    from backend import feedback
    monkeypatch.setattr(feedback, "init_db", lambda: None)

    from backend.app import server
    from backend.services import task_service

    initialized = []
    monkeypatch.setattr(
        task_service, "ensure_schema", lambda: initialized.append("ready"),
    )

    startup_hooks = server.app.router.on_startup
    assert startup_hooks.index(server.init_checkpoint_storage) < startup_hooks.index(
        server.init_task_storage_schema,
    )
    server.init_task_storage_schema()

    assert initialized == ["ready"]


def test_task_schema_initialization_uses_postgres_advisory_lock(monkeypatch):
    from backend.services import task_service

    calls = []

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def execute(self, query, params=None):
            calls.append((query, params))

    class FakeConnection:
        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def cursor(self):
            return FakeCursor()

    monkeypatch.setattr(task_service, "_schema_ready", False)
    monkeypatch.setattr(task_service, "_pooled_conn", FakeConnection)

    task_service.ensure_schema()

    expected_params = (
        task_service._SCHEMA_LOCK_NAMESPACE,
        task_service._SCHEMA_LOCK_KEY,
    )
    assert calls[0] == (
        "SELECT pg_advisory_lock(hashtext(%s), %s)", expected_params,
    )
    assert "CREATE TABLE IF NOT EXISTS tasks" in calls[1][0]
    assert calls[2] == (
        "SELECT pg_advisory_unlock(hashtext(%s), %s)", expected_params,
    )


def _active_token(monkeypatch, *, exp=1600, user_id="42", tenant_id="t1"):
    monkeypatch.setattr(
        "backend.security.local_jwt.verify_access_token",
        lambda _token: {
            "type": "access", "userId": user_id, "tenant_id": tenant_id,
            "exp": exp, "jti": "jti-1",
        },
    )
    monkeypatch.setattr(
        "backend.infra.redis.client.get_auth_redis",
        lambda: SimpleNamespace(exists=lambda _key: 1),
    )


def test_store_task_token_only_as_expiring_cipher(monkeypatch):
    now = 1000
    monkeypatch.setattr(task_delegation.time, "time", lambda: now)
    _active_token(monkeypatch, exp=1600)
    inserted = {}
    monkeypatch.setattr(
        "backend.shared.crypto.encrypt_secret",
        lambda token: "enc:encrypted-value" if token == "user-jwt" else "enc:bad",
    )

    def store(task_id, user_id, tenant_id, token_cipher, expires_at):
        inserted.update(locals())

    monkeypatch.setattr(
        "backend.services.task_service.store_task_delegated_credential", store,
    )

    assert task_delegation.store_task_subject_token(
        "task-1", user_id="42", tenant_id="t1", token="user-jwt",
    )
    assert inserted["token_cipher"] == "enc:encrypted-value"
    assert inserted["token_cipher"] != "user-jwt"
    assert inserted["expires_at"] == datetime.fromtimestamp(1600, tz=timezone.utc)


def test_store_skips_token_when_session_is_revoked(monkeypatch):
    _active_token(monkeypatch)
    monkeypatch.setattr(
        "backend.infra.redis.client.get_auth_redis",
        lambda: SimpleNamespace(exists=lambda _key: 0),
    )
    monkeypatch.setattr(
        "backend.services.task_service.store_task_delegated_credential",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("不得落库")),
    )

    assert not task_delegation.store_task_subject_token(
        "task-1", user_id="42", tenant_id="t1", token="revoked-jwt",
    )


def test_owner_resume_replaces_short_lived_task_credential(monkeypatch):
    now = 1000
    monkeypatch.setattr(task_delegation.time, "time", lambda: now)
    _active_token(monkeypatch, exp=1600)
    refreshed = {}
    monkeypatch.setattr(
        "backend.shared.crypto.encrypt_secret", lambda _token: "enc:new-cipher",
    )

    def refresh(task_id, user_id, tenant_id, token_cipher, expires_at):
        refreshed.update(locals())

    monkeypatch.setattr(
        "backend.services.task_service.refresh_task_delegated_credential", refresh,
    )
    assert task_delegation.refresh_task_subject_token(
        "task-1", user_id="42", tenant_id="t1", token="fresh-user-jwt",
    )
    assert refreshed["token_cipher"] == "enc:new-cipher"
    assert refreshed["expires_at"] == datetime.fromtimestamp(1600, tz=timezone.utc)


def test_worker_load_checks_identity_session_and_original_expiry(monkeypatch):
    now = 1000
    monkeypatch.setattr(task_delegation.time, "time", lambda: now)
    _active_token(monkeypatch, exp=1600)
    monkeypatch.setattr(
        "backend.services.task_service.get_task_delegated_credential",
        lambda *_a, **_kw: (
            "enc:encrypted-value", datetime.fromtimestamp(1300, tz=timezone.utc),
        ),
    )
    monkeypatch.setattr(
        "backend.shared.crypto.decrypt_secret", lambda _cipher: "user-jwt",
    )

    token, ttl = task_delegation.load_task_subject_token(
        "task-1", user_id="42", tenant_id="t1",
    )
    assert token == "user-jwt"
    assert ttl == 300

    rejected, rejected_ttl = task_delegation.load_task_subject_token(
        "task-1", user_id="42", tenant_id="other-tenant",
    )
    assert rejected == ""
    assert rejected_ttl == 0


def test_task_executor_binds_delegated_token_only_for_execution(monkeypatch):
    from backend.models.task import TaskRecord
    from backend.orchestration.checkpoint.task_executor import TaskGraphExecutor

    monkeypatch.setattr(
        task_delegation, "load_task_subject_token",
        lambda *_a, **_kw: ("worker-jwt", 120.0),
    )
    monkeypatch.setattr(
        "backend.prompts.hot_reload.ensure_prompt_snapshot_fresh", lambda: None,
    )
    monkeypatch.setattr(
        "backend.prompts.service.prompt_service.pin_snapshot", lambda: None,
    )
    executor = TaskGraphExecutor(graph=object())
    observed = {}

    def execute_inner(record, **_kwargs):
        observed["token"] = delegated.get_current_subject_token(
            user_id=record.user_id, tenant_id=record.tenant_id,
        )
        return {"status": "SUCCESS"}

    executor._execute_inner = execute_inner
    record = TaskRecord(
        id="task-1", user_id="42", tenant_id="t1", biz_type="agent_chat_long",
    )
    assert executor.execute(record)["status"] == "SUCCESS"
    assert observed["token"] == "worker-jwt"
    assert delegated.get_current_subject_token(
        user_id="42", tenant_id="t1",
    ) == ""


def test_task_schema_keeps_cipher_separate_and_clears_terminal_records():
    schema_path = Path(__file__).resolve().parents[1] / "tasks" / "schema.sql"
    schema = schema_path.read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS task_delegated_credentials" in schema
    assert "token_cipher  TEXT NOT NULL CHECK (token_cipher LIKE 'enc:%')" in schema
    assert "clear_terminal_task_delegated_credential" in schema
    assert "NEW.status IN ('SUCCESS', 'FAILED', 'CANCELLED')" in schema


def test_expired_task_credential_cleanup_is_scheduled_and_routed(monkeypatch):
    from backend.tasks.celery_app import celery_app
    from backend.tasks.queue_router import beat_queue
    from backend.tasks.task_maintenance_tasks import delegated_credential_cleanup

    monkeypatch.setattr(
        "backend.services.task_service.cleanup_expired_task_delegated_credentials",
        lambda: 3,
    )

    result = delegated_credential_cleanup.run()
    entry = celery_app.conf.beat_schedule["tasks-delegated-credential-cleanup"]

    assert result == {"ok": True, "deleted": 3}
    assert entry["task"] == "tasks.delegated_credential_cleanup"
    assert entry["schedule"] == 300.0
    assert entry["options"]["queue"] == beat_queue(entry["task"])
    assert entry["task"] in celery_app.tasks


def test_expired_task_credential_cleanup_failure_is_visible(monkeypatch):
    from backend.tasks.task_maintenance_tasks import delegated_credential_cleanup

    def fail_cleanup():
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(
        "backend.services.task_service.cleanup_expired_task_delegated_credentials",
        fail_cleanup,
    )

    result = delegated_credential_cleanup.run()

    assert result["ok"] is False
    assert result["deleted"] == 0
    assert result["error"] == "database unavailable"


def test_task_credential_mutations_use_transactional_row_lock(monkeypatch):
    from contextlib import contextmanager

    from backend.services import task_service

    statements = []
    connections = []

    class FakeCursor:
        rowcount = 0

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, query, _params=None):
            statement = " ".join(query.split())
            statements.append(statement)
            if statement.startswith("SELECT id FROM tasks"):
                self.result = ("task-id",)
            elif statement.startswith(
                    "INSERT INTO task_delegated_credentials"):
                self.rowcount = 1

        def fetchone(self):
            return getattr(self, "result", None)

    class FakeConnection:
        def __init__(self):
            self.transaction_calls = 0

        def cursor(self):
            return FakeCursor()

        @contextmanager
        def transaction(self):
            self.transaction_calls += 1
            yield

    @contextmanager
    def fake_pooled_conn():
        connection = FakeConnection()
        connections.append(connection)
        yield connection

    monkeypatch.setattr(task_service, "ensure_schema", lambda: None)
    monkeypatch.setattr(task_service, "_pooled_conn", fake_pooled_conn)
    expires_at = datetime.now(timezone.utc)

    task_service.store_task_delegated_credential(
        "task-id", "user-id", "tenant-id", "enc:stored", expires_at,
    )
    task_service.refresh_task_delegated_credential(
        "task-id", "user-id", "tenant-id", "enc:refreshed", expires_at,
    )

    lock_queries = [
        statement for statement in statements
        if statement.startswith("SELECT id FROM tasks")
    ]
    assert len(lock_queries) == 2
    assert all("FOR UPDATE" in statement for statement in lock_queries)
    assert len(connections) == 2
    assert all(connection.transaction_calls == 1 for connection in connections)


@pytest.mark.parametrize(
    ("operation", "initial_status"),
    (("store", "PENDING"), ("refresh", "PAUSED")),
)
def test_terminal_transition_cannot_leave_task_delegated_credential(
    monkeypatch, operation, initial_status,
):
    """真 PostgreSQL 上证明任务行锁覆盖凭证写入与终态触发器。"""
    if os.getenv("MCP_PERSISTENCE_TEST") != "1":
        pytest.skip("只在隔离 PostgreSQL 环境运行凭证并发验收")

    from backend.config.database import MEMORY_DB_CONFIG
    from backend.services import task_service

    database = MEMORY_DB_CONFIG
    if (
        database.get("host") not in {"localhost", "127.0.0.1", "::1"}
        or not str(database.get("dbname") or "").endswith("_test")
    ):
        pytest.fail("凭证并发验收只允许回环上的 *_test 数据库")

    task_service.ensure_schema()
    task_id = str(uuid.uuid4())
    user_id = f"mcp-lock-{uuid.uuid4().hex}"
    tenant_id = f"mcp-lock-{uuid.uuid4().hex}"
    task_service.create_task(
        user_id,
        "MCP 委托凭证终态竞态回归",
        tenant_id=tenant_id,
        biz_type="agent_chat_long",
        task_id=task_id,
    )
    if initial_status == "PAUSED":
        with task_service._conn() as connection, connection.cursor() as cursor:
            cursor.execute(
                "UPDATE tasks SET status = %s WHERE id = %s",
                (initial_status, task_id),
            )

    selected_task = threading.Event()
    allow_credential_write = threading.Event()
    terminal_backend_ready = threading.Event()
    terminal_update_done = threading.Event()
    terminal_backend_pid: list[int] = []
    failures: list[Exception] = []
    worker_thread: threading.Thread | None = None
    terminal_thread: threading.Thread | None = None
    credential_count = -1
    final_status = ""
    row_lock_observed = False
    original_pooled_conn = task_service._pooled_conn

    class PausingCursor:
        def __init__(self, cursor):
            self._cursor = cursor
            self._pause_after_fetch = False

        def __enter__(self):
            self._cursor.__enter__()
            return self

        def __exit__(self, *args):
            return self._cursor.__exit__(*args)

        def execute(self, query, params=None):
            self._cursor.execute(query, params)
            normalized = " ".join(str(query).split()).lower()
            self._pause_after_fetch = (
                normalized.startswith("select id from tasks")
                and "for update" in normalized
            )

        def fetchone(self):
            row = self._cursor.fetchone()
            if self._pause_after_fetch:
                self._pause_after_fetch = False
                selected_task.set()
                if not allow_credential_write.wait(timeout=15):
                    raise TimeoutError("并发测试未释放委托凭证写入")
            return row

        def __getattr__(self, name):
            return getattr(self._cursor, name)

    class PausingConnection:
        def __init__(self, connection):
            self._connection = connection

        def transaction(self):
            return self._connection.transaction()

        def cursor(self, *args, **kwargs):
            return PausingCursor(self._connection.cursor(*args, **kwargs))

    from contextlib import contextmanager

    @contextmanager
    def pausing_pooled_conn():
        with original_pooled_conn() as connection:
            yield PausingConnection(connection)

    def store_or_refresh_credential():
        try:
            mutation = (
                task_service.store_task_delegated_credential
                if operation == "store"
                else task_service.refresh_task_delegated_credential
            )
            mutation(
                task_id,
                user_id,
                tenant_id,
                "enc:concurrency-test",
                datetime.now(timezone.utc) + timedelta(minutes=10),
            )
        except Exception as exc:
            failures.append(exc)

    def mark_task_terminal():
        try:
            with task_service._conn() as connection, connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                terminal_backend_pid.append(int(cursor.fetchone()[0]))
                terminal_backend_ready.set()
                cursor.execute(
                    "UPDATE tasks SET status = 'CANCELLED' WHERE id = %s",
                    (task_id,),
                )
            terminal_update_done.set()
        except Exception as exc:
            failures.append(exc)
            terminal_backend_ready.set()

    def wait_for_row_lock() -> bool:
        if not terminal_backend_ready.wait(timeout=10):
            return False
        if not terminal_backend_pid:
            return False
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if terminal_update_done.is_set():
                return False
            with task_service._conn() as connection, connection.cursor() as cursor:
                cursor.execute(
                    "SELECT wait_event_type, query FROM pg_stat_activity "
                    "WHERE pid = %s",
                    (terminal_backend_pid[0],),
                )
                activity = cursor.fetchone()
            if (
                activity
                and activity[0] == "Lock"
                and "update tasks set status" in str(activity[1]).lower()
            ):
                return True
            time.sleep(0.02)
        return False

    monkeypatch.setattr(task_service, "_pooled_conn", pausing_pooled_conn)
    try:
        worker_thread = threading.Thread(
            target=store_or_refresh_credential, daemon=True,
        )
        worker_thread.start()
        assert selected_task.wait(timeout=10), "凭证写入未锁定符合状态的任务行"

        terminal_thread = threading.Thread(target=mark_task_terminal, daemon=True)
        terminal_thread.start()
        row_lock_observed = wait_for_row_lock()
    finally:
        allow_credential_write.set()
        if worker_thread is not None:
            worker_thread.join(timeout=20)
        if terminal_thread is not None:
            terminal_thread.join(timeout=20)
        monkeypatch.setattr(task_service, "_pooled_conn", original_pooled_conn)
        with task_service._conn() as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT status FROM tasks WHERE id = %s",
                (task_id,),
            )
            status_row = cursor.fetchone()
            final_status = str(status_row[0]) if status_row else ""
            cursor.execute(
                "SELECT count(*) FROM task_delegated_credentials "
                "WHERE task_id = %s",
                (task_id,),
            )
            credential_count = int(cursor.fetchone()[0])
            cursor.execute(
                "DELETE FROM task_delegated_credentials WHERE task_id = %s",
                (task_id,),
            )
            cursor.execute("DELETE FROM tasks WHERE id = %s", (task_id,))

    assert worker_thread is not None and not worker_thread.is_alive()
    assert terminal_thread is not None and not terminal_thread.is_alive()
    assert not failures, f"委托凭证并发操作失败：{failures!r}"
    assert terminal_update_done.is_set(), "任务终态更新未完成"
    assert row_lock_observed, "终态更新未等待凭证事务持有的任务行锁"
    assert final_status == "CANCELLED"
    assert credential_count == 0, "终态清理后委托密文不得重新插入"
