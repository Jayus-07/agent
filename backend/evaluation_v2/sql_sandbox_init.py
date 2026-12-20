"""一次性创建本机 SQL 评测合成库；默认只预览，不连数据库。"""

from __future__ import annotations

import argparse
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Callable

from backend.evaluation_v2.sql_targets import (
    ALLOWED_LOCAL_PG_HOSTS,
    ALLOWED_LOCAL_PG_PORTS,
    SQL_EVALUATION_DATABASE,
    SQL_EVALUATION_ROLE,
)

_ADVISORY_LOCK_KEY = 721304116


class SandboxInitializationError(ValueError):
    """初始化目标不符合本机专用合成库规则。"""


@dataclass(frozen=True)
class InitSettings:
    host: str
    port: int
    admin_user: str
    admin_password: str = field(repr=False)
    reader_password: str = field(repr=False)

    def admin_config(self, dbname: str = "postgres") -> dict[str, Any]:
        return {
            "host": self.host,
            "port": self.port,
            "dbname": dbname,
            "user": self.admin_user,
            "password": self.admin_password,
            "connect_timeout": 5,
            "application_name": "evaluation-sql-sandbox-init",
        }


def preview_plan() -> dict[str, Any]:
    """返回不含秘密的固定预览；不会读取环境变量或连接数据库。"""
    return {
        "executed": False,
        "target_database": SQL_EVALUATION_DATABASE,
        "reader_role": SQL_EVALUATION_ROLE,
        "host_policy": sorted(ALLOWED_LOCAL_PG_HOSTS),
        "port_policy": sorted(ALLOWED_LOCAL_PG_PORTS),
        "objects": ["product.products（3 条合成商品）"],
        "migrations": "不运行全平台迁移",
        "next_step": "只有明确执行 --execute 才会检查本机环境并创建；已存在目标一律拒绝。",
    }


def settings_from_environment(environ: Mapping[str, str]) -> InitSettings:
    """仅接受本机地址、固定数据库/角色名和执行所需账号。"""
    host = environ.get("EVAL_SQL_SANDBOX_HOST", "").strip().lower().rstrip(".")
    try:
        port = int(environ.get("EVAL_SQL_SANDBOX_PORT", ""))
    except (TypeError, ValueError) as exc:
        raise SandboxInitializationError("必须明确设置本机评测 PostgreSQL 端口 5432") from exc
    admin_user = environ.get("PGUSER", "").strip()
    admin_password = environ.get("PGPASSWORD", "")
    reader_password = environ.get("EVAL_SQL_SANDBOX_PASSWORD", "")
    business_db = environ.get("BUSINESS_PGDATABASE", "agent_business").strip()
    if host not in ALLOWED_LOCAL_PG_HOSTS or port not in ALLOWED_LOCAL_PG_PORTS:
        raise SandboxInitializationError("只允许白名单本机 PostgreSQL 地址和端口")
    if business_db == SQL_EVALUATION_DATABASE:
        raise SandboxInitializationError("评测库名称与业务数据库配置冲突")
    if not admin_user or not admin_password or not reader_password:
        raise SandboxInitializationError("执行前必须配置本机运维账号和专用只读账号口令")
    return InitSettings(host, port, admin_user, admin_password, reader_password)


def initialize_eval_sql_sandbox(
    *,
    execute: bool = False,
    environ: Mapping[str, str] | None = None,
    connector: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """默认预览；仅 --execute 会连接并创建固定的合成目标。"""
    if not execute:
        return preview_plan()

    env = os.environ if environ is None else environ
    settings = settings_from_environment(env)
    if connector is None:
        import psycopg2

        connector = psycopg2.connect
    from psycopg2 import sql

    identifier = sql.Identifier
    admin_conn = None
    fixture_conn = None
    role_created = False
    database_created = False
    lock_acquired = False
    try:
        admin_conn = connector(**settings.admin_config())
        admin_conn.autocommit = True
        with admin_conn.cursor() as cur:
            cur.execute("SELECT pg_try_advisory_lock(%s)", (_ADVISORY_LOCK_KEY,))
            lock_row = cur.fetchone()
            if lock_row is None or not lock_row[0]:
                raise SandboxInitializationError("另一个初始化进程正在运行，拒绝并发创建")
            lock_acquired = True
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (SQL_EVALUATION_DATABASE,))
            if cur.fetchone() is not None:
                raise SandboxInitializationError("目标评测数据库已存在，拒绝覆盖或重复初始化")
            cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (SQL_EVALUATION_ROLE,))
            if cur.fetchone() is not None:
                raise SandboxInitializationError("专用只读角色已存在，拒绝复用或提升")

            role_sql = sql.SQL(
                "CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB "
                "NOCREATEROLE NOINHERIT NOREPLICATION"
            ).format(identifier(SQL_EVALUATION_ROLE), sql.Literal(settings.reader_password))
            cur.execute(role_sql)
            role_created = True
            cur.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(identifier(SQL_EVALUATION_DATABASE)))
            database_created = True
            cur.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(identifier(SQL_EVALUATION_DATABASE)))
            cur.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                identifier(SQL_EVALUATION_DATABASE), identifier(SQL_EVALUATION_ROLE),
            ))

        fixture_config = settings.admin_config(SQL_EVALUATION_DATABASE)
        fixture_conn = connector(**fixture_config)
        fixture_conn.autocommit = False
        with fixture_conn.cursor() as cur:
            cur.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")
            cur.execute("CREATE SCHEMA product")
            cur.execute(
                "CREATE TABLE product.products ("
                "id integer PRIMARY KEY, sku varchar(40) UNIQUE NOT NULL, "
                "product_name varchar(160) NOT NULL, category_id integer, "
                "brand varchar(80), cost_price numeric(12, 2), "
                "sale_price numeric(12, 2), status varchar(16) NOT NULL, "
                "created_at timestamp NOT NULL)"
            )
            cur.execute(
                "INSERT INTO product.products "
                "(id, sku, product_name, category_id, brand, cost_price, sale_price, status, created_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s), "
                "(%s, %s, %s, %s, %s, %s, %s, %s, %s), "
                "(%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    1, "EVAL-SKU-001", "合成旅行背包", 1, "验收品牌", 80, 129, "active", "2026-01-01 00:00:00",
                    2, "EVAL-SKU-002", "合成桌面灯", 2, "验收品牌", 45, 89, "active", "2026-01-02 00:00:00",
                    3, "EVAL-SKU-003", "下架合成水杯", 3, "验收品牌", 20, 39, "inactive", "2026-01-03 00:00:00",
                ),
            )
            cur.execute("GRANT USAGE ON SCHEMA product TO agent_eval_sql_reader")
            cur.execute("GRANT SELECT ON TABLE product.products TO agent_eval_sql_reader")
        fixture_conn.commit()
        return {
            "executed": True,
            "target_database": SQL_EVALUATION_DATABASE,
            "reader_role": SQL_EVALUATION_ROLE,
            "objects": ["product.products（3 条合成商品）"],
            "migrations": "不运行全平台迁移",
        }
    except Exception:
        if fixture_conn is not None:
            try:
                fixture_conn.rollback()
            except Exception:
                pass
            try:
                fixture_conn.close()
            except Exception:
                pass
            fixture_conn = None
        if database_created or role_created:
            cleanup = connector(**settings.admin_config())
            cleanup.autocommit = True
            try:
                with cleanup.cursor() as cur:
                    if database_created:
                        cur.execute(sql.SQL("DROP DATABASE {}").format(identifier(SQL_EVALUATION_DATABASE)))
                    if role_created:
                        cur.execute(sql.SQL("DROP ROLE {}").format(identifier(SQL_EVALUATION_ROLE)))
            finally:
                cleanup.close()
        raise
    finally:
        if fixture_conn is not None:
            fixture_conn.close()
        if admin_conn is not None:
            if lock_acquired:
                try:
                    with admin_conn.cursor() as cur:
                        cur.execute("SELECT pg_advisory_unlock(%s)", (_ADVISORY_LOCK_KEY,))
                except Exception:
                    pass
            admin_conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="创建一次性本机 SQL 评测合成库")
    parser.add_argument("--execute", action="store_true", help="明确执行创建；默认只显示预览")
    args = parser.parse_args(argv)
    try:
        result = initialize_eval_sql_sandbox(execute=args.execute)
    except SandboxInitializationError as exc:
        print(f"拒绝初始化：{exc}")
        return 2
    except Exception:
        print("初始化失败；已尝试回滚本次创建的合成库和只读角色。请只核对这两个固定目标。")
        return 2
    for key, value in result.items():
        print(f"{key}: {value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
