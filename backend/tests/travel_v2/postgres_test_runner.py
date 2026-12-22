from __future__ import annotations

import os
from collections.abc import Mapping, Sequence

from backend.config.database import MEMORY_DB_CONFIG

_TEST_NODE_IDS = (
    "backend/tests/travel_v2/test_trip_ai_edit_postgres.py::"
    "test_ordinary_ai_edit_draft_is_durable_without_writing_formal_revision",
    "backend/tests/travel_v2/test_trip_ai_edit_postgres.py::"
    "test_pending_confirmation_concurrent_confirm_commits_one_revision",
    "backend/tests/travel_v2/test_trip_ai_edit_postgres.py::"
    "test_pending_confirmation_confirm_cancel_race_has_one_winner",
    "backend/tests/travel_v2/test_trip_ai_edit_postgres.py::"
    "test_pending_confirmation_transaction_rolls_back_trip_revision_and_ledgers",
)


def validate_runner_environment(
    env: Mapping[str, str],
    memory_db_config: Mapping[str, object],
) -> None:
    """只接受由隔离运行器准备的随机数据库和 loopback 连接。"""
    if env.get("TRAVEL_V2_TEST_POSTGRES_RUNNER") != "1":
        raise RuntimeError("isolated PostgreSQL runner opt-in is required")
    if env.get("TRAVEL_V2_TEST_POSTGRES") != "1":
        raise RuntimeError("isolated PostgreSQL test opt-in is required")

    instance_id = env.get("TRAVEL_V2_TEST_INSTANCE", "")
    if len(instance_id) != 12 or any(
        char not in "0123456789abcdef" for char in instance_id
    ):
        raise RuntimeError("a generated isolation instance ID is required")

    expected_name = f"travel_v2_test_{instance_id}"
    if env.get("TRAVEL_V2_TEST_DB_NAME") != expected_name:
        raise RuntimeError("runner database must match its isolation instance")
    if env.get("TRAVEL_V2_TEST_DB_USER") != expected_name:
        raise RuntimeError("runner user must match its isolation instance")
    if env.get("MEMORY_PGDATABASE") != expected_name:
        raise RuntimeError("configured database must be instance-specific")
    if env.get("PGUSER") != expected_name:
        raise RuntimeError("configured user must be instance-specific")

    if env.get("PGHOST") != "127.0.0.1":
        raise RuntimeError("runner PostgreSQL host must be loopback")
    expected_port = env.get("TRAVEL_V2_TEST_PORT", "")
    if not expected_port.isdigit() or not 1024 <= int(expected_port) <= 65535:
        raise RuntimeError("runner requires an explicit ephemeral loopback port")
    if env.get("PGPORT") != expected_port:
        raise RuntimeError("PostgreSQL port must match the runner instance")

    password = str(memory_db_config.get("password", ""))
    if len(password) < 32 or env.get("PGPASSWORD") != password:
        raise RuntimeError("runner requires its temporary instance credential")
    if (
        memory_db_config.get("host") != "127.0.0.1"
        or memory_db_config.get("port") != int(expected_port)
        or memory_db_config.get("dbname") != expected_name
        or memory_db_config.get("user") != expected_name
    ):
        raise RuntimeError("loaded database configuration is outside this instance")


def main(argv: Sequence[str] | None = None) -> int:
    """验证运行环境后，只执行已批准的四条 PostgreSQL 生命周期用例。"""
    del argv  # 测试选择固定在本文件，不能通过参数扩大数据库写入范围。
    validate_runner_environment(os.environ, MEMORY_DB_CONFIG)

    import pytest

    result = pytest.main(
        [
            "-q",
            "-p",
            "no:cacheprovider",
            "--confcutdir=backend/tests/travel_v2",
            *_TEST_NODE_IDS,
        ]
    )
    return int(result)


if __name__ == "__main__":
    raise SystemExit(main())
