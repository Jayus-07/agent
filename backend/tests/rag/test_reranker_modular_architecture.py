"""架构守卫测试：验证 Reranker 门面瘦身及 reranker_modules 子包解耦契约与兼容性。"""
from __future__ import annotations

import inspect
from pathlib import Path

import backend.rag.reranker as reranker
import backend.rag.reranker_modules as reranker_modules
from backend.rag.reranker import (
    DASHSCOPE_AVAILABLE,
    RERANK_API_FORMAT,
    RERANK_BASE_URL,
    RERANK_MODEL,
    RERANK_PROVIDER,
    RERANK_SCORE_THRESHOLD,
    RERANK_TIMEOUT,
    RERANK_TOP_K,
    RERANKER_DEVICE,
    RERANKER_MODEL_PATH,
    TOKEN_USAGE_LOG_PATH,
    DashScopeReranker,
    FallbackRerankBackend,
    LocalCrossEncoderBackend,
    LocalModelLoader,
    RerankCompressor,
    RerankLateResultDiscarded,
    _budget_allows_extra_query,
    _reranker_runtime_signature,
    _resolve_rerank_runtime_config,
    _sigmoid,
    aggregate_multi_query_scores,
    full_candidate_scores,
    get_reranker_backend,
    validate_rerank_scores,
)


def test_rag_reranker_facade_line_count():
    """验证 reranker.py 门面物理行数不超过 200 行（原 1851 行，瘦身逾 90%）。"""
    facade_file = Path(reranker.__file__)
    lines = facade_file.read_text(encoding="utf-8").splitlines()
    assert len(lines) <= 200, f"reranker.py 门面行数为 {len(lines)}，超过 200 行上限"


def test_rag_reranker_modules_exist_and_bounded():
    """验证 reranker_modules 专职子模块完整存在且无超大单体（每个均 <= 600 行）。"""
    modules_dir = Path(reranker_modules.__file__).parent
    expected_modules = {
        "compat.py",
        "config.py",
        "dashscope_backend.py",
        "fallback_backend.py",
        "local_backend.py",
        "factory.py",
        "scoring.py",
        "compressor.py",
        "__init__.py",
    }
    actual_modules = {p.name for p in modules_dir.glob("*.py")}
    assert expected_modules.issubset(actual_modules), f"缺失专职子模块: {expected_modules - actual_modules}"

    for mod_path in modules_dir.glob("*.py"):
        line_count = len(mod_path.read_text(encoding="utf-8").splitlines())
        assert line_count <= 600, f"子模块 {mod_path.name} 行数为 {line_count}，超过 600 行阈值"


def test_rag_reranker_exported_symbols_contract():
    """验证 reranker.py 导出的顶级类、配置常量、模块引用与函数契约完整性。"""
    assert inspect.isclass(LocalModelLoader)
    assert inspect.isclass(DashScopeReranker)
    assert inspect.isclass(FallbackRerankBackend)
    assert inspect.isclass(LocalCrossEncoderBackend)
    assert inspect.isclass(RerankCompressor)
    assert inspect.isclass(RerankLateResultDiscarded)

    assert callable(get_reranker_backend)
    assert callable(_resolve_rerank_runtime_config)
    assert callable(_reranker_runtime_signature)
    assert callable(_budget_allows_extra_query)
    assert callable(_sigmoid)
    assert callable(full_candidate_scores)
    assert callable(validate_rerank_scores)
    assert callable(aggregate_multi_query_scores)

    assert isinstance(DASHSCOPE_AVAILABLE, bool)
    assert isinstance(RERANK_PROVIDER, str)
    assert isinstance(RERANK_MODEL, str)
    assert isinstance(RERANK_API_FORMAT, str)
    assert isinstance(RERANK_BASE_URL, str)
    assert isinstance(RERANKER_MODEL_PATH, str)
    assert isinstance(RERANKER_DEVICE, str)
    assert isinstance(RERANK_TIMEOUT, (int, float))
    assert isinstance(RERANK_TOP_K, int)
    assert isinstance(RERANK_SCORE_THRESHOLD, (int, float))
    assert isinstance(TOKEN_USAGE_LOG_PATH, str)

    assert hasattr(reranker, "requests")
    assert hasattr(reranker, "specialized_mod")
    assert hasattr(reranker, "credentials_mod")
    assert hasattr(reranker, "model_roles")


def test_rag_reranker_class_methods_contract():
    """验证核心类的接口与方法完整保留。"""
    for m in ("rank", "rank_all", "rerank_text", "compress_documents", "_rank_once", "_record_tokens"):
        assert callable(getattr(DashScopeReranker, m))
    for m in ("rank", "rank_all", "rerank_text", "compress_documents", "_score_with_fallback"):
        assert callable(getattr(FallbackRerankBackend, m))
    for m in ("rank", "rank_all", "rerank_text", "compress_documents", "_record_tokens"):
        assert callable(getattr(LocalCrossEncoderBackend, m))
    for m in ("_ensure_backend", "_log_evictions", "_compress_multi_query", "compress_documents"):
        assert callable(getattr(RerankCompressor, m))
