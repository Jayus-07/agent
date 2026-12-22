"""
executor.py — 安全执行 SQL 并返回结构化结果（生产就绪 P0 加固版）

功能:
  1. 连接池：ThreadedConnectionPool 替代每次新建连接
  2. 只读账号：agent_readonly 角色替代 postgres superuser（数据库层强制只读）
  3. 连接参数：connect_timeout / keepalives / application_name
  4. 严格只读事务：先 BEGIN + SET TRANSACTION READ ONLY（双重防线）
  5. 查询超时保护：SET LOCAL statement_timeout（事务级别，干净）
  6. 参数化查询：row_security 注入的 user_id 等敏感值走 params 通道，不进 SQL 文本
  7. 列级脱敏：标记为 masked_columns 的列
  8. 结果返回 SQLResult（结构化）— 失败细分 timeout / syntax_error / permission_denied / connection

向后兼容：
  - 旧的 `execute_sql()` 保留（Markdown 字符串出口），供 `execute_sql_tool` 路径
  - 新的 `execute_sql_struct()` 返回 SQLResult，供 SQLSkill 走结构化错误语义
"""
import threading
import time
from contextlib import contextmanager
from typing import Any

import psycopg2
import psycopg2.extras
import sqlglot
from sqlglot import exp
from psycopg2 import OperationalError, ProgrammingError
from psycopg2.pool import ThreadedConnectionPool, PoolError

from backend.sql.schema_loader import schema_loader
from backend.sql.sql_result import SQLResult
from backend.shared.logger import logger

# =================================================
# 连接池（线程安全单例）
# =================================================

_pool: ThreadedConnectionPool | None = None
_pool_lock = threading.Lock()


def _get_pool() -> ThreadedConnectionPool:
    """惰性初始化连接池单例（线程安全）。

    首次调用时从 BUSINESS_DB_READONLY_CONFIG 构建池，
    后续调用复用同一池。
    """
    global _pool
    if _pool is not None:
        return _pool

    with _pool_lock:
        if _pool is not None:
            return _pool

        from backend.config import (
            BUSINESS_DB_READONLY_CONFIG as db_config,
            DB_POOL_MIN_CONN,
            DB_POOL_MAX_CONN,
            DB_CONNECT_TIMEOUT,
            DB_KEEPALIVES_IDLE,
        )

        _pool = ThreadedConnectionPool(
            minconn=DB_POOL_MIN_CONN,
            maxconn=DB_POOL_MAX_CONN,
            host=db_config["host"],
            port=db_config["port"],
            dbname=db_config["dbname"],
            user=db_config["user"],
            password=db_config["password"],
            connect_timeout=DB_CONNECT_TIMEOUT,
            keepalives=1,
            keepalives_idle=DB_KEEPALIVES_IDLE,
            keepalives_interval=10,
            keepalives_count=3,
            application_name="agent_sql_executor",
        )
        logger.info(
            f"[Executor] 连接池初始化: "
            f"min={DB_POOL_MIN_CONN} max={DB_POOL_MAX_CONN} "
            f"user={db_config['user']} db={db_config['dbname']}"
        )
        return _pool


def _close_pool() -> None:
    """关闭连接池（测试/进程退出时调用）。"""
    global _pool
    with _pool_lock:
        if _pool is not None:
            _pool.closeall()
            _pool = None
            logger.info("[Executor] 连接池已关闭")


class PoolExhaustedError(Exception):
    """连接池打满（限流语义，不再裸 500）——建议项 2026-09-21。"""


@contextmanager
def _get_conn(timeout: float = None):
    """从连接池获取一个连接，用 with 自动归还。

    使用 psycopg2.pool.ThreadedConnectionPool.getconn() / putconn()。
    归还前执行 rollback() 清理未完成的事务。

    自愈（2026-09-23 D1-1）：PG 重启/网络抖动会杀死池内连接，此前死连接
    被原样归还并在池里永久循环借出。现借出时做 closed 检查 + SELECT 1
    低成本探活（有界 3 次），坏连接 close=True 丢弃重取；归还时按健康度
    决定 close，死连接不再回流池内。
    """
    pool = _get_pool()
    conn = None
    try:
        last_err: Exception | None = None
        for _attempt in range(3):
            try:
                conn = pool.getconn()
            except PoolError as e:
                # 连接池打满：转限流语义（建议项 2026-09-21），不再裸 500
                raise PoolExhaustedError(
                    f"连接池已满（maxconn={pool.maxconn}）"
                ) from e
            if conn.closed:
                # 池内存量死连接（PG 重启残留）：丢弃重取
                pool.putconn(conn, close=True)
                conn = None
                continue
            try:
                # 探活：autocommit 下 SELECT 1，不污染事务状态
                conn.autocommit = True
                with conn.cursor() as cur:
                    cur.execute("SELECT 1")
                    cur.fetchall()
                conn.autocommit = False
                conn.set_session(readonly=True)
                last_err = None
                break
            except (OperationalError, psycopg2.InterfaceError) as e:
                last_err = e
                logger.warning("[Executor] 借出连接探活失败，丢弃重取: %s", e)
                pool.putconn(conn, close=True)
                conn = None
        if conn is None:
            raise last_err or OperationalError("连接池内无健康连接")
        yield conn
    finally:
        if conn is not None:
            broken = bool(getattr(conn, "closed", False))
            try:
                conn.rollback()
                if not broken and not conn.closed:
                    with conn.cursor() as cur:
                        cur.execute("RESET statement_timeout;")
            except Exception:
                # rollback 或 reset 失败 = 连接已坏（查询中途 PG 断开等），不再回流
                broken = True
            pool.putconn(conn, close=broken)


def _classify_pg_error(exc: Exception) -> tuple[str, str | None]:
    """把 psycopg2 异常映射为 (SQLStatus, error_type)。

    优先级：先按 psycopg2 异常类（SQLSTATE 对应），后按消息 substring。
    这条规则避免 PG 区域设置（如中文错误信息）影响分类。

    返回:
      (status, error_type)
        status: 与 SQLResult SQLStatus 取值之一
        error_type: 子分类字符串（与 StepResult.error_type 对齐）
    """
    # SQLSTATE 由 .pgcode 暴露，对应标准 5 位 SQLSTATE（不依赖 locale）
    sqlstate = getattr(exc, "pgcode", None)

    # 1. 超时（最常见）
    if sqlstate == "57014":  # query_canceled
        return "timeout", None

    # 2. 权限拒绝
    if sqlstate == "42501":  # insufficient_privilege
        return "permission_denied", "privilege"

    # 3. 资源不足（连接池满 / OOM）
    if sqlstate in ("53000", "53100", "53200", "53300"):
        return "failed", "resources"

    # 4. 语法错（解析失败 / 关键字拼错）
    if sqlstate in ("42601", "42602", "42622"):
        return "syntax_error", "syntax"

    # 5. 关系 / 列 / 函数不存在 → schema 不匹配（业务侧问题）
    if sqlstate == "42P01":  # undefined_table
        return "syntax_error", "schema_mismatch"
    if sqlstate == "42703":  # undefined_column
        return "syntax_error", "column_not_found"
    if sqlstate in ("42883", "42884"):  # undefined_function / ambiguous_function
        return "syntax_error", "function_not_found"

    # 6. SQLSTATE 不可用或非标准 → 按异常类 + substring 双兜底
    try:
        import psycopg2.errors as pgerr  # noqa: WPS433
        if isinstance(exc, pgerr.QueryCanceled):
            return "timeout", None
        if isinstance(exc, pgerr.InsufficientPrivilege):
            return "permission_denied", "privilege"
        if isinstance(exc, (pgerr.SyntaxError, pgerr.UndefinedTable, pgerr.UndefinedColumn)):
            return "syntax_error", "schema_mismatch"
    except ImportError:
        pass

    msg = str(exc).lower()
    if sqlstate == "57014" or "canceling statement due to statement timeout" in msg:
        return "timeout", None
    if "permission denied" in msg or "权限不足" in msg:
        return "permission_denied", "privilege"
    if "read-only transaction" in msg:
        return "permission_denied", "readonly_violation"
    if "does not exist" in msg or "不存在" in msg:
        return "syntax_error", "schema_mismatch"
    if "syntax error" in msg or "语法错误" in msg:
        return "syntax_error", "syntax"

    return "failed", "unknown"


# =================================================
# 主执行器
# =================================================

def _public_error_text(status: str, timeout: float) -> str:
    """把 PG 异常转成对外安全的分类文案。

    安全修复（审查 #11）：PG 报错原文可能携带 SQL 片段/字面量数据，
    只允许进日志，不得回显给调用方。
    """
    if status == "timeout":
        return f"查询超时（超过 {timeout} 秒），请简化查询条件。"
    if status == "permission_denied":
        return "安全错误：数据库权限拒绝，请检查只读角色配置。"
    if status == "syntax_error":
        return "查询执行错误：SQL 语法或对象名不正确，请调整后重试。"
    return "数据库错误：执行失败，请稍后重试或联系管理员。"


def execute_sql(
    sql: str,
    db_config: dict[str, Any] | None = None,
    params: dict[str, Any] = None,
    timeout: float = None,
) -> str:
    """
    安全执行 SQL 查询 (PostgreSQL) — 使用连接池。

    参数:
        sql:      已经过校验和行级注入的安全 SQL（含 %(name)s 占位符）
        db_config: 已废弃（v2 使用连接池，忽略此参数）
        params:   psycopg2 named params（如 {"users_id": 101}）
        timeout:  超时秒数

    返回:
        Markdown 格式的查询结果字符串
    """
    if timeout is None:
        timeout = schema_loader.query_timeout

    params = params or {}

    try:
        with _get_conn(timeout) as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                # 显式只读事务 + 超时（数据库层双重防线）
                cur.execute("BEGIN")
                cur.execute("SET TRANSACTION READ ONLY")
                cur.execute("SET LOCAL statement_timeout = %s", (int(timeout * 1000),))

                # 参数化执行
                cur.execute(sql, params)
                rows = cur.fetchall()

                columns = [desc.name for desc in cur.description] if cur.description else []
                result_dicts = [dict(r) for r in rows]
                lineage = _output_lineage(sql)
                masked_results = [_mask_row(r, columns, lineage) for r in result_dicts]

                md = _to_markdown_table(columns, masked_results)
                logger.info(f"[Executor] 查询完成: {len(rows)} 行, {len(columns)} 列")
                conn.commit()
                return md

    except PoolExhaustedError as e:
        logger.warning(f"[Executor] 连接池打满: {e}")
        return "**查询被限流**\n\n当前数据库并发过高（连接池已满），请稍后重试。"

    except OperationalError as e:
        status, _ = _classify_pg_error(e)
        # 安全修复：原文只进日志（可能含 SQL 片段/字面量），对外只回分类语义
        logger.error(f"[Executor] 数据库执行错误({status}): {e}")
        if timeout is None:
            timeout = schema_loader.query_timeout
        return _public_error_text(status, timeout)

    except ProgrammingError as e:
        status, _ = _classify_pg_error(e)
        logger.error(f"[Executor] SQL 执行错误({status}): {e}")
        if timeout is None:
            timeout = schema_loader.query_timeout
        return _public_error_text(status, timeout)

    except Exception as e:
        logger.error(f"[Executor] SQL 执行失败: {e}")
        if timeout is None:
            timeout = schema_loader.query_timeout
        return _public_error_text("failed", timeout)


# =================================================
# 结构化执行（A 段新增：让 SQLSkill 拿到精确错误语义）
# =================================================

def execute_sql_struct(
    sql: str,
    db_config: dict[str, Any] | None = None,
    params: dict[str, Any] = None,
    timeout: float = None,
) -> SQLResult:
    """执行 SQL 并返回 SQLResult（v2：使用连接池）。

    与 execute_sql 的差异：
      - 返回 SQLResult 而非 Markdown 字符串
      - status 精确分类: success / no_data / timeout / syntax_error / permission_denied / failed
    """
    if timeout is None:
        timeout = schema_loader.query_timeout
    params = params or {}
    t0 = time.monotonic()

    try:
        with _get_conn(timeout) as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("BEGIN")
                cur.execute("SET TRANSACTION READ ONLY")
                cur.execute("SET LOCAL statement_timeout = %s", (int(timeout * 1000),))

                cur.execute(sql, params)
                rows = cur.fetchall()
                columns = [desc.name for desc in cur.description] if cur.description else []
                result_dicts = [dict(r) for r in rows]
                lineage = _output_lineage(sql)
                masked = [_mask_row(r, columns, lineage) for r in result_dicts]

                conn.commit()
                elapsed = time.monotonic() - t0
                logger.info(f"[Executor:struct] 查询完成: {len(rows)} 行, {len(columns)} 列")
                return SQLResult.success(masked, columns, sql=sql, elapsed=elapsed)

    except PoolExhaustedError as e:
        elapsed = time.monotonic() - t0
        logger.warning(f"[Executor:struct] 连接池打满: {e}")
        # status 沿用既有 Literal（"failed"），限流语义由 error_type + 文案表达
        return SQLResult.failed(
            status="failed",
            error="当前数据库并发过高（连接池已满），请稍后重试",
            error_type="rate_limited",
            sql=sql,
            elapsed=elapsed,
        )

    except (OperationalError, ProgrammingError) as e:
        status, error_type = _classify_pg_error(e)
        elapsed = time.monotonic() - t0
        if isinstance(e, OperationalError) and status == "failed":
            error_type = "connection"
        # 安全修复：PG 原文只进日志；SQLResult.error 会经 step_results 透出
        # 到 Reporter/前端，只回分类语义
        logger.warning(f"[Executor:struct] 失败 status={status} type={error_type}: {e}")
        return SQLResult.failed(
            status=status,
            error=_struct_error_text(status, timeout),
            error_type=error_type,
            sql=sql,
            elapsed=elapsed,
        )

    except Exception as e:
        elapsed = time.monotonic() - t0
        logger.error(f"[Executor:struct] 兜底异常: {e}")
        return SQLResult.failed(
            status="failed",
            error=_struct_error_text("failed", timeout),
            error_type="unknown",
            sql=sql,
            elapsed=elapsed,
        )


def execute_eval_sql_struct(
    sql: str,
    *,
    target_id: str,
    params: dict[str, Any] | None = None,
    timeout: float = None,
    connector=None,
) -> SQLResult:
    """用固定评测目标单次只读连接；缺少显式绑定时绝不碰业务连接池。"""
    from backend.evaluation_v2.sql_targets import (
        SQL_EVALUATION_DATABASE,
        SQL_EVALUATION_ROLE,
        resolve_sql_evaluation_target,
    )

    db_config = resolve_sql_evaluation_target(target_id)
    if db_config is None:
        raise ValueError("SQL 评测合成库未显式绑定或未配置，拒绝执行")
    if timeout is None:
        timeout = schema_loader.query_timeout
    params = params or {}
    if connector is None:
        connector = psycopg2.connect
    t0 = time.monotonic()
    conn = None
    try:
        conn = connector(**db_config)
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("BEGIN")
            cur.execute("SET TRANSACTION READ ONLY")
            cur.execute("SET LOCAL statement_timeout = %s", (int(timeout * 1000),))
            _verify_eval_sql_sandbox(cur, SQL_EVALUATION_DATABASE, SQL_EVALUATION_ROLE)
            cur.execute(sql, params)
            rows = cur.fetchall()
            columns = [desc.name for desc in cur.description] if cur.description else []
            result_dicts = [dict(row) for row in rows]
            lineage = _output_lineage(sql)
            masked = [_mask_row(row, columns, lineage) for row in result_dicts]
            conn.commit()
            elapsed = time.monotonic() - t0
            logger.info("[Executor:eval-sql] 合成库只读查询完成: %s 行", len(rows))
            return SQLResult.success(masked, columns, sql=sql, elapsed=elapsed)
    except (OperationalError, ProgrammingError) as exc:
        status, error_type = _classify_pg_error(exc)
        if isinstance(exc, OperationalError) and status == "failed":
            error_type = "connection"
        elapsed = time.monotonic() - t0
        logger.warning("[Executor:eval-sql] 失败 status=%s type=%s", status, error_type)
        return SQLResult.failed(
            status=status, error=_struct_error_text(status, timeout),
            error_type=error_type, sql=sql, elapsed=elapsed,
        )
    except Exception as exc:
        elapsed = time.monotonic() - t0
        logger.error("[Executor:eval-sql] 失败 type=%s", type(exc).__name__)
        return SQLResult.failed(
            status="failed", error=_struct_error_text("failed", timeout),
            error_type="unknown", sql=sql, elapsed=elapsed,
        )
    finally:
        if conn is not None:
            try:
                conn.rollback()
            except Exception:
                pass
            conn.close()


def _verify_eval_sql_sandbox(cur, database_name: str, role_name: str) -> None:
    """每次实跑核对固定库、专用无继承角色和仅一张只读夹具表。"""
    cur.execute(
        "SELECT current_database() AS database_name, current_user AS role_name, "
        "r.rolsuper AS is_superuser, r.rolcreatedb AS can_createdb, "
        "r.rolcreaterole AS can_createrole, r.rolcanlogin AS can_login, "
        "r.rolinherit AS inherits, r.rolreplication AS can_replicate, "
        "r.rolbypassrls AS can_bypass_rls, "
        "EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.member = r.oid) AS has_membership, "
        "has_database_privilege(current_user, current_database(), 'CREATE') AS db_create, "
        "has_database_privilege(current_user, current_database(), 'TEMPORARY') AS db_temp, "
        "has_schema_privilege(current_user, 'product', 'USAGE') AS product_usage, "
        "has_schema_privilege(current_user, 'product', 'CREATE') AS product_create, "
        "has_schema_privilege(current_user, 'public', 'USAGE') AS public_usage, "
        "has_schema_privilege(current_user, 'public', 'CREATE') AS public_create, "
        "has_table_privilege(current_user, 'product.products', 'SELECT') AS table_select, "
        "has_table_privilege(current_user, 'product.products', 'INSERT') AS table_insert, "
        "has_table_privilege(current_user, 'product.products', 'UPDATE') AS table_update, "
        "has_table_privilege(current_user, 'product.products', 'DELETE') AS table_delete, "
        "has_table_privilege(current_user, 'product.products', 'TRUNCATE') AS table_truncate, "
        "COALESCE((SELECT array_agg(n.nspname || '.' || c.relname ORDER BY n.nspname, c.relname) "
        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S') "
        "AND n.nspname NOT IN ('pg_catalog', 'information_schema') "
        "AND n.nspname !~ '^pg_toast'), ARRAY[]::text[]) AS relations, "
        "COALESCE((SELECT array_agg(nspname ORDER BY nspname) FROM pg_namespace "
        "WHERE nspname NOT IN ('pg_catalog', 'information_schema') "
        "AND nspname !~ '^pg_toast' AND nspname !~ '^pg_temp_'), ARRAY[]::text[]) AS schemas "
        "FROM pg_roles r WHERE r.rolname = current_user"
    )
    row = cur.fetchone()
    if row is None:
        raise ValueError("评测数据库缺少只读角色")
    actual = dict(row)
    expected = {
        "database_name": database_name,
        "role_name": role_name,
        "is_superuser": False,
        "can_createdb": False,
        "can_createrole": False,
        "can_login": True,
        "inherits": False,
        "can_replicate": False,
        "can_bypass_rls": False,
        "has_membership": False,
        "db_create": False,
        "db_temp": False,
        "product_usage": True,
        "product_create": False,
        "public_usage": False,
        "public_create": False,
        "table_select": True,
        "table_insert": False,
        "table_update": False,
        "table_delete": False,
        "table_truncate": False,
        "relations": ["product.products"],
        "schemas": ["product", "public"],
    }
    if actual != expected:
        raise ValueError("SQL 评测库结构或只读角色权限与固定合成库不一致")


# =================================================
# 列级脱敏
# =================================================

def _struct_error_text(status: str, timeout: float) -> str:
    """execute_sql_struct 的对外安全文案（原文只进日志）。"""
    if timeout is None:
        timeout = schema_loader.query_timeout
    return _public_error_text(status, timeout)


def _output_lineage(sql: str) -> dict[str, set[str]]:
    """输出列名 → 源列引用集合 的映射（用于别名脱敏，审查 #10）。

    `SELECT name AS n` 的结果列名是 n，按结果列名匹配 masked_columns
    会漏脱敏。这里解析 AST 把 n → 源列引用 映射出来，_mask_row 据此回溯源列。

    **表限定优先（2026-10-08 修复）**：源列尽量解析成 `schema.table.column`
    形态（FROM/JOIN 表名或别名的映射；单表作用域下裸列也能限定），只有解析
    不出表（CTE/多表歧义/别名未知）时才落回裸列名。旧实现只产出裸列名，
    配合 _mask_row 的后缀匹配会把**任何**叫 name 的列一并脱敏——
    实测 `inventory.warehouses.name`、`product.categories.name` 被误打码成
    「演***」，演示与核对都受影响。解析失败返回空 dict（退化为按结果列名
    匹配，不阻塞查询）。
    """
    try:
        stmt = sqlglot.parse_one(sql, read="postgres")
    except Exception:
        return {}

    # 表别名/表名 → 限定表名；以及当前作用域内出现的表
    alias_to_table: dict[str, str] = {}
    tables_in_scope: set[str] = set()
    for table in stmt.find_all(exp.Table):
        table_name = (table.name or "").lower()
        if not table_name:
            continue
        schema_name = (table.db or "").lower()
        qualified = f"{schema_name}.{table_name}" if schema_name else table_name
        tables_in_scope.add(qualified)
        alias_to_table[(table.alias or "").lower() or table_name] = qualified

    mapping: dict[str, set[str]] = {}
    for proj in stmt.expressions:
        out_name = (getattr(proj, "alias", "") or proj.output_name or "")
        if not out_name:
            continue
        refs: set[str] = set()
        for column in proj.find_all(exp.Column):
            column_name = column.name.lower()
            owner = (column.table or "").lower()
            if owner:
                target = alias_to_table.get(owner)
                refs.add(f"{target}.{column_name}" if target else column_name)
            elif len(tables_in_scope) == 1:
                # 单表作用域：裸列可安全限定（保住 fail-closed 的脱敏覆盖）
                refs.add(f"{next(iter(tables_in_scope))}.{column_name}")
            else:
                refs.add(column_name)
        if refs:
            mapping[out_name.lower()] = refs
    return mapping


def _apply_mask(value: str, prefix_len: int, suffix_len: int) -> str:
    """按 (prefix, suffix) 配置对字符串打码。

    P1-11 修复：suffix_len=0 时 value[-0:] 会返回整个字符串，
    导致脱敏结果泄露原文（"张***张三丰"），必须显式跳过后缀拼接
    """
    if len(value) <= prefix_len + suffix_len + 1:
        return "*" * min(len(value), 5)
    masked = value[:prefix_len] + "***"
    if suffix_len > 0:
        masked += value[-suffix_len:]
    return masked


def _mask_config_for(column_key: str, refs: set[str]) -> tuple | None:
    """解析某个结果列该用哪条脱敏配置（表限定优先、裸名兜底）。

    masked_columns 的键是 schema-qualified（`customer.customers.name`）：
      1. lineage 解析出源表 → **只认 qualified 精确键**——这样
         `inventory.warehouses.name` / `product.categories.name` 不会被
         `customer.customers.name` 的后缀匹配误伤；
      2. 解析不出源表（表达式 / 多表歧义 / AST 解析失败）→ 退回裸列名匹配
         （fail-closed：宁可多脱敏，不可漏脱敏）。
    """
    masked_columns = schema_loader.masked_columns
    qualified_refs = {ref for ref in refs if "." in ref}
    if qualified_refs:
        for ref in sorted(qualified_refs):
            if ref in masked_columns:
                return masked_columns[ref]
        return None

    candidates = {column_key.lower()} | {ref.lower() for ref in refs}
    for key in sorted(candidates):
        for mask_key, config in masked_columns.items():
            if mask_key == key or ("." not in key and mask_key.endswith(f".{key}")):
                return config
    return None


def _mask_value(value: Any, column_key: str) -> Any:
    """对单值执行脱敏（无 lineage 的旧路径：按裸列名匹配）"""
    if value is None:
        return value
    if not isinstance(value, str):
        return value

    mask_config = _mask_config_for(column_key, set())

    if not mask_config:
        return value

    return _apply_mask(value, mask_config[0], mask_config[1])


def _mask_row(row: dict, column_names: list, lineage: dict | None = None) -> dict:
    """对一行数据执行列级脱敏。

    结果列名与源列引用（lineage 解析出的别名/限定名映射）都参与匹配：
    `SELECT name AS n` 时结果列名 n 不在 masked_columns 里，但源列在 →
    仍按源列判定；表限定优先的匹配规则见 _mask_config_for。
    """
    masked = {}
    for col, val in row.items():
        refs = (lineage or {}).get(col.lower(), set())
        config = _mask_config_for(col, set(refs))
        if config and isinstance(val, str):
            masked[col] = _apply_mask(val, config[0], config[1])
        else:
            masked[col] = val
    return masked


# =================================================
# Markdown 格式化
# =================================================

def _to_markdown_table(columns: list, rows: list) -> str:
    """将查询结果格式化为 Markdown 表格"""
    if not rows:
        return "(无结果)"

    header = "| " + " | " .join(columns) + " |"
    sep = "| " + " | " .join("---" for _ in columns) + " |"

    data_lines = []
    for row in rows:
        vals = [str(row.get(c, "")) for c in columns]
        data_lines.append("| " + " | " .join(vals) + " |")

    return "\n".join([header, sep] + data_lines)
