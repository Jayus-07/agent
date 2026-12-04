"""MCP 上下文基准的候选口径与结果分页完整性。"""

from types import SimpleNamespace

from backend.evaluation.run_mcp_context_eval import (
    _expanded_catalog,
    _measure_output,
    _measure_schema,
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


def test_schema_benchmark_uses_current_planner_candidate_helper(monkeypatch):
    visible = ("ticket.search", "ticket.read")
    schemas = {name: {"description": name} for name in visible}

    def select_candidates(names, candidates, *, top_k):
        allowed = set(names)
        return tuple(dict.fromkeys(
            str(item.get("name") or "")
            for item in candidates
            if isinstance(item, dict) and item.get("name") in allowed
        ))[:top_k]

    planner = SimpleNamespace(_schema_candidate_names=select_candidates)
    monkeypatch.setattr(
        "backend.evaluation.run_mcp_context_eval._runtime_catalog",
        lambda: (planner, visible, schemas),
    )
    monkeypatch.setattr(
        "backend.evaluation.run_mcp_context_eval._render_catalog",
        lambda _planner, names, _schemas, candidates: " ".join(
            names if candidates is None else candidates
        ),
    )
    monkeypatch.setattr(
        "backend.evaluation.run_mcp_context_eval._token_count",
        lambda text, _model: len(text),
    )
    monkeypatch.setattr(
        "backend.context_budget.token_counter.get_counter",
        lambda model=None: SimpleNamespace(
            provider="test", strategy="test", estimated=True,
        ),
    )

    result = _measure_schema(
        [{
            "expected": {"capability": "ticket.search"},
            "candidates": [{"name": "ticket.search"}],
        }],
        top_k=3,
        catalog_size=24,
        model=None,
    )

    assert result["current_catalog"]["search_active"] is False
    assert result["expanded_stress_catalog"]["meets_at_least_85_percent_reference"]
    assert result["token_counter"]["estimated"] is True
