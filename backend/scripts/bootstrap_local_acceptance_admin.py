"""默认关闭的本机隔离验收库首管理员初始化器。

调用方式：python -m backend.scripts.bootstrap_local_acceptance_admin
必须使用专用本机 PostgreSQL 角色；本工具不提供 HTTP 入口，也不接受口令参数。
"""
from __future__ import annotations

import asyncio
import getpass
import ipaddress
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.security.local_identity_service import (  # noqa: E402
    LocalIdentityInitializationError,
    LocalIdentityService,
    _issue_fresh_database_receipt,
)

_OPERATOR_ROLE = "agent_local_acceptance_ops"
_DATABASE_NAME = "agent_local_acceptance"
_ENABLE_VARIABLE = "AGENT_LOCAL_ACCEPTANCE_INIT_ENABLED"
_PORT_VARIABLE = "AGENT_LOCAL_ACCEPTANCE_PGPORT"
_DEFAULT_PORT = 5432
_ADVISORY_LOCK_KEYS = (20261208, 801)
_ROLE_DDL_RE = re.compile(
    r"\b(?:CREATE|ALTER|DROP)\s+(?:ROLE|USER)\b|"
    r"\bGRANT\s+[A-Za-z_][A-Za-z0-9_$]*\s+TO\s+CURRENT_USER\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class _CreatedTarget:
    name: str
    oid: int
    server_address: str
    server_port: int
    owner_role: str


def _is_loopback(value: str | None) -> bool:
    try:
        return ipaddress.ip_address(str(value or "")).is_loopback
    except ValueError:
        return False


def _validate_operator_row(row: dict[str, Any] | None) -> None:
    """确认连接者是专用的本机低权限建库身份。"""
    if row is None:
        raise LocalIdentityInitializationError("无法确认 PostgreSQL 操作身份")
    if (
        row.get("current_user") != _OPERATOR_ROLE
        or row.get("session_user") != _OPERATOR_ROLE
    ):
        raise LocalIdentityInitializationError("必须使用专用本机操作角色")
    if not _is_loopback(row.get("client_address")) or not _is_loopback(
        row.get("server_address")
    ):
        raise LocalIdentityInitializationError("只允许连接本机回环地址上的数据库")
    if (
        row.get("is_superuser")
        or row.get("can_create_roles")
        or row.get("has_privileged_membership")
    ):
        raise LocalIdentityInitializationError(
            "本机操作角色不得拥有超级用户或创建角色权限"
        )
    if not row.get("can_create_database"):
        raise LocalIdentityInitializationError("本机操作角色缺少 CREATEDB 权限")


def _role_admin_migrations(plan, migrations_dir: Path) -> tuple[str, ...]:
    """找出完整 memory 迁移中需要集群级角色管理权的文件。"""
    blocked = []
    for filename, target in plan:
        if target != "memory":
            continue
        sql = (migrations_dir / filename).read_text(encoding="utf-8")
        if _ROLE_DDL_RE.search(sql):
            blocked.append(filename)
    return tuple(blocked)


def _preflight_official_migrations(init_db_module) -> None:
    plan, unknown = init_db_module.discover_migrations()
    if unknown:
        raise LocalIdentityInitializationError(
            "官方迁移存在未登记目标库的文件，拒绝建库：" + ", ".join(unknown)
        )
    blocked = _role_admin_migrations(plan, init_db_module.MIGRATIONS_DIR)
    if blocked:
        raise LocalIdentityInitializationError(
            "完整 memory 迁移包含集群级角色创建/修改（"
            + ", ".join(blocked)
            + "），当前最小权限操作角色不能安全执行。"
            "不会给操作角色增加 CREATEROLE；需要项目提供受限的官方角色迁移能力。"
        )


def _connect(host: str, port: int, database: str, password: str):
    import psycopg2

    return psycopg2.connect(
        host=host,
        port=port,
        dbname=database,
        user=_OPERATOR_ROLE,
        password=password,
        connect_timeout=5,
        application_name="local-acceptance-initializer",
        sslmode="disable",
    )


def _verify_operator(connection) -> int:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT current_user, session_user, inet_client_addr()::text, "
            "inet_server_addr()::text, r.rolsuper, r.rolcreatedb, "
            "r.rolcreaterole, EXISTS ("
            "SELECT 1 FROM pg_catalog.pg_roles AS granted "
            "WHERE (granted.rolsuper OR granted.rolcreaterole) "
            "AND pg_catalog.pg_has_role(r.oid, granted.oid, 'MEMBER')"
            ") "
            "FROM pg_catalog.pg_roles AS r WHERE r.rolname = current_user"
        )
        row = cursor.fetchone()
    if row is None:
        _validate_operator_row(None)
    _validate_operator_row({
        "current_user": row[0],
        "session_user": row[1],
        "client_address": row[2],
        "server_address": row[3],
        "is_superuser": bool(row[4]),
        "can_create_database": bool(row[5]),
        "can_create_roles": bool(row[6]),
        "has_privileged_membership": bool(row[7]),
    })
    return int(connection.get_dsn_parameters()["port"])


def _create_fresh_target(connection, server_port: int) -> _CreatedTarget:
    """只创建固定名称的新库，并在返回前关闭 PUBLIC 连接权限。"""
    connection.autocommit = True
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT oid FROM pg_catalog.pg_database WHERE datname = %s",
            (_DATABASE_NAME,),
        )
        if cursor.fetchone() is not None:
            raise LocalIdentityInitializationError(
                "专用验收库已存在；拒绝复用或覆盖已有数据库"
            )

        created = False
        created_oid: int | None = None
        try:
            cursor.execute(
                "CREATE DATABASE agent_local_acceptance "
                "WITH OWNER = agent_local_acceptance_ops "
                "TEMPLATE = template0 ALLOW_CONNECTIONS = false"
            )
            created = True
            cursor.execute(
                "SELECT oid::bigint FROM pg_catalog.pg_database "
                "WHERE datname = %s",
                (_DATABASE_NAME,),
            )
            oid_row = cursor.fetchone()
            if oid_row is None:
                raise LocalIdentityInitializationError("新建数据库 OID 无法确认")
            created_oid = int(oid_row[0])
            cursor.execute(
                "REVOKE CONNECT ON DATABASE agent_local_acceptance FROM PUBLIC"
            )
            cursor.execute(
                "ALTER DATABASE agent_local_acceptance ALLOW_CONNECTIONS = true"
            )
            cursor.execute(
                "SELECT d.oid::bigint, inet_server_addr()::text, "
                "current_user FROM pg_catalog.pg_database AS d "
                "WHERE d.datname = %s",
                (_DATABASE_NAME,),
            )
            row = cursor.fetchone()
            if row is None:
                raise LocalIdentityInitializationError("新建数据库未能核对身份")
            return _CreatedTarget(
                name=_DATABASE_NAME,
                oid=int(row[0]),
                server_address=str(row[1]),
                server_port=server_port,
                owner_role=str(row[2]),
            )
        except BaseException as original:
            if created:
                try:
                    _drop_created_target(
                        connection,
                        _DATABASE_NAME,
                        created_oid,
                    )
                except Exception as cleanup_error:  # noqa: BLE001
                    raise LocalIdentityInitializationError(
                        "数据库已创建，但核验或清理失败："
                        f"{type(cleanup_error).__name__}: {cleanup_error}"
                    ) from original
            raise


def _drop_created_target(connection, database_name: str, expected_oid: int | None) -> None:
    """只清理由本进程创建且 OID 仍匹配的库；发现会话时拒绝误杀。"""
    if database_name != _DATABASE_NAME or expected_oid is None:
        raise LocalIdentityInitializationError(
            "无法确认本次创建的数据库身份，拒绝自动删除"
        )
    connection.autocommit = True
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT oid::bigint FROM pg_catalog.pg_database WHERE datname = %s",
            (database_name,),
        )
        row = cursor.fetchone()
        if row is None:
            return
        actual_oid = int(row[0])
        if actual_oid != expected_oid:
            raise LocalIdentityInitializationError(
                "清理时数据库 OID 已变化，拒绝删除目标"
            )
        cursor.execute(
            "ALTER DATABASE agent_local_acceptance ALLOW_CONNECTIONS = false"
        )
        cursor.execute(
            "SELECT pid FROM pg_catalog.pg_stat_activity "
            "WHERE datname = %s AND pid <> pg_backend_pid()",
            (database_name,),
        )
        if cursor.fetchall():
            raise LocalIdentityInitializationError(
                "清理时发现其他数据库会话，已停止删除以免影响他人"
            )
        cursor.execute("DROP DATABASE agent_local_acceptance")


def _run_official_memory_migrations(connection, init_db_module) -> None:
    """复用项目正式迁移登记和执行函数，不手工执行 SQL 文件。"""
    plan, unknown = init_db_module.discover_migrations()
    if unknown:
        raise LocalIdentityInitializationError("迁移计划含未登记文件，拒绝继续")
    init_db_module.ensure_migration_tracking_table(connection)
    for filename, target in plan:
        if target != "memory":
            continue
        sql = (init_db_module.MIGRATIONS_DIR / filename).read_text(
            encoding="utf-8"
        )
        if filename in init_db_module.RUNTIME_MANAGED_MIGRATIONS:
            init_db_module.record_skipped_migration(connection, filename, sql)
            continue
        status, detail = init_db_module.apply_migration(
            connection,
            filename,
            sql,
            force=False,
        )
        if status == "error":
            raise LocalIdentityInitializationError(
                f"官方迁移 {filename} 失败：{detail}"
            )


def _verify_empty_target(connection, target: _CreatedTarget) -> None:
    """在迁移前确认连接仍指向刚建出的空库。"""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT d.oid::bigint, current_database(), current_user, "
            "inet_server_addr()::text "
            "FROM pg_catalog.pg_database AS d "
            "WHERE d.datname = current_database()"
        )
        row = cursor.fetchone()
        if row is None or (
            int(row[0]), row[1], row[2], row[3]
        ) != (
            target.oid,
            target.name,
            target.owner_role,
            target.server_address,
        ):
            raise LocalIdentityInitializationError("目标库身份与来源证明不一致")
        cursor.execute(
            "SELECT COUNT(*) FROM pg_catalog.pg_class AS c "
            "JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace "
            "WHERE n.nspname NOT IN ('pg_catalog', 'information_schema') "
            "AND n.nspname NOT LIKE 'pg_toast%' "
            "AND c.relkind IN ('r', 'p', 'v', 'm', 'S', 'f')"
        )
        if int(cursor.fetchone()[0]) != 0:
            raise LocalIdentityInitializationError("新建目标库不是空库")


async def _create_admin_async(
    *,
    target: _CreatedTarget,
    port: int,
    database_password: str,
    receipt,
    username: str,
    admin_password: str,
    real_name: str,
) -> dict[str, Any]:
    from sqlalchemy.engine import URL
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    url = URL.create(
        "postgresql+asyncpg",
        username=_OPERATOR_ROLE,
        password=database_password,
        host="127.0.0.1",
        port=port,
        database=target.name,
    )
    engine = create_async_engine(
        url,
        pool_pre_ping=True,
        echo=False,
        connect_args={
            "server_settings": {
                "application_name": "local-acceptance-identity-service"
            }
        },
    )
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as session:
            return await LocalIdentityService().create_initial_super_admin(
                session,
                receipt=receipt,
                username=username,
                password=admin_password,
                real_name=real_name,
            )
    finally:
        await engine.dispose()


def _read_port() -> int:
    raw = os.getenv(_PORT_VARIABLE, str(_DEFAULT_PORT))
    try:
        port = int(raw)
    except ValueError as exc:
        raise LocalIdentityInitializationError("本机 PostgreSQL 端口无效") from exc
    if not 1 <= port <= 65535:
        raise LocalIdentityInitializationError("本机 PostgreSQL 端口超出范围")
    return port


def main() -> int:
    if os.getenv(_ENABLE_VARIABLE) != "1":
        print(f"已关闭。仅在专用本机验收环境显式设置 {_ENABLE_VARIABLE}=1 后使用。")
        return 2
    if len(sys.argv) > 1:
        print("此命令不接受参数；口令只通过安全提示输入。")
        return 2
    if not sys.stdin.isatty():
        print("需要在本机交互终端运行。")
        return 2

    from scripts import init_db

    try:
        _preflight_official_migrations(init_db)
    except LocalIdentityInitializationError as exc:
        print(f"初始化前检查未通过：{exc}")
        return 2

    print(f"将创建全新的本机验收库：{_DATABASE_NAME}。已有同名库会拒绝处理。")
    if input(f"输入 {_DATABASE_NAME} 继续：").strip() != _DATABASE_NAME:
        print("确认内容不匹配，未连接数据库或写入数据。")
        return 2

    port = _read_port()
    database_password = getpass.getpass("本机操作角色口令：")
    if not database_password:
        print("口令不能为空。")
        return 2

    admin_connection = None
    migration_connection = None
    created: _CreatedTarget | None = None
    lock_acquired = False
    try:
        admin_connection = _connect("127.0.0.1", port, "postgres", database_password)
        _verify_operator(admin_connection)
        admin_connection.autocommit = True
        with admin_connection.cursor() as cursor:
            cursor.execute("SELECT pg_try_advisory_lock(%s, %s)", _ADVISORY_LOCK_KEYS)
            lock_acquired = bool(cursor.fetchone()[0])
        if not lock_acquired:
            raise LocalIdentityInitializationError("另一个初始化任务正在运行")

        created = _create_fresh_target(admin_connection, port)
        receipt = _issue_fresh_database_receipt(
            database_name=created.name,
            database_oid=created.oid,
            server_address=created.server_address,
            server_port=created.server_port,
            owner_role=created.owner_role,
        )

        migration_connection = _connect(
            "127.0.0.1", port, created.name, database_password
        )
        _verify_empty_target(migration_connection, created)
        _run_official_memory_migrations(migration_connection, init_db)
        migration_connection.close()
        migration_connection = None

        username = input("首个管理员账号（11 位数字或 ops_/svc_ 运维账号）：").strip()
        admin_password = getpass.getpass("首个管理员密码（8-20 位，含字母和数字）：")
        confirm_password = getpass.getpass("再次输入管理员密码：")
        if admin_password != confirm_password:
            raise LocalIdentityInitializationError("两次输入的密码不一致")
        real_name = input("管理员姓名（可留空）：").strip()
        account = asyncio.run(_create_admin_async(
            target=created,
            port=port,
            database_password=database_password,
            receipt=receipt,
            username=username,
            admin_password=admin_password,
            real_name=real_name,
        ))
        print(
            f"初始化完成：数据库 {created.name}，管理员 {account['username']}。"
        )
        return 0
    except BaseException as exc:
        if migration_connection is not None:
            migration_connection.close()
        cleanup_error = None
        if created is not None and admin_connection is not None:
            try:
                _drop_created_target(admin_connection, created.name, created.oid)
            except Exception as cleanup_exc:  # noqa: BLE001
                cleanup_error = cleanup_exc
        print(f"初始化失败：{type(exc).__name__}: {exc}")
        if cleanup_error is not None:
            print(
                "自动清理未完成："
                f"{type(cleanup_error).__name__}: {cleanup_error}。"
                "请由数据库管理员核实专用验收库；本工具不会删除 OID 不匹配或有其他会话的库。"
            )
        elif created is not None:
            print("已清理本次新建的验收库。")
        return 1
    finally:
        if migration_connection is not None:
            migration_connection.close()
        if admin_connection is not None:
            if lock_acquired:
                try:
                    with admin_connection.cursor() as cursor:
                        cursor.execute(
                            "SELECT pg_advisory_unlock(%s, %s)",
                            _ADVISORY_LOCK_KEYS,
                        )
                except Exception:  # noqa: BLE001
                    pass
            admin_connection.close()


if __name__ == "__main__":
    raise SystemExit(main())
