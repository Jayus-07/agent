"""架构守卫测试：验证 RAGPipeline 门面瘦身及 pipeline_modules 子包解耦架构契约与向后兼容性。"""
from __future__ import annotations

import inspect
from pathlib import Path

import backend.rag.pipeline as pipeline
import backend.rag.pipeline_modules as pipeline_modules
from backend.rag.pipeline import (
    BM25_CANDIDATE_K,
    BM25_META_VERSION,
    CHROMA_PATH,
    DOC_DB_PATH,
    DOC_REGISTRY_PATH,
    DOCS_DIRECTORY,
    EMBEDDING_MODEL_PATH,
    ENABLE_INCREMENTAL_INDEX,
    ENABLE_MEMORY,
    ENABLE_RESOURCE_MONITOR,
    OVERALL_REQUEST_TIMEOUT,
    RAG_ANSWER_CACHE_ENABLED,
    AskOutcome,
    BM25Store,
    CustomRetriever,
    PgVectorKnowledgeStore,
    PipelineNotReadyError,
    RAGChain,
    RAGPipeline,
    _get_local_pipeline,
    _get_local_pipeline_state,
    compute_content_hash,
    compute_content_hash_unordered,
    compute_vector_manifest_hash,
    get_embedding,
    get_rag_pipeline,
    get_rag_pipeline_state,
    source_files_out_of_sync,
)


def test_rag_pipeline_facade_line_count():
    """验证 pipeline.py 门面物理行数不超过 400 行（原 1873 行，瘦身逾 78%）。"""
    facade_file = Path(pipeline.__file__)
    lines = facade_file.read_text(encoding="utf-8").splitlines()
    assert len(lines) <= 400, f"pipeline.py 门面行数为 {len(lines)}，超过 400 行上限"


def test_rag_pipeline_modules_exist_and_bounded():
    """验证 pipeline_modules 专职子模块完整存在且无超大单体（每个均 <= 600 行）。"""
    modules_dir = Path(pipeline_modules.__file__).parent
    expected_modules = {
        "models.py",
        "store_builder.py",
        "index_manager.py",
        "qa_orchestrator.py",
        "retrieval_service.py",
        "singleton.py",
        "compat.py",
        "__init__.py",
    }
    actual_modules = {p.name for p in modules_dir.glob("*.py")}
    assert expected_modules.issubset(actual_modules), f"缺失专职子模块: {expected_modules - actual_modules}"

    for mod_path in modules_dir.glob("*.py"):
        line_count = len(mod_path.read_text(encoding="utf-8").splitlines())
        assert line_count <= 600, f"子模块 {mod_path.name} 行数为 {line_count}，超过 600 行阈值"


def test_rag_pipeline_exported_symbols_contract():
    """验证 pipeline.py 导出的顶级常量、异常与函数契约完整性。"""
    assert inspect.isclass(AskOutcome)
    assert inspect.isclass(PipelineNotReadyError)
    assert inspect.isclass(RAGPipeline)
    assert inspect.isclass(BM25Store)
    assert inspect.isclass(CustomRetriever)
    assert inspect.isclass(PgVectorKnowledgeStore)
    assert inspect.isclass(RAGChain)

    assert callable(_get_local_pipeline)
    assert callable(get_rag_pipeline)
    assert callable(_get_local_pipeline_state)
    assert callable(get_rag_pipeline_state)
    assert callable(get_embedding)
    assert callable(source_files_out_of_sync)
    assert callable(compute_content_hash)
    assert callable(compute_content_hash_unordered)
    assert callable(compute_vector_manifest_hash)
    assert BM25_META_VERSION is not None

    assert isinstance(BM25_CANDIDATE_K, int)
    assert isinstance(CHROMA_PATH, str)
    assert isinstance(DOC_DB_PATH, str)
    assert isinstance(DOC_REGISTRY_PATH, str)
    assert isinstance(DOCS_DIRECTORY, str)
    assert isinstance(EMBEDDING_MODEL_PATH, str)
    assert isinstance(ENABLE_INCREMENTAL_INDEX, bool)
    assert isinstance(ENABLE_MEMORY, bool)
    assert isinstance(ENABLE_RESOURCE_MONITOR, bool)
    assert isinstance(OVERALL_REQUEST_TIMEOUT, (int, float))
    assert isinstance(RAG_ANSWER_CACHE_ENABLED, bool)


def test_rag_pipeline_class_methods_contract():
    """验证 RAGPipeline 上的核心方法与属性访问器完整保留，支持外部调用与 monkeypatch。"""
    expected_methods = [
        "ask",
        "ask_result",
        "_ask_inner",
        "_prepare_context",
        "_check_resources",
        "_execute_chain",
        "_snapshot_answer_meta",
        "_check_answer_cache",
        "_write_answer_cache",
        "_is_rejection",
        "_mark_session_seen",
        "_session_has_history",
        "retrieve_documents",
        "_constrain_filter_to_authorized",
        "retrieve_knowledge",
        "_doc_matches_filter",
        "_cleanup",
        "_init",
        "_prepare_documents",
        "_ensure_docs_loaded",
        "_prepare_vector_store",
        "_prepare_retrievers",
        "_load_and_chunk",
        "_build_doc_index",
        "_build_metadata",
        "_init_embedding",
        "_init_vector_dbs_full",
        "_init_vector_dbs_incremental",
        "_load_existing_db",
        "_load_or_create_db",
        "_sync_registry_after_full_rebuild",
        "_restore_snapshot_fields",
        "_init_retrievers",
        "_init_rag_chain",
        "_init_legacy_bm25_retriever",
        "remove_documents_from_bm25",
        "_build_bm25_corpus_from_vectorstore",
        "ensure_retrieval_index_fresh",
        "refresh_bm25_from_store",
        "refresh_person_index",
        "check_consistency",
        "_need_rebuild",
        "_rebuild_db",
        "_build_person_index",
    ]
    for method_name in expected_methods:
        assert hasattr(RAGPipeline, method_name), f"RAGPipeline 缺失核心方法: {method_name}"
        assert callable(getattr(RAGPipeline, method_name)), f"RAGPipeline.{method_name} 不可调用"
