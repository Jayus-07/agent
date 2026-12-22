"""验证 MCP 数据库 E2E 不会误连本地共享测试库。"""

from __future__ import annotations

import pytest

from backend.config import database
from backend.tests import test_mcp_dynamic_e2e as mcp_e2e
from backend.tests.mcp_registry import test_persistent_state as mcp_persistence


def _configure_databases(monkeypatch, memory_name, business_name, host="127.0.0.1"):
    monkeypatch.setattr(
        database,
        "MEMORY_DB_CONFIG",
        {"dbname": memory_name, "host": host, "port": 15433},
    )
    monkeypatch.setattr(
        database,
        "BUSINESS_DB_CONFIG",
        {"dbname": business_name, "host": host, "port": 15433},
    )
    monkeypatch.setenv("MCP_E2E_TEST_PGDATABASE", memory_name)
    monkeypatch.setenv("MCP_E2E_TEST_BUSINESS_PGDATABASE", business_name)


def test_local_e2e_requires_unique_database_names(monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    _configure_databases(
        monkeypatch,
        "mcp_e2e_0123456789ab_memory_test",
        "mcp_e2e_0123456789ab_business_test",
    )

    mcp_e2e._assert_isolated_test_databases()


@pytest.mark.parametrize(
    ("memory_name", "business_name"),
    [
        ("agent_memory_test", "agent_business_test"),
        ("agent_memory", "mcp_e2e_0123456789ab_business_test"),
    ],
)
def test_local_e2e_rejects_fixed_or_shared_database_names(
    monkeypatch, memory_name, business_name
):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    _configure_databases(monkeypatch, memory_name, business_name)

    with pytest.raises(RuntimeError, match="MCP E2E 拒绝"):
        mcp_e2e._assert_isolated_test_databases()


def test_github_actions_accepts_job_scoped_fixed_test_databases(monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    _configure_databases(
        monkeypatch, "agent_memory_test", "agent_business_test", host="localhost"
    )

    mcp_e2e._assert_isolated_test_databases()


def test_e2e_rejects_remote_database_host_even_with_safe_names(monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    _configure_databases(
        monkeypatch,
        "mcp_e2e_0123456789ab_memory_test",
        "mcp_e2e_0123456789ab_business_test",
        host="postgres",
    )

    with pytest.raises(RuntimeError, match="本机隔离 PostgreSQL"):
        mcp_e2e._assert_isolated_test_databases()


def test_mcp_persistence_accepts_unique_local_test_databases(monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    _configure_databases(
        monkeypatch,
        "mcp_e2e_0123456789ab_memory_test",
        "mcp_e2e_0123456789ab_business_test",
    )

    mcp_persistence._require_local_test_databases()


def test_mcp_persistence_rejects_fixed_local_test_databases(monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    _configure_databases(monkeypatch, "agent_memory_test", "agent_business_test")

    with pytest.raises(RuntimeError, match="MCP E2E 拒绝"):
        mcp_persistence._require_local_test_databases()
