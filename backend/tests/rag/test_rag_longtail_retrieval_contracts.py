"""RAG 长尾检索回归：空召回关键词覆盖边界。"""

import pytest
from langchain_core.documents import Document

from backend.evaluation.metrics import stage_rerank_metrics
from backend.evaluation.metrics.retrieval import scored_rerank_details
from backend.rag.citation import CitationFormatter
from backend.rag.reranker import RerankCompressor


@pytest.mark.parametrize(
    ("term_count", "hit_count", "should_rescue"),
    [
        (5, 2, False),
        (5, 3, True),
        (7, 3, False),
        (7, 4, True),
    ],
)
def test_empty_lexical_rescue_requires_rounded_up_half(
    term_count: int,
    hit_count: int,
    should_rescue: bool,
) -> None:
    terms = ["alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf"]
    query = " ".join(terms[:term_count])
    doc = Document(
        page_content=" ".join(terms[:hit_count]),
        metadata={"chunk_id": "candidate", "granularity": "leaf"},
    )

    rescued = RerankCompressor()._rescue_high_lexical_on_empty([doc], [], query)

    assert bool(rescued) is should_rescue


def test_lexical_rescue_keeps_candidate_without_claiming_scores() -> None:
    doc = Document(
        page_content="alpha bravo charlie",
        metadata={
            "chunk_id": "candidate",
            "granularity": "leaf",
            "rerank_score": 0.92,
            "support_score": 0.92,
        },
    )

    rescued = RerankCompressor()._rescue_high_lexical_on_empty(
        [doc], [], "alpha bravo charlie delta echo",
    )

    assert rescued == [doc]
    assert doc.metadata["lexical_empty_rescue"] is True
    assert "rerank_score" not in doc.metadata
    assert "support_score" not in doc.metadata


@pytest.mark.parametrize("marker", ["exact_code_rescue", "lexical_empty_rescue"])
def test_rescue_is_not_verified_as_citation_without_independent_check(marker: str) -> None:
    doc = Document(
        page_content="fallback candidate",
        metadata={
            marker: True,
            "rerank_score": 0.9,
            "support_score": 0.9,
        },
    )

    _, verified = CitationFormatter().verify_support("answer", [doc])

    assert verified == []
    assert "support_score" not in doc.metadata


def test_retrieval_trace_separates_fallback_from_scored_chunks(monkeypatch) -> None:
    from backend.observability.tracer import trace_collector
    from backend.rag.chain_modules.gates import record_retrieval_events

    events = []
    monkeypatch.setattr(
        trace_collector,
        "add_event",
        lambda _span, kind, _level, _message, data=None: events.append((kind, data)),
    )
    rescue = Document(
        page_content="fallback content",
        metadata={"chunk_id": "fallback", "exact_code_rescue": True, "rerank_score": 0.99},
    )
    scored = Document(
        page_content="scored content",
        metadata={"chunk_id": "scored", "rerank_score": 0.8},
    )

    record_retrieval_events(object(), [rescue, scored])

    rerank_event = next(data for kind, data in events if kind == "rerank")
    context_event = next(data for kind, data in events if kind == "final_context")
    assert [chunk["chunk_id"] for chunk in rerank_event["scored"]] == ["scored"]
    assert context_event["chunks"][0]["rescue_source"] == "exact_code"


def test_eval_rerank_scores_exclude_fallback_rescues_from_denominator() -> None:
    details = [
        {"doc_id": "relevant", "rerank_score": 0.8},
        {"doc_id": "code_rescue", "rerank_score": 1.0, "rescue_source": "exact_code"},
        {"doc_id": "rescue", "rerank_score": 0.99, "rescue_source": "lexical_empty"},
        {"doc_id": "noise", "rerank_score": 0.2},
    ]

    scored = scored_rerank_details(details)
    metrics = stage_rerank_metrics(
        [float(detail["rerank_score"]) for detail in scored],
        [detail["doc_id"] == "relevant" for detail in scored],
    )

    assert [detail["doc_id"] for detail in scored] == ["relevant", "noise"]
    assert scored[0]["rerank_score"] == 0.8
    assert metrics["top3_relevant_ratio"] == 0.5


def test_exact_code_rescue_prefers_query_term_overlap() -> None:
    compressor = RerankCompressor()
    compressor.top_k = 3
    compressor.threshold = 0.3

    hr_table = Document(
        page_content="XC-HT-2025 人力成本合计 486 万",
        metadata={"chunk_id": "hr_1", "granularity": "leaf"},
    )
    security_report = Document(
        page_content="XC-HT-2025 安全事件合同约定 23 分钟",
        metadata={
            "chunk_id": "sec_1",
            "granularity": "leaf",
            "rerank_score": 0.91,
            "support_score": 0.91,
        },
    )

    rescued = compressor._rescue_exact_code_docs(
        [hr_table, security_report],
        [],
        "XC-HT-2025 安全事件合同时长是多少？",
    )

    assert rescued[0] is security_report
    assert "rerank_score" not in security_report.metadata
    assert "support_score" not in security_report.metadata


def test_exact_code_rescue_rejects_a_longer_identifier_prefix_match() -> None:
    compressor = RerankCompressor()
    longer_identifier = Document(
        page_content="资产编号 ZC-2021-1180 的归档记录",
        metadata={"chunk_id": "longer_code", "granularity": "leaf"},
    )

    rescued = compressor._rescue_exact_code_docs(
        [longer_identifier],
        [],
        "查询资产编号 ZC-2021-118 的记录",
    )

    assert rescued == []
