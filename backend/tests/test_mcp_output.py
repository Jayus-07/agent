"""MCP 大结果分页、结果引用归属和描述契约。"""
from __future__ import annotations

import re

from backend.core.request_context import scoped_tool_identity
from backend.orchestration import result_refs
from mcp_servers.output import MAX_PAGE_BYTES, _json_bytes, compact_mcp_output, page_result
from mcp_servers.servers.rag import RAGMCPServer, _safe_doc_row
from mcp_servers.servers.results import MCPResultServer
from mcp_servers.servers.sql import SQLMCPServer


def test_large_list_is_stored_as_reference_and_returns_first_20(monkeypatch):
    payload = [{"id": index, "name": f"record-{index}"} for index in range(45)]
    calls = []

    def fake_offload(value, **kwargs):
        calls.append(kwargs)
        return {
            result_refs.RESULT_REF_KEY: {
                "ref_id": "taskref_test-123",
                "summary": "list(共45项)",
                "row_count": 45,
            }
        }

    monkeypatch.setattr(result_refs, "maybe_offload", fake_offload)
    with scoped_tool_identity(user_id="user-a", tenant_id="tenant-a"):
        first = compact_mcp_output(payload)

    assert len(first["items"]) == 20
    assert first["items"][0]["id"] == 0
    assert first["items"][-1]["id"] == 19
    assert first["page_size"] == 20
    assert first["has_more"] is True
    assert first["result_ref"] == "taskref_test-123"
    assert calls[0]["user_id"] == "user-a"
    assert calls[0]["tenant_id"] == "tenant-a"
    assert calls[0]["threshold_bytes"] == 1


def test_reference_metadata_is_included_in_the_page_byte_budget(monkeypatch):
    payload = [{"id": index, "value": "x" * 790} for index in range(20)]

    def fake_offload(_value, **_kwargs):
        return {
            result_refs.RESULT_REF_KEY: {
                "ref_id": "taskref_test-123",
                "summary": "\x00" * 500,
                "row_count": 20,
            }
        }

    monkeypatch.setattr(result_refs, "maybe_offload", fake_offload)
    with scoped_tool_identity(user_id="user-a", tenant_id="tenant-a"):
        first = compact_mcp_output(payload)

    assert first["result_ref"] == "taskref_test-123"
    assert first["page_size"] < 20
    assert len(first["items"]) == first["page_size"]
    assert _json_bytes(first) <= MAX_PAGE_BYTES

    next_page = page_result(
        payload, page=2, page_size=first["page_size"],
    )
    assert next_page["page_size"] == first["page_size"]
    assert _json_bytes(next_page) <= MAX_PAGE_BYTES


def test_result_server_default_page_size_keeps_reference_offsets_stable(monkeypatch):
    payload = [
        {"id": index, "value": "x" * 790}
        for index in range(45)
    ]

    def fake_offload(_value, **_kwargs):
        return {
            result_refs.RESULT_REF_KEY: {
                "ref_id": "taskref_test-123",
                "summary": "描" * 500,
                "row_count": len(payload),
            }
        }

    monkeypatch.setattr(result_refs, "maybe_offload", fake_offload)
    monkeypatch.setattr(result_refs, "resolve_ref", lambda *_args, **_kwargs: payload)
    with scoped_tool_identity(user_id="user-a", tenant_id="tenant-a"):
        first = compact_mcp_output(payload)
        reference = first["result_ref"]
        assert _json_bytes(first) <= MAX_PAGE_BYTES
        rows = list(first["items"])
        page_number = 2
        while first["has_more"]:
            page = MCPResultServer().call_tool(
                "get_result_page",
                {"result_ref": reference, "page": page_number},
            )
            assert page["page_size"] == first["page_size"]
            rows.extend(page["items"])
            first = page
            page_number += 1

    assert [row["id"] for row in rows] == list(range(len(payload)))


def test_result_server_pages_25_items_as_10_10_5_without_duplicates(monkeypatch):
    payload = [{"id": index, "name": f"synthetic-{index}"} for index in range(25)]
    monkeypatch.setattr(
        result_refs,
        "resolve_ref",
        lambda *_args, **_kwargs: payload,
    )
    server = MCPResultServer()
    pages = []

    with scoped_tool_identity(user_id="user-a", tenant_id="tenant-a"):
        for page_number in range(1, 4):
            page = server.call_tool(
                "get_result_page",
                {
                    "result_ref": "taskref_synthetic-25",
                    "page": page_number,
                    "page_size": 10,
                },
            )
            pages.append(page)

    assert [len(page["items"]) for page in pages] == [10, 10, 5]
    assert [page["page"] for page in pages] == [1, 2, 3]
    assert all(page["total"] == 25 for page in pages)
    assert [page["has_more"] for page in pages] == [True, True, False]
    ids = [item["id"] for page in pages for item in page["items"]]
    assert ids == list(range(25))
    assert len(ids) == len(set(ids))


def test_storage_failure_returns_bounded_page_and_repair_hint(monkeypatch):
    payload = [{"id": index} for index in range(60)]

    def fail_offload(*_args, **_kwargs):
        raise RuntimeError("database secret must not escape")

    monkeypatch.setattr(result_refs, "maybe_offload", fail_offload)
    with scoped_tool_identity(user_id="user-a", tenant_id="tenant-a"):
        result = compact_mcp_output(payload)

    assert len(result["preview"]["items"]) == 20
    assert result["truncated"] is True
    assert result["error"]["error_code"] == "result_store_unavailable"
    assert result["error"]["retryable"] is True
    assert re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", result["error"]["trace_id"])
    assert "database secret" not in str(result)


def test_storage_failure_trace_matches_response_and_log(monkeypatch):
    payload = [{"id": index} for index in range(45)]
    unsafe_trace_id = "bad\r\ntrace"
    log_messages = []

    def fail_offload(*_args, **_kwargs):
        raise RuntimeError("private storage error")

    monkeypatch.setattr(result_refs, "maybe_offload", fail_offload)
    monkeypatch.setattr(
        "backend.observability.tracer.current_trace_context",
        lambda: (unsafe_trace_id, "session-a"),
    )
    monkeypatch.setattr(
        "mcp_servers.output.logger.warning",
        lambda message: log_messages.append(str(message)),
    )

    with scoped_tool_identity(user_id="user-a", tenant_id="tenant-a"):
        result = compact_mcp_output(payload)

    trace_id = result["error"]["trace_id"]
    assert re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", trace_id)
    assert trace_id != unsafe_trace_id
    assert any(f"trace={trace_id}" in message for message in log_messages)


def test_storage_failure_error_envelope_stays_within_page_byte_budget(monkeypatch):
    payload = [{"id": index, "value": "x" * 790} for index in range(20)]

    def fail_offload(*_args, **_kwargs):
        raise RuntimeError("database secret must not escape")

    monkeypatch.setattr(result_refs, "maybe_offload", fail_offload)

    with scoped_tool_identity(user_id="user-a", tenant_id="tenant-a"):
        result = compact_mcp_output(payload)

    assert result["error"]["error_code"] == "result_store_unavailable"
    assert result["preview"]["page_size"] < 20
    assert _json_bytes(result) <= MAX_PAGE_BYTES


def test_large_result_without_identity_returns_traced_error(monkeypatch):
    payload = [{"id": index} for index in range(45)]
    offload_calls = []

    def record_offload(*_args, **_kwargs):
        offload_calls.append(True)
        return payload

    monkeypatch.setattr(result_refs, "maybe_offload", record_offload)

    result = compact_mcp_output(payload)

    assert result["error"]["error_code"] == "result_identity_missing"
    assert re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", result["error"]["trace_id"])
    assert offload_calls == []


def test_text_page_json_escaping_stays_within_byte_budget():
    payload = "\x00" * 4000
    first = page_result(payload)
    pages = [
        page_result(payload, page=page_number)
        for page_number in range(1, first["total_pages"] + 1)
    ]

    assert all(_json_bytes(page) <= MAX_PAGE_BYTES for page in pages)
    assert "".join(page["content"] for page in pages) == payload


def test_large_result_is_not_returned_when_offload_produces_no_reference(monkeypatch):
    payload = [{"id": index, "name": f"record-{index}"} for index in range(45)]
    monkeypatch.setattr(result_refs, "maybe_offload", lambda value, **_kwargs: value)

    with scoped_tool_identity(user_id="user-a", tenant_id="tenant-a"):
        result = compact_mcp_output(payload)

    assert result["truncated"] is True
    assert result["error"]["error_code"] == "result_reference_unavailable"
    assert re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", result["error"]["trace_id"])
    assert len(result["preview"]["items"]) == 20
    assert result["preview"]["has_more"] is True
    assert len(str(result)) < len(str(payload))


def test_rows_use_one_stable_page_size_across_variable_large_cells():
    payload = {
        "columns": ["id", "description", "metadata"],
        "total": 43,
        "rows": [
            {
                "id": index,
                "description": "short" if index < 20 else "x" * 5000,
                "metadata": "short" if index < 20 else "y" * 5000,
            }
            for index in range(43)
        ],
    }
    first = page_result(payload)
    effective_page_size = first["page_size"]
    assert 1 <= effective_page_size < 20
    assert first["page"] == 1
    assert first["total_rows"] == 43
    assert first["has_more"] is True
    assert first["cells_truncated"] is False
    assert _json_bytes(first) <= MAX_PAGE_BYTES

    rows = list(first["rows"])
    page_number = 2
    has_more = first["has_more"]
    while has_more:
        page = page_result(
            payload, page=page_number, page_size=effective_page_size,
        )
        assert page["page_size"] == effective_page_size
        assert _json_bytes(page) <= MAX_PAGE_BYTES
        rows.extend(page["rows"])
        has_more = page["has_more"]
        page_number += 1

    assert [row["id"] for row in rows] == list(range(43))
    assert rows == payload["rows"]


def test_single_row_that_cannot_fit_returns_repairable_size_error():
    payload = [{f"field_{index}": "x" * 5000 for index in range(300)}]

    result = page_result(payload)

    assert result["error"]["error_code"] == "result_item_too_large"
    assert result["error"]["retryable"] is False
    assert "缩小查询字段" in result["error"]["next_step"]


def test_compact_output_rejects_unpageable_row_before_persisting(monkeypatch):
    payload = [{f"field_{index}": "x" * 5000 for index in range(300)}]
    storage_calls = []

    def record_offload(*_args, **_kwargs):
        storage_calls.append(True)
        return payload

    monkeypatch.setattr(result_refs, "maybe_offload", record_offload)
    with scoped_tool_identity(user_id="user-a", tenant_id="tenant-a"):
        try:
            compact_mcp_output(payload)
        except Exception as error:
            assert error.code == "result_item_too_large"
            assert error.retryable is False
        else:
            raise AssertionError("超限单行必须显式失败，不能当作成功结果返回")

    assert storage_calls == []


def test_result_server_enforces_owner_and_tenant(monkeypatch):
    captured = {}

    def fake_resolve(ref_id, tenant_id, user_id, *, require_user_match=False):
        captured.update({
            "ref_id": ref_id,
            "tenant_id": tenant_id,
            "user_id": user_id,
            "require_user_match": require_user_match,
        })
        return [{"id": index} for index in range(35)]

    monkeypatch.setattr(result_refs, "resolve_ref", fake_resolve)
    with scoped_tool_identity(user_id="user-a", tenant_id="tenant-a"):
        page = MCPResultServer().call_tool(
            "get_result_page",
            {"result_ref": "taskref_test-123", "page": 2},
        )
    assert captured == {
        "ref_id": "taskref_test-123",
        "tenant_id": "tenant-a",
        "user_id": "user-a",
        "require_user_match": True,
    }
    assert [row["id"] for row in page["items"]] == list(range(20, 35))
    assert page["has_more"] is False


def test_result_server_maps_cross_user_denial_to_safe_repair_error(monkeypatch):
    def reject(*_args, **_kwargs):
        raise PermissionError("private sql row must not escape")

    monkeypatch.setattr(result_refs, "resolve_ref", reject)
    with scoped_tool_identity(user_id="user-b", tenant_id="tenant-a"):
        try:
            MCPResultServer().call_tool(
                "get_result_page",
                {"result_ref": "taskref_test-123", "page": 1},
            )
        except Exception as error:
            assert error.code == "permission_denied"
            assert "private sql row" not in str(error)
            assert error.next_step == "仅使用当前账号首屏返回的 result_ref"
        else:
            raise AssertionError("跨用户结果引用应拒绝")


def test_document_rows_only_expose_five_decision_fields():
    row = {
        "doc_id": "d1", "file_name": "guide.pdf", "kb_id": "kb-a",
        "status": "active", "created_at": "2026-11-30",
        "department": "secret", "file_path": "C:/private/guide.pdf",
        "chunk_count": 10,
    }
    assert _safe_doc_row(row) == {
        "doc_id": "d1", "file_name": "guide.pdf", "kb_id": "kb-a",
        "status": "active", "created_at": "2026-11-30",
    }


def test_mcp_descriptions_state_use_and_boundaries():
    metas = [
        meta
        for server in (RAGMCPServer(), SQLMCPServer(), MCPResultServer())
        for meta in server.list_tools()
    ]
    assert all(len(meta["description"]) >= 50 for meta in metas)
    assert all("适用" in meta["description"] for meta in metas)
    assert all(any(token in meta["description"] for token in ("不", "仅", "最多")) for meta in metas)
