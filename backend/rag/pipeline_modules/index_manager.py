"""RAG Pipeline BM25 与人名倒排索引管理。"""
from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING

from backend.config import BM25_CANDIDATE_K
from backend.rag.pipeline_modules.compat import get_pipeline_attr
from backend.rag.retrieval.bm25_store import (
    BM25_META_VERSION,
    BM25Store,
    compute_content_hash,
    compute_content_hash_unordered,
    compute_vector_manifest_hash,
    source_files_out_of_sync,
)
from backend.rag.vectorstore.pgvector_store import PgVectorKnowledgeStore
from backend.shared.logger import logger

if TYPE_CHECKING:
    from backend.rag.pipeline import RAGPipeline


def init_legacy_bm25_retriever(pipeline: RAGPipeline, read_only: bool = False) -> None:
    """旧版单机 rank_bm25 + pickle 持久化初始化逻辑。"""
    bm25_store_cls = get_pipeline_attr("BM25Store", BM25Store)
    bm25_k = int(get_pipeline_attr("BM25_CANDIDATE_K", BM25_CANDIDATE_K))
    bm25_meta_ver = get_pipeline_attr("BM25_META_VERSION", BM25_META_VERSION)
    out_of_sync_fn = get_pipeline_attr("source_files_out_of_sync", source_files_out_of_sync)
    content_hash_fn = get_pipeline_attr("compute_content_hash", compute_content_hash)
    unordered_hash_fn = get_pipeline_attr("compute_content_hash_unordered", compute_content_hash_unordered)
    manifest_hash_fn = get_pipeline_attr("compute_vector_manifest_hash", compute_vector_manifest_hash)

    bm25_store = bm25_store_cls(getattr(pipeline, "evaluation_bm25_dir", None))
    pipeline.bm25_store = bm25_store
    pipeline.bm25 = bm25_store.load(k=bm25_k)

    vectorstore_docs = pipeline._build_bm25_corpus_from_vectorstore()
    if not vectorstore_docs and read_only:
        if pipeline.bm25 is not None and bm25_store.doc_count() > 0:
            raise RuntimeError(
                f"{pipeline.mode} 模式只读索引不可用：向量库没有可用于 BM25 校验的 chunk"
            )
        logger.warning(
            f"[RAG] {pipeline.mode} 模式：向量库与 BM25 快照均为空（全新库冷启动），"
            "以空索引启动，首批文档发布后自动建立 BM25"
        )
    if vectorstore_docs:
        bm25_source = vectorstore_docs
    elif not read_only:
        pipeline._ensure_docs_loaded()
        bm25_source = pipeline.docs
    else:
        bm25_source = []
    bm25_snapshot_metadata = None
    if vectorstore_docs:
        bm25_snapshot_metadata = {
            "source": "vectorstore",
            "collection": str(
                getattr(pipeline.vectordb, "_collection", None)
                or getattr(pipeline.vectordb, "_collection_name", None)
                or "unknown"
            ),
            "vector_count": len(vectorstore_docs),
            "vector_set_hash": manifest_hash_fn(vectorstore_docs),
        }

    if read_only:
        if pipeline.bm25 is None:
            get_metadata = getattr(bm25_store, "get_metadata", None)
            meta = get_metadata() if bm25_source and callable(get_metadata) else {}
            if meta.get("version") and meta["version"] != bm25_meta_ver:
                logger.warning(
                    f"[RAG] BM25 bundle 版本 {meta.get('version')} != "
                    f"{bm25_meta_ver}，从 canonical 向量快照重建一次")
                pipeline.bm25 = bm25_store.build(
                    bm25_source, k=bm25_k,
                    metadata=bm25_snapshot_metadata)
        if pipeline.bm25 is None and vectorstore_docs:
            raise RuntimeError(
                f"{pipeline.mode} 模式只读索引不可用：BM25 索引不存在，请先执行 index/import_fixture"
            )

        def _snapshot_mismatch_reason() -> str:
            if bm25_store.is_stale:
                return "BM25 索引已过期（文档数为 0）"
            if out_of_sync_fn(pipeline.bm25.docs, bm25_source):
                return "BM25 与向量库文档集合不一致"
            get_md = getattr(bm25_store, "get_metadata", None)
            snap_meta = get_md() if callable(get_md) else {}
            expected = snap_meta.get("vector_set_hash")
            if expected and manifest_hash_fn(bm25_source) != expected:
                return "BM25 向量集合 hash 不匹配"
            ch = bm25_store.get_content_hash()
            if ch and ch != content_hash_fn(bm25_source):
                if (unordered_hash_fn(pipeline.bm25.docs)
                        != unordered_hash_fn(bm25_source)):
                    return "BM25 内容 hash 不匹配"
            return ""

        if vectorstore_docs:
            if _snapshot_mismatch_reason():
                logger.warning(
                    f"[RAG] {pipeline.mode} 模式只读快照校验失败"
                    f"（{_snapshot_mismatch_reason()}），从 canonical 向量快照"
                    "重建一次（N-1 自愈）")
                try:
                    pipeline.bm25 = bm25_store.build(
                        bm25_source, k=bm25_k,
                        metadata=bm25_snapshot_metadata)
                except Exception as exc:
                    logger.error(f"[RAG] 只读快照 N-1 自愈重建失败: {exc}")
            if _snapshot_mismatch_reason():
                raise RuntimeError(
                    f"[RAG] {pipeline.mode} 模式只读索引不可用：{_snapshot_mismatch_reason()}；"
                    "恢复：docker exec agent-rag-service-1 /opt/venv/bin/python "
                    "-m backend.scripts.rag_index_reconcile 对账后重启（N-1 自愈失败）"
                )
            content_hash = bm25_store.get_content_hash()
            logger.info(
                f"[RAG] {pipeline.mode} 模式加载只读 BM25 索引 "
                f"({bm25_store.doc_count()} 文档, hash={content_hash})"
            )
    elif pipeline.bm25 is None:
        logger.info("[RAG] BM25 索引不存在，全量重建...")
        pipeline.bm25 = bm25_store.build(
            bm25_source, k=bm25_k,
            metadata=bm25_snapshot_metadata,
        )
    elif bm25_store.is_stale:
        logger.info("[RAG] BM25 索引已过期（文档数为 0），重建...")
        pipeline.bm25 = bm25_store.build(
            bm25_source, k=bm25_k,
            metadata=bm25_snapshot_metadata,
        )
    elif out_of_sync_fn(pipeline.bm25.docs, bm25_source):
        logger.info("[RAG] BM25 索引与文档目录不一致（残留/缺失），重建...")
        pipeline.bm25 = bm25_store.build(
            bm25_source, k=bm25_k,
            metadata=bm25_snapshot_metadata,
        )
    elif bm25_store.get_content_hash() and bm25_store.get_content_hash() != content_hash_fn(bm25_source):
        logger.info("[RAG] BM25 索引内容 hash 不匹配（文档已修改），重建...")
        pipeline.bm25 = bm25_store.build(
            bm25_source, k=bm25_k,
            metadata=bm25_snapshot_metadata,
        )
    else:
        logger.info(
            f"[RAG] BM25 索引从磁盘加载成功 "
            f"({bm25_store.doc_count()} 文档, hash={bm25_store.get_content_hash()})，跳过重建"
        )


def remove_documents_from_bm25(pipeline: RAGPipeline, doc_ids: list[str], file_paths: list[str] | None = None) -> None:
    """运行时删除文档后，从 BM25 索引移除对应 chunk 并全量重建。"""
    if getattr(pipeline, "mode", "index") == "evaluation":
        raise RuntimeError("evaluation 模式禁止修改 BM25 索引")
    if not doc_ids or pipeline.bm25_store is None:
        return
    bm25_k = int(get_pipeline_attr("BM25_CANDIDATE_K", BM25_CANDIDATE_K))
    try:
        rebuild = getattr(type(pipeline.bm25_store), "rebuild_from_vectorstore", None)
        if callable(rebuild):
            rebuild(pipeline.bm25_store, pipeline.vectordb, k=bm25_k)
            pipeline.bm25 = pipeline.bm25_store.load(k=bm25_k)
        else:
            new_retriever = pipeline.bm25_store.remove_documents(
                doc_ids, k=bm25_k, file_paths=file_paths,
            )
            if new_retriever is not None:
                pipeline.bm25 = new_retriever
        logger.info(f"[RAG] BM25 已移除文档 {doc_ids} (file_paths={file_paths})")
    except Exception as e:
        logger.warning(f"[RAG] BM25 移除文档失败 ({doc_ids}): {e}")


def build_bm25_corpus_from_vectorstore(pipeline: RAGPipeline) -> list:
    """从 chunk 向量库读取全部文档，作为 BM25 重建语料。"""
    try:
        result = pipeline.vectordb.get()
        ids = result.get("ids") or []
        documents = result.get("documents") or []
        metadatas = result.get("metadatas") or []
        if not ids:
            return []
        from langchain_core.documents import Document
        docs = []
        for i, cid in enumerate(ids):
            text = documents[i] if i < len(documents) else ""
            meta = metadatas[i] if i < len(metadatas) else {}
            if text:
                docs.append(Document(page_content=text, metadata={**meta, "vector_id": cid}))
        skipped = len(ids) - len(docs)
        if skipped:
            logger.warning(f"[RAG] BM25 语料跳过 {skipped} 个空文本 chunk (向量库 {len(ids)} → BM25 {len(docs)})")
        logger.info(f"[RAG] 从向量库构建 BM25 语料: {len(docs)} chunks")
        return docs
    except Exception as e:
        logger.warning(f"[RAG] BM25 语料读取失败，回退 loader docs: {e}")
        return []


def ensure_retrieval_index_fresh(pipeline: RAGPipeline) -> None:
    """已发布索引代次检查 + 整组检索对象热替换。"""
    if getattr(pipeline, "bm25_store", None) is None or getattr(pipeline, "mode", "") != "runtime":
        return
    try:
        gen = pipeline.bm25_store.published_generation()
    except Exception:
        return
    if not gen or gen == getattr(pipeline, "_loaded_bm25_generation", ""):
        return
    lock = getattr(pipeline, "_refresh_lock", None)
    if lock is None:
        return
    bm25_k = int(get_pipeline_attr("BM25_CANDIDATE_K", BM25_CANDIDATE_K))
    with lock:
        gen = pipeline.bm25_store.published_generation()
        if not gen or gen == getattr(pipeline, "_loaded_bm25_generation", ""):
            return
        reloaded = pipeline.bm25_store.load(k=bm25_k)
        if reloaded is None:
            pipeline.is_index_stale = True
            logger.error(
                "[RAG] 已发布索引代次 %s 加载失败（校验/损坏），"
                "保留旧快照继续服务并显式标记 stale", gen[:12])
            return
        pipeline.bm25 = reloaded
        pipeline._person_to_doc_cache = {}
        pipeline.person_index = pipeline._build_person_index()
        chain = getattr(pipeline, "lc_chain", None)
        if chain is not None:
            chain.bm25 = pipeline.bm25
            chain.person_index = pipeline.person_index
            base = getattr(chain, "chunk_retriever_base", None)
            if base is not None:
                base.bm25 = pipeline.bm25
                base.person_index = pipeline.person_index
        pipeline._loaded_bm25_generation = gen
        pipeline.is_index_stale = False
        logger.info(
            f"[RAG] 检索索引已热刷新 generation={gen[:12]} "
            f"({pipeline.bm25_store.doc_count()} 文档)，整组引用已替换")


def refresh_bm25_from_store(pipeline: RAGPipeline) -> None:
    """刷新 BM25 与人名索引。"""
    if pipeline.bm25_store is None:
        return
    bm25_k = int(get_pipeline_attr("BM25_CANDIDATE_K", BM25_CANDIDATE_K))
    before = getattr(pipeline, "_loaded_bm25_generation", "")
    pipeline.ensure_retrieval_index_fresh()
    if getattr(pipeline, "_loaded_bm25_generation", "") == before and not pipeline.is_index_stale:
        reloaded = pipeline.bm25_store.load(k=bm25_k)
        if reloaded is not None:
            pipeline.bm25 = reloaded
            pipeline.refresh_person_index()
            logger.info(f"[RAG] BM25 已从磁盘刷新 ({pipeline.bm25_store.doc_count()} 文档)")
        else:
            logger.warning("[RAG] BM25 磁盘刷新失败，保持当前内存索引")


def refresh_person_index(pipeline: RAGPipeline) -> None:
    """清空并重建人名倒排索引。"""
    pipeline._person_to_doc_cache = {}
    pipeline.person_index = pipeline._build_person_index()
    if getattr(pipeline, "lc_chain", None) is not None:
        pipeline.lc_chain.person_index = pipeline.person_index


def check_consistency(pipeline: RAGPipeline):
    """审计 5 个存储之间的索引一致性。"""
    from backend.rag.indexing.consistency import IndexConsistencyChecker
    return IndexConsistencyChecker(pipeline).check()


def need_rebuild(db_path: str) -> bool:
    """纯查询：collection 内无向量行 = 需要重建。"""
    store_cls = get_pipeline_attr("PgVectorKnowledgeStore", PgVectorKnowledgeStore)
    store = store_cls(persist_directory=db_path, embedding_function=None)
    if store.count() > 0:
        logger.info(f"向量库已有数据（collection 非空）: {db_path}")
        return False
    logger.warning(f"向量库为空，需要重建: {db_path}")
    return True


def rebuild_db(db_path: str) -> None:
    """清空该 collection 全部向量行。"""
    store_cls = get_pipeline_attr("PgVectorKnowledgeStore", PgVectorKnowledgeStore)
    store = store_cls(persist_directory=db_path, embedding_function=None)
    cleared = store.clear()
    if cleared:
        logger.info(f"已清空旧向量库 collection（{cleared} 行）: {db_path}")


def build_person_index(pipeline: RAGPipeline):
    cache = getattr(pipeline, "_person_to_doc_cache", None)
    if cache:
        return cache

    logger.info("构建人名索引...")
    start_time = time.time()
    try:
        all_docs = pipeline.doc_db.get()
        person_index = {}
        for metadata in all_docs['metadatas']:
            doc_id = metadata.get('doc_id')
            person_names = metadata.get('person_names', [])
            if isinstance(person_names, str):
                person_names = json.loads(person_names) if person_names.startswith("[") else [person_names]
            for person in person_names:
                if person not in person_index:
                    person_index[person] = set()
                person_index[person].add(doc_id)
        pipeline._person_to_doc_cache = {
            person: list(doc_ids)
            for person, doc_ids in person_index.items()
        }
        elapsed = time.time() - start_time
        logger.info(f"人名索引构建完成: {len(pipeline._person_to_doc_cache)} 个, 耗时 {elapsed:.2f}s")
    except Exception as e:
        logger.error(f"人名索引构建失败: {e}")
        pipeline._person_to_doc_cache = {}
    return pipeline._person_to_doc_cache
