"""MCP 业务域只读工具的授权、输出和目录契约。"""
from types import SimpleNamespace

import pytest

from mcp_servers.manager import MCPToolError
from mcp_servers.servers.rag import RAGMCPServer
from mcp_servers.servers.sql import SQLMCPServer


def test_knowledge_base_catalog_filters_scope_and_paginates(monkeypatch):
    from mcp_servers.servers import rag

    monkeypatch.setattr(
        rag, "_tool_authorization",
        lambda: SimpleNamespace(kb_scope=frozenset({"kb-visible"})),
    )
    monkeypatch.setattr(
        "backend.rag.knowledge_base_store.list_knowledge_bases",
        lambda: [
            {"kb_id": "kb-visible", "name": "Visible", "owner_depts": ["secret"]},
            {"kb_id": "kb-hidden", "name": "Hidden", "owner_depts": ["other"]},
        ],
    )

    result = RAGMCPServer().call_tool(
        "list_knowledge_bases", {"page": 1, "page_size": 1},
    )

    assert result["total"] == 1
    assert result["knowledge_bases"] == [{
        "kb_id": "kb-visible", "name": "Visible", "domain": None,
        "audience": None, "deprecated": None, "read_only": None,
        "alias_for": None, "active": None, "version": None,
    }]
    assert "owner_depts" not in str(result)


def test_knowledge_base_catalog_fails_closed_when_registry_unavailable(monkeypatch):
    from mcp_servers.servers import rag

    monkeypatch.setattr(
        rag, "_tool_authorization",
        lambda: SimpleNamespace(kb_scope=frozenset({"kb-visible"})),
    )

    def unavailable():
        raise RuntimeError("private database path")

    monkeypatch.setattr(
        "backend.rag.knowledge_base_store.list_knowledge_bases", unavailable,
    )

    with pytest.raises(MCPToolError) as error:
        RAGMCPServer().call_tool("list_knowledge_bases", {})
    assert error.value.code == "service_unavailable"
    assert "private database path" not in str(error.value)


def test_document_source_search_filters_rows_and_bounds_snippets(monkeypatch):
    from mcp_servers.servers import rag

    principal = SimpleNamespace(
        subject_type="employee", department="", permissions=(),
        roles=("viewer",), tenant_id="tenant-a",
    )

    class FakeAuthorization:
        def __init__(self):
            self.kb_scope = frozenset({"kb-visible"})
            self.principal = principal

        @staticmethod
        def can_search_kb(kb_id):
            return kb_id == "kb-visible"

        @staticmethod
        def can_read_row(row):
            return row.get("tenant_id") == "tenant-a" and row.get("permission_scope") == "general"

    docs = [
        SimpleNamespace(
            page_content="x" * 1500,
            metadata={
                "doc_id": "doc-a", "file_name": "C:/private/guide.md",
                "kb_id": "kb-visible", "tenant_id": "tenant-a",
                "permission_scope": "general", "score": 0.2,
                "file_path": "C:/private/guide.md",
            },
        ),
        SimpleNamespace(
            page_content="must not leak",
            metadata={
                "doc_id": "doc-b", "file_name": "C:/private/private.md",
                "kb_id": "kb-visible", "tenant_id": "tenant-b",
                "permission_scope": "general",
            },
        ),
        SimpleNamespace(
            page_content="duplicate chunk",
            metadata={
                "doc_id": "doc-a", "file_name": "guide.md",
                "kb_id": "kb-visible", "tenant_id": "tenant-a",
                "permission_scope": "general",
            },
        ),
    ]
    seen = {}

    class FakePipeline:
        @staticmethod
        def retrieve_documents(**kwargs):
            seen.update(kwargs)
            return docs

    monkeypatch.setattr(rag, "_tool_authorization", lambda: FakeAuthorization())
    monkeypatch.setattr(
        "backend.tools.rag._get_rag_pipeline", lambda: FakePipeline(),
    )

    result = RAGMCPServer().call_tool(
        "search_document_sources",
        {"question": "policy evidence", "kb_id": "kb-visible", "top_k": 5},
    )

    assert seen["tenant_id"] == "tenant-a"
    assert result["count"] == 1
    assert result["sources"][0]["doc_id"] == "doc-a"
    assert result["sources"][0]["file_name"] == "guide.md"
    assert len(result["sources"][0]["untrusted_snippet"]) == 1200
    assert result["sources"][0]["truncated"] is True
    assert "file_path" not in str(result)
    assert "must not leak" not in str(result)


def test_document_source_search_rejects_out_of_scope_kb(monkeypatch):
    from mcp_servers.servers import rag

    class FakeAuthorization:
        principal = SimpleNamespace()
        kb_scope = frozenset({"kb-visible"})

        @staticmethod
        def can_search_kb(_kb_id):
            return False

    monkeypatch.setattr(rag, "_tool_authorization", lambda: FakeAuthorization())

    with pytest.raises(MCPToolError) as error:
        RAGMCPServer().call_tool(
            "search_document_sources", {"question": "q", "kb_id": "kb-hidden"},
        )
    assert error.value.code == "permission_denied"


def test_sql_describe_table_uses_authorized_tables_and_safe_columns(monkeypatch):
    from mcp_servers.servers import sql

    monkeypatch.setattr(
        sql, "_authorized_sql_scope", lambda: (object(), {"order.orders"}),
    )
    monkeypatch.setattr(
        sql.schema_loader, "get_browse_columns",
        lambda _name: {"id": "Order ID"},
    )
    monkeypatch.setattr(
        sql.schema_loader, "get_table_description", lambda _name: "Orders",
    )

    result = SQLMCPServer().call_tool(
        "describe_table", {"table_name": "order.orders"},
    )
    assert result == {
        "table_name": "order.orders",
        "description": "Orders",
        "columns": [{"name": "id", "description": "Order ID"}],
    }


def test_sql_describe_table_rejects_table_outside_scope(monkeypatch):
    from mcp_servers.servers import sql

    monkeypatch.setattr(
        sql, "_authorized_sql_scope", lambda: (object(), {"order.orders"}),
    )

    with pytest.raises(MCPToolError) as error:
        SQLMCPServer().call_tool(
            "describe_table", {"table_name": "customer.users"},
        )
    assert error.value.code == "permission_denied"


def test_query_examples_are_filtered_by_tables_and_sql_policy(monkeypatch):
    from backend.sql.sql_validator import ValidationError
    from mcp_servers.servers import sql

    examples = [
        SimpleNamespace(
            question="可用范例", tables=frozenset({"order.orders"}),
            sql="SELECT id FROM order.orders LIMIT 10",
        ),
        SimpleNamespace(
            question="敏感字段范例", tables=frozenset({"order.orders"}),
            sql="SELECT private_column FROM order.orders LIMIT 10",
        ),
    ]
    monkeypatch.setattr(
        sql, "_authorized_sql_scope", lambda: (object(), {"order.orders"}),
    )
    monkeypatch.setattr(sql, "select_query_examples", lambda *_args, **_kwargs: examples)

    class FakeGuard:
        def validate_and_rewrite(self, query, _policy):
            if "private_column" in query:
                raise ValidationError("private detail")

    monkeypatch.setattr("backend.sql.policy.SQLPolicyGuard", FakeGuard)
    result = SQLMCPServer().call_tool(
        "find_query_examples", {"question": "查询订单", "limit": 3},
    )

    assert result["count"] == 1
    assert result["examples"][0]["question"] == "可用范例"
    assert "private_column" not in str(result)


def test_new_business_tool_schemas_reach_mcp_tools_list():
    from jsonschema import Draft202012Validator

    from mcp_servers.manager import MCPManager
    from mcp_servers.protocol_app import build_mcp

    manager = MCPManager()
    manager.register(RAGMCPServer())
    manager.register(SQLMCPServer())
    protocol = build_mcp(manager)
    schemas = {
        tool.name: tool.parameters
        for tool in protocol._tool_manager.list_tools()
    }

    assert schemas["search_document_sources"]["properties"]["top_k"]["maximum"] == 10
    assert schemas["list_knowledge_bases"]["properties"]["page_size"]["maximum"] == 20
    assert schemas["describe_table"]["required"] == ["table_name"]
    assert schemas["validate_sql_query"]["properties"]["query"]["maxLength"] == 10000
    for schema in schemas.values():
        Draft202012Validator.check_schema(schema)


def test_sql_validation_reports_policy_without_executable_query(monkeypatch):
    from mcp_servers.servers import sql

    monkeypatch.setattr(
        sql, "_authorized_sql_scope", lambda: (object(), {"order.orders"}),
    )
    guarded = SimpleNamespace(
        referenced_tables=("order.orders",), row_limit=100,
        applied_scopes=("tenant",), executable_sql="SECRET_REWRITTEN_SQL",
        params={"tenant_id": "tenant-a"},
    )

    class FakeGuard:
        def validate_and_rewrite(self, _query, _policy):
            return guarded

    monkeypatch.setattr("backend.sql.policy.SQLPolicyGuard", FakeGuard)
    result = SQLMCPServer().call_tool(
        "validate_sql_query", {"query": "SELECT id FROM order.orders"},
    )

    assert result == {
        "valid": True, "tables": ["order.orders"],
        "row_limit": 100, "row_scope_applied": True,
    }
    assert "SECRET_REWRITTEN_SQL" not in str(result)
    assert "tenant-a" not in str(result)
