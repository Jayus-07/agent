"""MCP 上下文基准的候选口径与结果分页完整性。"""

from backend.evaluation.run_mcp_context_eval import (
    _expanded_catalog,
    _measure_output,
    candidate_recall,
)


def test_candidate_recall_respects_k_and_excludes_no_match_cases():
    cases = [
        {
            "expected": {"capability": "ticket.search"},
            "candidates": [
                {"name": "ticket.search"},
                {"name": "ticket.update"},
            ],
        },
        {
            "expected": {"acceptable_capabilities": ["report.read"]},
            "candidates": [
                {"name": "report.create"},
                {"name": "report.read"},
            ],
        },
        {
            "expected": {"no_match": True},
            "candidates": [{"name": "unrelated.tool"}],
        },
    ]

    recall_at_one = candidate_recall(cases, 1)
    recall_at_two = candidate_recall(cases, 2)

    assert recall_at_one["hit_cases"] == 1
    assert recall_at_one["labeled_cases"] == 2
    assert recall_at_one["excluded_no_match_cases"] == 1
    assert recall_at_two["hit_cases"] == 2
    assert recall_at_two["recall"] == 1.0
    assert "不是在线" in recall_at_two["source"]


def test_expanded_catalog_marks_synthetic_entries_and_copies_schema():
    source_schema = {"description": "ticket search", "params": {"query": {}}}

    names, schemas = _expanded_catalog(
        ("ticket.search",),
        {"ticket.search": source_schema},
        target_size=3,
    )

    assert names == (
        "ticket.search",
        "benchmark.synthetic_001",
        "benchmark.synthetic_002",
    )
    assert schemas["benchmark.synthetic_001"]["description"].endswith("基准扩容样本）")
    assert source_schema["description"] == "ticket search"


def test_output_benchmark_keeps_initial_response_bounded_and_pages_complete():
    result = _measure_output(model=None)

    assert result["initial_response_item_count"] == 20
    assert result["result_reference_returned"] is True
    assert result["page_count"] == 50
    assert result["reassembled_item_count"] == 1000
    assert result["all_items_reassembled_without_truncation"] is True
