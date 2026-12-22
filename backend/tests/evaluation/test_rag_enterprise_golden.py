"""企业级 RAG 黄金评测集（rag_enterprise_v1）契约与检索优化单元测试。"""
from __future__ import annotations

import hashlib
import json

import pytest
from langchain_core.documents import Document

from backend.evaluation.dataset.loader import DATASET_DIR, load_dataset
from backend.evaluation.dataset.validator import validate_dataset
from backend.evaluation.models import TestCase
from backend.evaluation.runners._common import extract_query_entities
from backend.evaluation.runners.rag import build_eval_scope
from backend.rag.reranker import RerankCompressor
from backend.rag.retrieval.hybrid import filter_redundant_parent_hits, scope_by_named_files
from backend.rag.retrieval.pg_fulltext_retriever import (
    _tokenize_for_pg_tsquery,
    extract_exact_codes,
)
from backend.rag.versioning import infer_version_requirement_from_query


def test_enterprise_golden_manifest_and_hash():
    """rag_enterprise_v1 必须具备完整 manifest、100~200 条用例与准确的内容哈希。"""
    ds_dir = DATASET_DIR / "rag_enterprise_v1"
    manifest_path = ds_dir / "manifest.json"
    cases_path = ds_dir / "cases.jsonl"
    assert manifest_path.is_file()
    assert cases_path.is_file()

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    raw_bytes = cases_path.read_bytes()
    actual_hash = hashlib.sha256(raw_bytes).hexdigest()[:16]

    assert manifest["kb_id"] == "rag_100_docs"
    assert manifest["fixture_set"] == "enterprise_v1"
    assert manifest["content_hash"] == actual_hash
    assert 100 <= manifest["cases_count"] <= 200

    cases = [
        TestCase.model_validate(json.loads(line))
        for line in raw_bytes.decode("utf-8").splitlines()
        if line.strip()
    ]
    assert len(cases) == manifest["cases_count"]
    assert validate_dataset(cases, expected_module="rag") == []


def test_enterprise_golden_mix_and_trace_provenance():
    """黄金集必须覆盖多业务查询类型、拒答边界以及 Trace 回流来源。"""
    cases_path = DATASET_DIR / "rag_enterprise_v1" / "cases.jsonl"
    cases = [
        json.loads(line)
        for line in cases_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    query_types = {c["annotation"]["query_type"] for c in cases}
    sources = {c["metadata"]["source"] for c in cases}
    refuse_cases = [c for c in cases if c["expected"].get("should_reject")]
    answer_cases = [c for c in cases if not c["expected"].get("should_reject")]

    assert {"exact_id", "multi_condition", "table_value", "faq", "no_evidence"} <= query_types
    assert {"curated", "production_log"} <= sources
    assert len(refuse_cases) >= 10
    assert all(c["expected"].get("behavior") == "refuse" for c in refuse_cases)
    assert all(c["expected"].get("relevant_docs") and c["expected"].get("relevant_chunks") for c in answer_cases)


def test_enterprise_eval_scope_and_frozen_suites_preserved():
    """企业整库 Scope 放行且不破坏 rag_eval_kb 门禁与 24 条冻结集。"""
    scope = build_eval_scope(
        kb_id="rag_100_docs",
        fixture_set="enterprise_v1",
        multiquery=False,
    )
    assert scope.kb_id == "rag_100_docs"
    assert scope.filter_fixture_set is None
    assert scope.filter_version_id is None

    with pytest.raises(ValueError, match="rag_eval_kb"):
        build_eval_scope(kb_id="unknown_kb", fixture_set="baseline", multiquery=False)

    assert len(load_dataset("rag")) == 24
    assert len(load_dataset("rag", selection="desktop_upload_smoke")) == 8


def test_filter_redundant_parent_hits_preserves_parent_only_docs():
    """有 leaf 命中的文档剔除冗余 parent；仅 parent 命中的文档必须保留。"""
    leaf = Document(page_content="leaf", metadata={"doc_id": "d1", "granularity": "leaf"})
    redundant_parent = Document(page_content="p1", metadata={"doc_id": "d1", "granularity": "parent"})
    parent_only = Document(page_content="p2", metadata={"doc_id": "d2", "granularity": "parent"})

    kept = filter_redundant_parent_hits([leaf, redundant_parent, parent_only])
    assert kept == [leaf, parent_only]


def test_exact_code_extraction_and_tsquery_tokens():
    """复合编号提取与 tsquery 分词必须保留完整编号并剔除标点虚词。"""
    q = "资产编号 ZC-2021-118 与 SL-0031 统计是谁？"
    assert extract_exact_codes(q) == ["ZC-2021-118", "SL-0031"]
    tokens = _tokenize_for_pg_tsquery(q)
    assert "ZC-2021-118" in tokens
    assert "SL-0031" in tokens
    assert "的" not in tokens
    assert "？" not in tokens


def test_explicit_version_scope_and_as_of_inference():
    """显式单版本/历史时间点收口且跨版本比较保持全量；年份实体必须保留。"""
    v1 = Document(
        page_content="差旅管理办法（V1）\n生效日期：2024-04-01",
        metadata={"doc_id": "d1", "source_file": "policy_travel_v1.md"},
    )
    v2 = Document(
        page_content="差旅管理办法（V2）\n生效日期：2025-07-01",
        metadata={"doc_id": "d2", "source_file": "policy_travel_v2.docx"},
    )
    v3 = Document(
        page_content="差旅管理办法（V3）\n生效日期：2026-09-01",
        metadata={"doc_id": "d3", "source_file": "policy_travel_v3.pdf"},
    )

    assert scope_by_named_files([v1, v3], "V1 版故障 SOP 怎么处理？") == [v1]
    assert scope_by_named_files([v1, v3], "对比 V1 版和 V3 版的差异") == [v1, v3]
    assert infer_version_requirement_from_query("按 2025 年 8 月执行的差旅制度标准是多少？") == {
        "type": "as_of",
        "date": "2025-08-01",
    }
    assert scope_by_named_files([v1, v2, v3], "按 2025 年 8 月执行的差旅制度标准是多少？") == [v1, v2]
    assert scope_by_named_files([v1, v2, v3], "2024 年 6 月出差时住宿标准是多少？") == [v1]

    entities = extract_query_entities("公司 2024 年营业收入是多少？")
    assert "2024" in entities


def test_reranker_exact_code_ranking_and_empty_lexical_rescue():
    """精确编号兜底需按辅助词重合排序；全淘汰空召回时高关键词切片保守保留。"""
    comp = RerankCompressor()
    comp.top_k = 3
    comp.threshold = 0.3

    hr_table = Document(page_content="XC-HT-2025 人力成本合计 486 万", metadata={"chunk_id": "hr_1", "granularity": "leaf"})
    sec_report = Document(page_content="XC-HT-2025 安全事件合同约定 23 分钟", metadata={"chunk_id": "sec_1", "granularity": "leaf"})
    rescued = comp._rescue_exact_code_docs([hr_table, sec_report], [], "XC-HT-2025 安全事件合同时长是多少？")
    assert rescued[0].metadata["chunk_id"] == "sec_1"

    empty_docs = [
        Document(page_content="无关内容", metadata={"chunk_id": "noise"}),
        Document(page_content="下周停机维护窗口为周五晚，影响报表导出功能。", metadata={"chunk_id": "notes_1", "granularity": "parent"}),
    ]
    lex_rescued = comp._rescue_high_lexical_on_empty(empty_docs, [], "运维周会定的下周停机维护窗口是什么时间？影响哪些功能？")
    assert [d.metadata["chunk_id"] for d in lex_rescued] == ["notes_1"]
    assert comp._rescue_high_lexical_on_empty(empty_docs, [], "公司的 CTO 是谁？") == []
