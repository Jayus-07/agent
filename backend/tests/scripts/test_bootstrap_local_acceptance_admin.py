"""本机验收库初始化器的纯离线安全检查。"""
from __future__ import annotations

from pathlib import Path

import pytest

from backend.scripts import bootstrap_local_acceptance_admin as initializer
from backend.security.local_identity_service import LocalIdentityInitializationError
from scripts import init_db


class _FakeCursor:
    def __init__(self, connection):
        self.connection = connection
        self.one = None
        self.many = []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, sql, params=None):
        self.connection.statements.append((sql, params))
        normalized = " ".join(sql.split()).lower()
        self.one = None
        self.many = []
        if normalized.startswith("select oid from pg_catalog.pg_database"):
            self.one = (self.connection.oid,) if self.connection.exists else None
        elif "inet_server_addr()::text" in normalized and "pg_database" in normalized:
            self.one = (
                self.connection.oid,
                "127.0.0.1",
                "agent_local_acceptance_ops",
            )
        elif normalized.startswith("select oid::bigint from pg_catalog.pg_database"):
            self.one = (self.connection.oid,) if self.connection.exists else None
        elif normalized.startswith("create database"):
            self.connection.exists = True
        elif normalized.startswith("revoke connect") and self.connection.fail_revoke:
            raise RuntimeError("注入的 ACL 更新失败")
        elif normalized.startswith("select pid from pg_catalog.pg_stat_activity"):
            self.many = list(self.connection.active_sessions)
        elif normalized.startswith("drop database"):
            self.connection.exists = False
            self.connection.dropped = True

    def fetchone(self):
        return self.one

    def fetchall(self):
        return self.many


class _FakeConnection:
    def __init__(
        self,
        *,
        exists=False,
        fail_revoke=False,
        oid=76543,
        active_sessions=(),
    ):
        self.exists = exists
        self.fail_revoke = fail_revoke
        self.oid = oid
        self.active_sessions = active_sessions
        self.statements = []
        self.autocommit = False
        self.dropped = False

    def cursor(self):
        return _FakeCursor(self)


class _LedgerCursor:
    def __init__(self, connection):
        self.connection = connection

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, sql, params):
        self.connection.statement = sql
        self.connection.params = params


class _LedgerConnection:
    def __init__(self):
        self.statement = ""
        self.params = None
        self.commits = 0

    def cursor(self):
        return _LedgerCursor(self)

    def commit(self):
        self.commits += 1


def test_default_off_does_not_connect_or_write(monkeypatch, capsys):
    monkeypatch.delenv(initializer._ENABLE_VARIABLE, raising=False)

    assert initializer.main() == 2
    assert "已关闭" in capsys.readouterr().out


def test_current_migration_gap_blocks_before_prompt_or_database_connection(
    monkeypatch, capsys
):
    monkeypatch.setenv(initializer._ENABLE_VARIABLE, "1")
    monkeypatch.setattr(initializer.sys, "argv", ["bootstrap-local-admin"])
    monkeypatch.setattr(initializer.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(
        initializer,
        "_connect",
        lambda *_args, **_kwargs: pytest.fail("不应连接数据库"),
    )
    monkeypatch.setattr(
        "builtins.input",
        lambda *_args, **_kwargs: pytest.fail("不应要求用户继续"),
    )

    assert initializer.main() == 2
    output = capsys.readouterr().out
    assert "108_evaluation_v2_domain.sql" in output
    assert "不会给操作角色增加 CREATEROLE" in output


def test_official_skip_helper_records_checksum_and_commits():
    connection = _LedgerConnection()
    sql = "CREATE TABLE owned_by_runtime (id integer)"

    init_db.record_skipped_migration(connection, "049_task_pending_recovery.sql", sql)

    assert "public.schema_migrations" in connection.statement
    assert connection.params[0] == "049_task_pending_recovery.sql"
    assert connection.params[1] == init_db.checksum_of(sql)
    assert connection.params[2] == "skipped"
    assert connection.commits == 1


def test_requires_dedicated_low_privilege_local_operator():
    initializer._validate_operator_row({
        "current_user": "agent_local_acceptance_ops",
        "session_user": "agent_local_acceptance_ops",
        "client_address": "127.0.0.1",
        "server_address": "::1",
        "is_superuser": False,
        "can_create_database": True,
        "can_create_roles": False,
        "has_privileged_membership": False,
    })

    bad_rows = [
        {"current_user": "postgres", "session_user": "postgres",
         "client_address": "127.0.0.1",
         "server_address": "127.0.0.1", "is_superuser": False,
         "can_create_database": True, "can_create_roles": False,
         "has_privileged_membership": False},
        {"current_user": "agent_local_acceptance_ops",
         "session_user": "agent_local_acceptance_ops", "client_address": "10.0.0.5",
         "server_address": "127.0.0.1", "is_superuser": False,
         "can_create_database": True, "can_create_roles": False,
         "has_privileged_membership": False},
        {"current_user": "agent_local_acceptance_ops",
         "session_user": "agent_local_acceptance_ops", "client_address": "127.0.0.1",
         "server_address": "127.0.0.1", "is_superuser": True,
         "can_create_database": True, "can_create_roles": False,
         "has_privileged_membership": False},
        {"current_user": "agent_local_acceptance_ops",
         "session_user": "agent_local_acceptance_ops", "client_address": "127.0.0.1",
         "server_address": "127.0.0.1", "is_superuser": False,
         "can_create_database": True, "can_create_roles": True,
         "has_privileged_membership": False},
        {"current_user": "agent_local_acceptance_ops",
         "session_user": "agent_local_acceptance_ops", "client_address": "127.0.0.1",
         "server_address": "127.0.0.1", "is_superuser": False,
         "can_create_database": False, "can_create_roles": False,
         "has_privileged_membership": False},
        {"current_user": "agent_local_acceptance_ops",
         "session_user": "different_login", "client_address": "127.0.0.1",
         "server_address": "127.0.0.1", "is_superuser": False,
         "can_create_database": True, "can_create_roles": False,
         "has_privileged_membership": False},
        {"current_user": "agent_local_acceptance_ops",
         "session_user": "agent_local_acceptance_ops", "client_address": "127.0.0.1",
         "server_address": "127.0.0.1", "is_superuser": False,
         "can_create_database": True, "can_create_roles": False,
         "has_privileged_membership": True},
    ]
    for row in bad_rows:
        with pytest.raises(LocalIdentityInitializationError):
            initializer._validate_operator_row(row)


def test_official_memory_migrations_are_blocked_before_any_database_write():
    plan, unknown = init_db.discover_migrations()
    assert not unknown
    role_migrations = initializer._role_admin_migrations(
        plan,
        Path(init_db.MIGRATIONS_DIR),
    )
    assert "108_evaluation_v2_domain.sql" in role_migrations

    with pytest.raises(LocalIdentityInitializationError, match="108_evaluation_v2_domain"):
        initializer._preflight_official_migrations(init_db)


def test_create_uses_pristine_template_and_blocks_connections_first():
    connection = _FakeConnection()

    target = initializer._create_fresh_target(connection, 5432)

    assert target.name == "agent_local_acceptance"
    assert target.oid == 76543
    sql = [item[0] for item in connection.statements]
    assert any("TEMPLATE = template0" in item for item in sql)
    assert any("ALLOW_CONNECTIONS = false" in item for item in sql)
    assert any("REVOKE CONNECT" in item for item in sql)
    assert any("ALLOW_CONNECTIONS = true" in item for item in sql)


def test_existing_target_is_rejected_without_drop_or_recreate():
    connection = _FakeConnection(exists=True)

    with pytest.raises(LocalIdentityInitializationError, match="已存在"):
        initializer._create_fresh_target(connection, 5432)

    assert not connection.dropped
    assert not any(
        sql.lower().startswith("create database")
        for sql, _params in connection.statements
    )


def test_failed_creation_step_drops_only_the_database_created_in_this_call():
    connection = _FakeConnection(fail_revoke=True)

    with pytest.raises(RuntimeError, match="ACL 更新失败"):
        initializer._create_fresh_target(connection, 5432)

    assert connection.dropped
    assert not connection.exists


def test_cleanup_refuses_oid_change_or_another_active_session():
    unknown = _FakeConnection(exists=True)
    with pytest.raises(LocalIdentityInitializationError, match="无法确认"):
        initializer._drop_created_target(
            unknown,
            "agent_local_acceptance",
            None,
        )
    assert not unknown.dropped

    changed = _FakeConnection(exists=True, oid=123)
    with pytest.raises(LocalIdentityInitializationError, match="OID 已变化"):
        initializer._drop_created_target(changed, "agent_local_acceptance", 456)
    assert not changed.dropped

    busy = _FakeConnection(exists=True, active_sessions=[(9876,)])
    with pytest.raises(LocalIdentityInitializationError, match="其他数据库会话"):
        initializer._drop_created_target(busy, "agent_local_acceptance", 76543)
    assert not busy.dropped
