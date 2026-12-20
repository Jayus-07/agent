"""本机验收库首管理员身份服务的离线边界测试。"""
from __future__ import annotations

import asyncio

import pytest

from backend.security.local_identity_service import (
    LocalIdentityInitializationError,
    LocalIdentityService,
    _issue_fresh_database_receipt,
)
from backend.security.local_jwt import verify_password


class _Result:
    def __init__(self, *, row=None, count=None):
        self._row = row
        self._count = count

    def mappings(self):
        return self

    def first(self):
        return self._row

    def one(self):
        return self._row

    def scalar_one(self):
        return self._count


class _Database:
    def __init__(self, *, user_count=0, fail_audit=False):
        self.user_count = user_count
        self.fail_audit = fail_audit
        self.lock = asyncio.Lock()
        self.users = []
        self.audits = []


class _Session:
    def __init__(self, database, *, database_oid=76543):
        self.database = database
        self.database_oid = database_oid
        self.staged_user = None
        self.staged_audit = None
        self.locked = False
        self.did_rollback = False
        self.did_commit = False
        self.params = []
        self.statements = []

    async def execute(self, statement, params=None):
        sql = str(statement)
        self.statements.append(sql)
        self.params.append(params or {})
        if "SELECT d.datname" in sql:
            await asyncio.sleep(0)
            return _Result(row={
                "datname": "agent_local_acceptance",
                "database_oid": self.database_oid,
                "server_address": "127.0.0.1",
                "server_port": 5432,
                "owner_role": "agent_local_acceptance_ops",
            })
        if "LOCK TABLE auth.users" in sql:
            await self.database.lock.acquire()
            self.locked = True
            return _Result()
        if "SELECT COUNT(*) FROM auth.users" in sql:
            return _Result(count=self.database.user_count)
        if "INSERT INTO auth.users" in sql:
            self.staged_user = {
                "id": 44,
                "username": (params or {})["username"],
                "real_name": (params or {})["real_name"],
                "role": "super_admin",
                "tenant_id": "default",
                "password_hash": (params or {})["password_hash"],
            }
            return _Result(row=self.staged_user)
        if "INSERT INTO auth.rbac_audits" in sql:
            if self.database.fail_audit:
                raise RuntimeError("离线注入的审计失败")
            self.staged_audit = dict(params or {})
            return _Result()
        return _Result()

    async def commit(self):
        if self.staged_user is not None:
            self.database.users.append(self.staged_user)
            self.database.user_count += 1
        if self.staged_audit is not None:
            self.database.audits.append(self.staged_audit)
        self.did_commit = True
        self._release_lock()

    async def rollback(self):
        self.staged_user = None
        self.staged_audit = None
        self.did_rollback = True
        self._release_lock()

    def _release_lock(self):
        if self.locked:
            self.database.lock.release()
            self.locked = False


def _receipt():
    return _issue_fresh_database_receipt(
        database_name="agent_local_acceptance",
        database_oid=76543,
        server_address="127.0.0.1",
        server_port=5432,
        owner_role="agent_local_acceptance_ops",
    )


def test_creates_only_new_super_admin_and_audit_in_one_commit():
    database = _Database()
    session = _Session(database)
    password = "EvalPass123"

    result = asyncio.run(LocalIdentityService().create_initial_super_admin(
        session,
        receipt=_receipt(),
        username="ops_eval",
        password=password,
        real_name="验收管理员",
    ))

    assert result == {
        "user_id": 44,
        "username": "ops_eval",
        "real_name": "验收管理员",
        "role": "super_admin",
        "tenant_id": "default",
    }
    assert database.user_count == 1
    assert len(database.users) == 1
    assert len(database.audits) == 1
    assert database.audits[0]["target_user_id"] == 44
    audit_sql = next(
        sql for sql in session.statements if "INSERT INTO auth.rbac_audits" in sql
    )
    assert "actor_user_id" in audit_sql and ":tenant_id, NULL" in audit_sql
    stored_hash = database.users[0]["password_hash"]
    assert stored_hash != password
    assert verify_password(password, stored_hash)
    assert all(password not in repr(params) for params in session.params)
    assert session.did_commit


def test_rejects_existing_user_table_without_modifying_existing_account():
    database = _Database(user_count=1)
    session = _Session(database)

    with pytest.raises(LocalIdentityInitializationError, match="已有账号"):
        asyncio.run(LocalIdentityService().create_initial_super_admin(
            session,
            receipt=_receipt(),
            username="ops_eval",
            password="EvalPass123",
        ))

    assert database.user_count == 1
    assert database.users == []
    assert database.audits == []
    assert session.did_rollback


def test_rejects_wrong_target_and_forged_receipt():
    service = LocalIdentityService()
    wrong_target_session = _Session(_Database(), database_oid=99999)
    with pytest.raises(LocalIdentityInitializationError, match="不是刚创建"):
        asyncio.run(service.create_initial_super_admin(
            wrong_target_session,
            receipt=_receipt(),
            username="ops_eval",
            password="EvalPass123",
        ))

    with pytest.raises(LocalIdentityInitializationError, match="凭证"):
        asyncio.run(service.create_initial_super_admin(
            _Session(_Database()),
            receipt=object(),
            username="ops_eval",
            password="EvalPass123",
        ))


def test_receipt_issuer_rejects_nonlocal_or_unapproved_database_owner():
    with pytest.raises(LocalIdentityInitializationError, match="来源信息不完整"):
        _issue_fresh_database_receipt(
            database_name="agent_local_acceptance",
            database_oid=76543,
            server_address="10.0.0.8",
            server_port=5432,
            owner_role="agent_local_acceptance_ops",
        )
    with pytest.raises(LocalIdentityInitializationError, match="来源信息不完整"):
        _issue_fresh_database_receipt(
            database_name="agent_local_acceptance",
            database_oid=76543,
            server_address="127.0.0.1",
            server_port=5432,
            owner_role="postgres",
        )
    with pytest.raises(LocalIdentityInitializationError, match="来源信息不完整"):
        _issue_fresh_database_receipt(
            database_name="agent_memory",
            database_oid=76543,
            server_address="127.0.0.1",
            server_port=5432,
            owner_role="agent_local_acceptance_ops",
        )


def test_receipt_is_one_use_even_when_called_concurrently():
    database = _Database()
    receipt = _receipt()
    sessions = (_Session(database), _Session(database))

    async def run_both():
        return await asyncio.gather(
            *(
                LocalIdentityService().create_initial_super_admin(
                    session,
                    receipt=receipt,
                    username="ops_eval",
                    password="EvalPass123",
                )
                for session in sessions
            ),
            return_exceptions=True,
        )

    results = asyncio.run(run_both())
    assert sum(isinstance(item, dict) for item in results) == 1
    errors = [item for item in results if isinstance(item, Exception)]
    assert len(errors) == 1
    assert isinstance(errors[0], LocalIdentityInitializationError)
    assert database.user_count == 1
    assert len(database.users) == 1
    assert len(database.audits) == 1


def test_failure_during_audit_rolls_back_user_insert():
    database = _Database(fail_audit=True)
    session = _Session(database)

    with pytest.raises(RuntimeError, match="审计失败"):
        asyncio.run(LocalIdentityService().create_initial_super_admin(
            session,
            receipt=_receipt(),
            username="ops_eval",
            password="EvalPass123",
        ))

    assert database.user_count == 0
    assert database.users == []
    assert database.audits == []
    assert not session.did_commit
    assert session.did_rollback


@pytest.mark.parametrize("username,password", [
    ("admin", "EvalPass123"),
    ("ops_eval", "weak"),
])
def test_rejects_invalid_account_or_password_before_consuming_receipt(
    username, password,
):
    receipt = _receipt()
    session = _Session(_Database())

    with pytest.raises(LocalIdentityInitializationError):
        asyncio.run(LocalIdentityService().create_initial_super_admin(
            session,
            receipt=receipt,
            username=username,
            password=password,
        ))
    assert not session.params
