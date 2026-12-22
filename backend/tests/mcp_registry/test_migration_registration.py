"""MCP 治理迁移必须登记到其既有权威数据分区。"""

from pathlib import Path

from scripts.init_db import MIGRATION_TARGETS, discover_migrations

_MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "sql" / "migrations"


def test_mcp_governance_migrations_are_registered_to_their_base_tables():
    _, unregistered = discover_migrations()

    assert unregistered == []
    assert MIGRATION_TARGETS["157_mcp_user_confirmation_records.sql"] == "business"
    assert MIGRATION_TARGETS["158_mcp_oauth_on_behalf_of.sql"] == "memory"
    assert MIGRATION_TARGETS["160_mcp_local_oauth_authorization_server.sql"] == "memory"


def test_approval_ledger_upgrade_does_not_rewrite_the_legacy_migration():
    legacy = (_MIGRATIONS_DIR / "007_tool_approval.sql").read_text(
        encoding="utf-8",
    )
    upgrade = (_MIGRATIONS_DIR / "157_mcp_user_confirmation_records.sql").read_text(
        encoding="utf-8",
    )

    assert "kind TEXT" not in legacy
    assert "expires_at" not in legacy
    assert "idx_tool_approval_kind_status" not in legacy
    assert "ADD COLUMN IF NOT EXISTS kind" in upgrade
    assert "ADD COLUMN IF NOT EXISTS expires_at" in upgrade
    assert "idx_tool_approval_kind_status" in upgrade
