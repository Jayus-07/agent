"""评测 SQL 目标的固定白名单；不读取项目业务库的默认连接配置。"""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any

SQL_EVALUATION_MODE = "sql_readonly"
SQL_EVALUATION_TARGET_ID = "local-synthetic-sql-v1"
SQL_EVALUATION_DATABASE = "agent_eval_sql_sandbox"
SQL_EVALUATION_ROLE = "agent_eval_sql_reader"

ALLOWED_LOCAL_PG_HOSTS = frozenset({"localhost", "127.0.0.1", "postgres"})
ALLOWED_LOCAL_PG_PORTS = frozenset({5432})


class SqlEvaluationTargetError(ValueError):
    """SQL 实跑目标没有显式、安全配置。"""


def resolve_sql_evaluation_target(
    target_id: str | None,
    *,
    environ: Mapping[str, str] | None = None,
) -> dict[str, Any] | None:
    """仅解析固定本机合成库；绝不使用业务库默认值兜底。"""
    if target_id != SQL_EVALUATION_TARGET_ID:
        return None

    env = os.environ if environ is None else environ
    if env.get("EVAL_SQL_SANDBOX_TARGET_ID", "").strip() != SQL_EVALUATION_TARGET_ID:
        return None

    host = env.get("EVAL_SQL_SANDBOX_HOST", "").strip().lower().rstrip(".")
    try:
        port = int(env.get("EVAL_SQL_SANDBOX_PORT", ""))
    except (TypeError, ValueError):
        return None
    password = env.get("EVAL_SQL_SANDBOX_PASSWORD", "")
    business_db = env.get("BUSINESS_PGDATABASE", "agent_business").strip()
    if (
        host not in ALLOWED_LOCAL_PG_HOSTS
        or port not in ALLOWED_LOCAL_PG_PORTS
        or not password
        or business_db == SQL_EVALUATION_DATABASE
    ):
        return None

    # 数据库名和角色名固定，不可由请求参数或业务库环境变量覆盖。
    return {
        "host": host,
        "port": port,
        "dbname": SQL_EVALUATION_DATABASE,
        "user": SQL_EVALUATION_ROLE,
        "password": password,
        "connect_timeout": 5,
        "application_name": "evaluation-v2-sql-readonly",
    }


def validate_sql_evaluation_binding(
    evaluation_mode: str,
    target_id: str | None,
    *,
    environ: Mapping[str, str] | None = None,
) -> dict[str, Any] | None:
    """校验模式与目标绑定；离线规则模式仍不需要数据库。"""
    if evaluation_mode == "offline":
        if target_id is not None:
            raise SqlEvaluationTargetError("离线 SQL 校验不接受数据库目标")
        return None

    if evaluation_mode != SQL_EVALUATION_MODE:
        raise SqlEvaluationTargetError("SQL 评测方式不受支持")
    if not target_id:
        raise SqlEvaluationTargetError("SQL 实跑必须明确选择评测合成库")

    target = resolve_sql_evaluation_target(target_id, environ=environ)
    if target is None:
        raise SqlEvaluationTargetError("指定的评测合成库未配置或不在本机白名单内")
    return target
