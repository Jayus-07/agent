"""真实 Router 候选召回评测脚本的隔离与计分契约。"""
import pytest

from backend.evaluation.run_router_candidate_eval import (
    positive_cases,
    require_isolated_database,
    run_case,
    summarize,
)


def test_router_eval_requires_test_database_and_explicit_mutation_consent():
    with pytest.raises(ValueError, match="_test 或 _eval"):
        require_isolated_database(
            {"dbname": "agent_memory"}, allow_index_mutation=True,
        )
    with pytest.raises(ValueError, match="--allow-index-mutation"):
        require_isolated_database(
            {"dbname": "agent_memory_test", "host": "localhost"},
            allow_index_mutation=False,
        )
    with pytest.raises(ValueError, match="回环主机"):
        require_isolated_database(
            {"dbname": "agent_memory_test", "host": "db.prod.example"},
            allow_index_mutation=True,
        )
    assert require_isolated_database(
        {"dbname": "agent_memory_test", "host": "127.0.0.1"},
        allow_index_mutation=True,
    ) == "agent_memory_test"
    assert require_isolated_database(
        {"dbname": "agent_memory_eval", "host": "localhost"},
        allow_index_mutation=True,
    ) == "agent_memory_eval"


def test_positive_cases_excludes_optional_and_no_match_rows():
    cases = [
        {"id": "positive", "expected": {"capability": "sql.query"}},
        {"id": "optional", "expected": {"acceptable_capabilities": ["sql.query"]}},
        {"id": "no-match", "expected": {"no_match": True}},
        {"id": "empty", "expected": {}},
    ]
    selected, skipped = positive_cases(cases)
    assert [case["id"] for case in selected] == ["positive"]
    assert skipped == {"optional": 1, "no_match": 1, "missing_target": 1}


def test_run_case_uses_router_candidates_not_dataset_candidate_snapshot():
    calls = []

    class Router:
        def route(self, query):
            calls.append(query)
            return {
                "routing_meta": {
                    "domain": "data",
                    "domain_action": "tool_route",
                    "domain_source": "classifier",
                    "score_type": "vector_similarity_heuristic",
                    "candidate_tools": ["data.export", "sql.query"],
                },
            }

    row = run_case(
        {
            "id": "case-1",
            "query": "导出销售数据",
            "expected": {"capability": "data.export"},
            "candidates": [{"name": "web.search", "score": 0.99}],
        },
        router=Router(),
        domains={"data.export": "data"},
        top_k=1,
    )
    assert calls == ["导出销售数据"]
    assert row["candidate_top_k"] == ["data.export"]
    assert row["target_rank"] == 1
    assert row["candidate_hit_at_k"] is True
    assert row["retrieval_reliable"] is True


def test_summary_separates_fallback_from_real_retrieval_recall():
    rows = [
        {"candidate_hit_at_k": True, "retrieval_reliable": True,
         "domain_correct": True, "target_domain": "data",
         "score_type": "vector"},
        {"candidate_hit_at_k": True, "retrieval_reliable": False,
         "domain_correct": True, "target_domain": "data",
         "score_type": "unavailable_fallback_score"},
    ]
    summary = summarize(rows, top_k=3, skipped={"no_match": 1})
    assert summary["candidate_recall_at_k"]["rate"] == 1.0
    assert summary["candidate_recall_at_k_excluding_fallback"]["rate"] == 1.0
    assert summary["fallback_or_non_tool_route"] == 1
    assert summary["skipped_cases"] == {"no_match": 1}
