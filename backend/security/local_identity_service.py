"""本机隔离验收库的首个管理员身份服务。

此服务没有 HTTP 路由。只有受信初始化器签发的一次性新库凭证可以调用，
并且只允许在空用户表中创建新账号，不提供提升或修改已有用户的能力。
"""
from __future__ import annotations

import ipaddress
import json
import re
import threading
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text

from backend.security.local_jwt import hash_password

_USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{2,20}$")
_OPS_PREFIXES = ("ops_", "svc_")
_ACCEPTANCE_DATABASE = "agent_local_acceptance"
_ACCEPTANCE_OPERATOR = "agent_local_acceptance_ops"
_RECEIPT_ISSUER = object()
_RECEIPTS_LOCK = threading.Lock()
_RECEIPTS: dict[object, tuple[tuple[str, int, str, int, str], bool]] = {}


class LocalIdentityInitializationError(RuntimeError):
    """本机首管理员初始化被安全检查拒绝。"""


@dataclass(frozen=True, slots=True)
class _FreshDatabaseReceipt:
    """由本机建库流程签发、不能序列化传入的数据库来源凭证。"""

    database_name: str
    database_oid: int
    server_address: str
    server_port: int
    owner_role: str
    _nonce: object

    def __init__(
        self,
        database_name: str,
        database_oid: int,
        server_address: str,
        server_port: int,
        owner_role: str,
        *,
        _issuer: object,
        _nonce: object,
    ) -> None:
        if _issuer is not _RECEIPT_ISSUER:
            raise TypeError("新库凭证只能由受信建库流程签发")
        object.__setattr__(self, "database_name", database_name)
        object.__setattr__(self, "database_oid", database_oid)
        object.__setattr__(self, "server_address", server_address)
        object.__setattr__(self, "server_port", server_port)
        object.__setattr__(self, "owner_role", owner_role)
        object.__setattr__(self, "_nonce", _nonce)


def _issue_fresh_database_receipt(
    *,
    database_name: str,
    database_oid: int,
    server_address: str,
    server_port: int,
    owner_role: str,
) -> _FreshDatabaseReceipt:
    """供受信建库流程在 CREATE DATABASE 成功后签发一次性凭证。"""
    try:
        local_server = ipaddress.ip_address(server_address).is_loopback
    except ValueError:
        local_server = False
    if (
        database_name != _ACCEPTANCE_DATABASE
        or database_oid <= 0
        or not local_server
        or server_port < 1
        or server_port > 65535
        or owner_role != _ACCEPTANCE_OPERATOR
    ):
        raise LocalIdentityInitializationError("新库来源信息不完整")
    nonce = object()
    receipt = _FreshDatabaseReceipt(
        database_name,
        database_oid,
        server_address,
        server_port,
        owner_role,
        _issuer=_RECEIPT_ISSUER,
        _nonce=nonce,
    )
    fingerprint = (
        database_name,
        database_oid,
        server_address,
        server_port,
        owner_role,
    )
    with _RECEIPTS_LOCK:
        _RECEIPTS[nonce] = (fingerprint, False)
    return receipt


async def _consume_fresh_database_receipt(
    session: Any,
    receipt: _FreshDatabaseReceipt,
) -> None:
    """核对当前连接与来源凭证一致，并原子地消费凭证。"""
    if not isinstance(receipt, _FreshDatabaseReceipt):
        raise LocalIdentityInitializationError("缺少受信新库凭证")

    fingerprint = (
        receipt.database_name,
        receipt.database_oid,
        receipt.server_address,
        receipt.server_port,
        receipt.owner_role,
    )
    with _RECEIPTS_LOCK:
        registered = _RECEIPTS.get(receipt._nonce)
        if registered is None or registered[0] != fingerprint:
            raise LocalIdentityInitializationError("新库凭证无效或来源不明")
        if registered[1]:
            raise LocalIdentityInitializationError("新库凭证已使用")

    result = await session.execute(text(
        "SELECT d.datname, d.oid::bigint AS database_oid, "
        "inet_server_addr()::text AS server_address, "
        "current_setting('port')::integer AS server_port, "
        "current_user AS owner_role "
        "FROM pg_catalog.pg_database AS d "
        "WHERE d.datname = current_database()"
    ))
    target = result.mappings().first()
    observed = None if target is None else (
        target["datname"],
        int(target["database_oid"]),
        target["server_address"],
        int(target["server_port"]),
        target["owner_role"],
    )
    if observed != fingerprint:
        raise LocalIdentityInitializationError("当前连接不是刚创建的新验收库")

    with _RECEIPTS_LOCK:
        registered = _RECEIPTS.get(receipt._nonce)
        if registered is None or registered[0] != fingerprint or registered[1]:
            raise LocalIdentityInitializationError("新库凭证已使用或已失效")
        _RECEIPTS[receipt._nonce] = (fingerprint, True)


def _valid_new_username(username: str) -> bool:
    """沿用管理端创建账号规则：11 位数字，或 ops_/svc_ 运维账号。"""
    if len(username) == 11 and username.isdigit():
        return True
    return username.startswith(_OPS_PREFIXES) and bool(
        _USERNAME_RE.fullmatch(username)
    )


def _password_policy_error(password: str) -> str | None:
    """沿用注册密码规则，避免初始化路径放宽口令要求。"""
    if not 8 <= len(password) <= 20:
        return "密码长度需为 8-20 位"
    if not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        return "密码需同时包含字母和数字"
    return None


class LocalIdentityService:
    """本机验收初始化使用的正式身份写入能力。"""

    async def create_initial_super_admin(
        self,
        session: Any,
        *,
        receipt: _FreshDatabaseReceipt,
        username: str,
        password: str,
        real_name: str = "",
    ) -> dict[str, Any]:
        """只在来源可信且尚无账号的新库中，原子创建首个 super_admin。"""
        username = str(username or "").strip()
        if not _valid_new_username(username):
            raise LocalIdentityInitializationError(
                "账号需为 11 位数字，或以 ops_/svc_ 开头且不超过 20 位"
            )
        password_error = _password_policy_error(password)
        if password_error:
            raise LocalIdentityInitializationError(password_error)
        tenant_id = "default"

        try:
            await session.execute(text(
                "SET TRANSACTION ISOLATION LEVEL READ COMMITTED"
            ))
            await _consume_fresh_database_receipt(session, receipt)
            await session.execute(text(
                "LOCK TABLE auth.users IN ACCESS EXCLUSIVE MODE"
            ))
            count = (await session.execute(text(
                "SELECT COUNT(*) FROM auth.users"
            ))).scalar_one()
            if int(count) != 0:
                raise LocalIdentityInitializationError(
                    "验收库中已有账号，拒绝重复初始化或提升已有账号"
                )

            row = (await session.execute(text(
                "INSERT INTO auth.users "
                "(username, password_hash, real_name, dept, role, status, "
                "tenant_id, email, must_change_password) "
                "VALUES (:username, :password_hash, :real_name, '', "
                "'super_admin', 1, :tenant_id, '', FALSE) "
                "RETURNING id, username, real_name, role, tenant_id"
            ), {
                "username": username,
                "password_hash": hash_password(password),
                "real_name": str(real_name or "").strip()[:50],
                "tenant_id": tenant_id,
            })).mappings().one()

            await session.execute(text(
                "INSERT INTO auth.rbac_audits "
                "(tenant_id, actor_user_id, target_user_id, action, "
                "before_state, after_state, result) "
                "VALUES (:tenant_id, NULL, :target_user_id, 'user.bootstrap', "
                "CAST(:before_state AS JSONB), CAST(:after_state AS JSONB), "
                "'success')"
            ), {
                "tenant_id": tenant_id,
                "target_user_id": int(row["id"]),
                "before_state": "{}",
                "after_state": json.dumps({
                    "username": username,
                    "platformRole": "super_admin",
                    "source": "local_acceptance_initializer",
                }, ensure_ascii=False),
            })
            await session.commit()
            return {
                "user_id": int(row["id"]),
                "username": row["username"],
                "real_name": row["real_name"],
                "role": row["role"],
                "tenant_id": row["tenant_id"],
            }
        except BaseException:
            await session.rollback()
            raise
