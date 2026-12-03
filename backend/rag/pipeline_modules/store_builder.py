"""RAG Pipeline 存储准备、增量/全量构建与检索器初始化。"""
from __future__ import annotations

import os
import threading
from typing import TYPE_CHECKING

from backend.config import (
    BM25_CANDIDATE_K,
    CHROMA_PATH,
    DOC_DB_PATH,
    DOC_REGISTRY_PATH,
    DOCS_DIRECTORY,
    ENABLE_INCREMENTAL_INDEX,
    ENABLE_MEMORY,
)
from backend.infra.async_utils import run_async as _run_async
from backend.rag.base import CustomRetriever
from backend.rag.chain import RAGChain
from backend.rag.embedding_singleton import get_embedding
from backend.rag.indexing.doc_id import derive_doc_id_from_path
from backend.rag.pipeline_modules.compat import get_pipeline_attr
from backend.rag.preprocessing.loader import load_documents_from_directory
from backend.rag.preprocessing.metadata import build_all_metadata_async
from backend.rag.vectorstore.pgvector_store import PgVectorKnowledgeStore
from backend.shared.logger import logger

if TYPE_CHECKING:
    from backend.rag.pipeline import RAGPipeline


def init_pipeline(pipeline: RAGPipeline) -> None:
    """初始化入口：3 个准备阶段 + 收尾。"""
    pipeline._prepare_documents()
    pipeline._prepare_vector_store()
    pipeline._prepare_retrievers()
    logger.info("RAG 管道初始化完成")


def prepare_documents(pipeline: RAGPipeline) -> None:
    """阶段 1：初始化 embedding 单例。"""
    pipeline._init_embedding()


def ensure_docs_loaded(pipeline: RAGPipeline) -> None:
    """懒加载兜底：增量模式下 self.docs 未加载时按需加载（幂等）。"""
    if getattr(pipeline, "docs", None) is None:
        pipeline._load_and_chunk()
        pipeline._build_doc_index()


def prepare_vector_store(pipeline: RAGPipeline) -> None:
    """阶段 2：按运行模式准备向量库。"""
    chroma_path = get_pipeline_attr("CHROMA_PATH", CHROMA_PATH)
    doc_db_path = get_pipeline_attr("DOC_DB_PATH", DOC_DB_PATH)
    enable_inc = bool(get_pipeline_attr("ENABLE_INCREMENTAL_INDEX", ENABLE_INCREMENTAL_INDEX))

    if pipeline.mode in {"runtime", "evaluation"}:
        pipeline.vectordb = pipeline._load_existing_db(chroma_path, "chunk 级")
        pipeline.doc_db = pipeline._load_existing_db(doc_db_path, "文档级")
        return

    if not pipeline.auto_sync:
        pipeline.vectordb = pipeline._load_existing_db(chroma_path, "chunk 级")
        pipeline.doc_db = pipeline._load_existing_db(doc_db_path, "文档级")
        return

    used_incremental = (
        pipeline._init_vector_dbs_incremental()
        if enable_inc
        else False
    )
    if used_incremental:
        return

    # 全量重建路径
    pipeline._ensure_docs_loaded()
    pipeline._build_metadata()
    pipeline._init_vector_dbs_full()
    try:
        pipeline._sync_registry_after_full_rebuild()
    except Exception as e:
        logger.error(f"同步 registry 失败（不影响当前查询）: {e}", exc_info=True)


def prepare_retrievers(pipeline: RAGPipeline) -> None:
    """阶段 3：构建检索器（BM25 + 自定义 + chain）。"""
    pipeline._init_retrievers()


def load_and_chunk(pipeline: RAGPipeline) -> None:
    logger.info("加载文档...")
    docs_dir = get_pipeline_attr("DOCS_DIRECTORY", DOCS_DIRECTORY)
    loader_fn = get_pipeline_attr("load_documents_from_directory", load_documents_from_directory)
    pipeline.docs = loader_fn(docs_dir)
    logger.info(f"文档加载完成: {len(pipeline.docs)} 个 chunk")


def build_doc_index(pipeline: RAGPipeline) -> None:
    pipeline.doc_map = {}
    all_file_paths = set()
    from backend.rag.indexing.stages.embedding_stage import EmbeddingStage

    for d in pipeline.docs:
        fname = d.metadata["file_path"]
        all_file_paths.add(fname)
        name = os.path.basename(fname)
        if name not in pipeline.doc_map:
            pipeline.doc_map[name] = []
        pipeline.doc_map[name].append(EmbeddingStage.search_text_for(d))
    logger.info(
        f"文档级索引: {len(pipeline.doc_map)} 个唯一文档名, "
        f"{len(all_file_paths)} 个源文件"
    )


def build_metadata(pipeline: RAGPipeline) -> None:
    logger.info("开始异步批量构建元数据...")
    try:
        run_async_fn = get_pipeline_attr("_run_async", _run_async)
        meta_fn = get_pipeline_attr("build_all_metadata_async", build_all_metadata_async)
        doc_level_texts, doc_level_meta = run_async_fn(
            meta_fn(pipeline.docs, pipeline.doc_map)
        )
        pipeline.doc_level_texts = doc_level_texts
        pipeline.doc_level_meta = doc_level_meta
        logger.info(f"元数据构建完成: {len(doc_level_texts)} 个文档级, {len(pipeline.docs)} 个 chunk 级")
    except Exception as e:
        logger.error(f"元数据构建失败: {e}（可能为 KeywordResult 类型兼容问题，提取关键词时降级处理）")
        pipeline.doc_level_texts = []
        pipeline.doc_level_meta = []


def init_embedding(pipeline: RAGPipeline) -> None:
    emb_fn = get_pipeline_attr("get_embedding", get_embedding)
    pipeline.embedding = emb_fn()


def init_vector_dbs_full(pipeline: RAGPipeline) -> None:
    """全量重建向量库（兜底/首次运行）。"""
    if getattr(pipeline, "mode", "index") != "index":
        raise RuntimeError(f"{pipeline.mode} 模式禁止全量重建向量库")
    chroma_path = get_pipeline_attr("CHROMA_PATH", CHROMA_PATH)
    doc_db_path = get_pipeline_attr("DOC_DB_PATH", DOC_DB_PATH)
    store_cls = get_pipeline_attr("PgVectorKnowledgeStore", PgVectorKnowledgeStore)

    pipeline.vectordb = pipeline._load_or_create_db(
        chroma_path,
        create_fn=lambda: store_cls.from_documents(
            pipeline.docs, embedding=pipeline.embedding, persist_directory=chroma_path,
        ),
        db_type="chunk 级",
    )
    pipeline.doc_db = pipeline._load_or_create_db(
        doc_db_path,
        create_fn=lambda: store_cls.from_texts(
            texts=pipeline.doc_level_texts,
            embedding=pipeline.embedding,
            metadatas=pipeline.doc_level_meta,
            persist_directory=doc_db_path,
        ),
        db_type="文档级",
    )


def init_vector_dbs_incremental(pipeline: RAGPipeline) -> bool:
    """增量索引向量库。成功返回 True，回退全量重建返回 False。"""
    if getattr(pipeline, "mode", "index") != "index":
        raise RuntimeError(f"{pipeline.mode} 模式禁止增量同步向量库")
    from backend.rag.indexing.doc_registry import DocumentRegistry
    from backend.rag.indexing.indexer import IncrementalIndexer

    chroma_path = get_pipeline_attr("CHROMA_PATH", CHROMA_PATH)
    doc_db_path = get_pipeline_attr("DOC_DB_PATH", DOC_DB_PATH)
    registry_path = get_pipeline_attr("DOC_REGISTRY_PATH", DOC_REGISTRY_PATH)
    docs_dir = get_pipeline_attr("DOCS_DIRECTORY", DOCS_DIRECTORY)

    logger.info("启用增量索引模式")

    try:
        pipeline.vectordb = pipeline._load_existing_db(chroma_path, "chunk 级")
        pipeline.doc_db = pipeline._load_existing_db(doc_db_path, "文档级")
    except Exception as e:
        logger.warning(f"加载向量库失败: {e}，回退全量重建")
        return False

    try:
        registry = DocumentRegistry(registry_path)
    except Exception as e:
        logger.warning(f"注册表初始化失败: {e}，回退全量重建")
        return False

    try:
        pipeline._registry_snapshot = {
            p: dict(r) for p, r in registry.list_all().items()
        }
    except Exception:
        pipeline._registry_snapshot = {}
        logger.warning("registry 快照失败（若触发全量重建将无法回填历史字段）", exc_info=True)

    try:
        from backend.rag.indexing.processing_lineage_pg import (
            get_processing_lineage_repository,
        )
        indexer = IncrementalIndexer(
            docs_dir=docs_dir,
            vectordb=pipeline.vectordb,
            doc_db=pipeline.doc_db,
            embedding=pipeline.embedding,
            registry=registry,
            kb_id="default",
            processing_lineage_repository=get_processing_lineage_repository(),
        )
        result = indexer.sync()
        logger.info(f"增量索引: {result}")
        return True
    except Exception as e:
        logger.warning(
            f"增量索引失败（{type(e).__name__}: {e}），将回退全量重建；"
            f"如为 NameError 请检查 indexer 变量作用域",
            exc_info=True,
        )
        if 'registry' in locals():
            try:
                registry.clear()
            except Exception:
                logger.warning("registry 清理失败", exc_info=True)
        return False


def load_existing_db(pipeline: RAGPipeline, db_path: str, db_type: str):
    """加载已有向量库（不做版本检查，不创建）。"""
    store_cls = get_pipeline_attr("PgVectorKnowledgeStore", PgVectorKnowledgeStore)
    db = store_cls(
        persist_directory=db_path, embedding_function=pipeline.embedding,
    )
    logger.info(f"加载已有{db_type}向量库: {db_path}")
    return db


def load_or_create_db(pipeline: RAGPipeline, db_path, create_fn, db_type):
    if not pipeline._need_rebuild(db_path):
        return pipeline._load_existing_db(db_path, db_type)
    pipeline._rebuild_db(db_path)
    db = create_fn()
    logger.info(f"创建新{db_type}向量库: {db_path}")
    return db


def sync_registry_after_full_rebuild(pipeline: RAGPipeline) -> None:
    """全量重建后将所有文档信息写入 registry，下次启动走增量。"""
    from backend.rag.indexing.doc_registry import DocumentRegistry
    from backend.rag.indexing.indexer import IncrementalIndexer

    registry_path = get_pipeline_attr("DOC_REGISTRY_PATH", DOC_REGISTRY_PATH)
    docs_dir = get_pipeline_attr("DOCS_DIRECTORY", DOCS_DIRECTORY)
    derive_fn = get_pipeline_attr("derive_doc_id_from_path", derive_doc_id_from_path)

    try:
        registry = DocumentRegistry(registry_path)
    except Exception as e:
        logger.warning(f"无法初始化 registry: {e}")
        return
    snapshot = getattr(pipeline, "_registry_snapshot", None)
    if not snapshot:
        try:
            snapshot = {p: dict(r) for p, r in registry.list_all().items()}
        except Exception:
            snapshot = {}
    registry.clear()

    from backend.rag.indexing.processing_lineage_pg import (
        get_processing_lineage_repository,
    )
    indexer = IncrementalIndexer(
        docs_dir=docs_dir,
        vectordb=pipeline.vectordb,
        doc_db=pipeline.doc_db,
        embedding=pipeline.embedding,
        registry=registry,
        kb_id="default",
        processing_lineage_repository=get_processing_lineage_repository(),
    )
    disk_files = indexer._scan_disk()

    for file_path, (file_hash, _, _) in disk_files.items():
        kb_id = indexer._derive_kb_id(file_path)
        snap = snapshot.get(file_path) or {}
        doc_id = snap.get("doc_id") or derive_fn(file_path, docs_dir)

        try:
            chunk_data = pipeline.vectordb.get(where={"file_path": file_path})
            chunk_ids = chunk_data.get("ids", [])
        except Exception:
            logger.warning("ChromaDB chunk 数据读取失败", exc_info=True)
            chunk_ids = []

        try:
            from backend.rag.indexing.chunk_store import get_chunk_store
            chunk_docs = chunk_data.get("documents") or []
            chunk_metas = chunk_data.get("metadatas") or [{}] * len(chunk_docs)
            cs = get_chunk_store()
            cs.delete_by_doc_id(doc_id)
            cs.insert_batch(doc_id, [
                {
                    "chunk_index": i,
                    "content": (chunk_docs[i] or "") if i < len(chunk_docs) else "",
                    "keywords": (chunk_metas[i].get("chunk_keywords", "") if i < len(chunk_metas) else ""),
                    "llm_keywords": "",
                    "llm_model": "",
                    "section_title": (chunk_metas[i].get("section_title", "") if i < len(chunk_metas) else ""),
                    "doc_type": (chunk_metas[i].get("doc_type", "general") if i < len(chunk_metas) else "general"),
                    "kb_id": kb_id,
                    "department": "general",
                    "simulated_questions": (chunk_metas[i].get("simulated_questions", []) if i < len(chunk_metas) else []),
                }
                for i in range(len(chunk_ids))
            ])
        except Exception as e:
            logger.warning(f"[Pipeline] 全量重建写 chunk_store 失败 (doc_id={doc_id}): {e}")

        doc_db_id = ""
        try:
            doc_data = pipeline.doc_db.get(where={"doc_id": doc_id})
            doc_ids = doc_data.get("ids", [])
            doc_db_id = doc_ids[0] if doc_ids else ""
        except Exception:
            logger.warning("doc_db 元数据读取失败", exc_info=True)

        registry.register(
            file_path=file_path,
            doc_id=doc_id,
            file_hash=file_hash,
            kb_id=kb_id,
            chunk_ids=chunk_ids,
            doc_db_id=doc_db_id,
            metadata={
                "doc_type": snap.get("doc_type", "general"),
                "minhash_sig": snap.get("minhash_sig", ""),
                "near_dup_id": snap.get("near_dup_id", ""),
                "summary": snap.get("summary", ""),
                "keywords": snap.get("keywords", ""),
                "business_domain": snap.get("business_domain", ""),
            },
        )
        restore_snapshot_fields(registry, file_path, snap)

    registered = set(disk_files.keys())
    for p, row in snapshot.items():
        if p in registered or row.get("status") in ("deleted", "", None):
            continue
        try:
            registry.register(
                file_path=p,
                doc_id=row.get("doc_id", ""),
                file_hash=row.get("file_hash", ""),
                kb_id=row.get("kb_id", ""),
                chunk_ids=row.get("chunk_ids") or [],
                doc_db_id=row.get("doc_db_id", ""),
                metadata={
                    "doc_type": row.get("doc_type", "general"),
                    "minhash_sig": row.get("minhash_sig", ""),
                    "near_dup_id": row.get("near_dup_id", ""),
                    "summary": row.get("summary", ""),
                    "keywords": row.get("keywords", ""),
                    "business_domain": row.get("business_domain", ""),
                },
            )
            restore_snapshot_fields(registry, p, row)
            logger.info(
                f"[Pipeline] 快照恢复离盘存量行: {os.path.basename(p)} "
                f"status={row.get('status')}"
            )
        except Exception as e:
            logger.warning(f"[Pipeline] 快照行恢复失败 ({p}): {e}")

    logger.info(f"Registry 同步完成: {registry.count()} 条记录")


def restore_snapshot_fields(registry, file_path: str, snap: dict) -> None:
    """回填快照中的非重建产物字段。"""
    if not snap:
        return
    try:
        status = snap.get("status")
        if status and status != "active":
            registry.update_status(file_path, status)
        sig = snap.get("minhash_sig")
        if sig:
            registry.update_fields(file_path, {"minhash_sig": sig})
    except Exception as e:
        logger.warning(f"[Pipeline] registry 快照回填失败 ({file_path}): {e}")


def init_retrievers(pipeline: RAGPipeline) -> None:
    custom_ret_cls = get_pipeline_attr("CustomRetriever", CustomRetriever)
    bm25_k = int(get_pipeline_attr("BM25_CANDIDATE_K", BM25_CANDIDATE_K))

    pipeline.chunk_retriever = custom_ret_cls(pipeline.vectordb)
    read_only = getattr(pipeline, "mode", "index") in {"runtime", "evaluation"}

    from backend.config.rag import FULLTEXT_ENGINE
    if FULLTEXT_ENGINE == "pg_gin":
        from backend.rag.retrieval.pg_fulltext_retriever import PGFullTextRetriever
        col = str(
            getattr(pipeline.vectordb, "_collection", None)
            or getattr(pipeline.vectordb, "_collection_name", None)
            or "chroma"
        )
        pipeline.bm25 = PGFullTextRetriever(collection=col, k=bm25_k)
        pipeline.bm25_store = None
        logger.info(f"[RAG] 启用 PostgreSQL GIN 毫秒级增量全文检索 (collection={col})")
    else:
        pipeline._init_legacy_bm25_retriever(read_only=read_only)

    pipeline.person_index = pipeline._build_person_index()
    pipeline._init_rag_chain()


def init_rag_chain(pipeline: RAGPipeline) -> None:
    """初始化 RAGChain 及代次热刷新状态。"""
    enable_mem = bool(get_pipeline_attr("ENABLE_MEMORY", ENABLE_MEMORY))
    if enable_mem:
        from backend.memory import memory_manager
        _mem = memory_manager
    else:
        _mem = None
    rag_chain_cls = get_pipeline_attr("RAGChain", RAGChain)
    pipeline.lc_chain = rag_chain_cls(
        doc_db=pipeline.doc_db,
        vectordb=pipeline.vectordb,
        chunk_retriever=pipeline.chunk_retriever,
        bm25=pipeline.bm25,
        person_index=pipeline.person_index,
        memory_manager=_mem,
    )
    bm25_store = getattr(pipeline, "bm25_store", None)
    published_generation = getattr(bm25_store, "published_generation", None) if bm25_store else None
    pipeline._loaded_bm25_generation = (
        published_generation() if callable(published_generation) else ""
    )
    pipeline._refresh_lock = threading.Lock()
    pipeline.is_index_stale = False
    logger.info(
        f"[RAG] 检索索引代次已记录: {pipeline._loaded_bm25_generation[:12] or '∅'}"
    )
