"""RAG Pipeline 知识与文档检索服务。"""
from __future__ import annotations

import time as _time
from collections.abc import Iterable
from typing import TYPE_CHECKING

from backend.shared.logger import logger

if TYPE_CHECKING:
    from backend.rag.pipeline import RAGPipeline


def retrieve_documents(
    pipeline: RAGPipeline,
    question: str,
    kb_id: str = "default",
    top_k: int = 5,
    subject_type: str = "",
    department: str = "",
    permissions: Iterable[str] | None = None,
    roles: tuple[str, ...] = (),
    *,
    candidate_k: int | None = None,
    tenant_id: str = "",
) -> list:
    """授权检索的文档级出口（/rag/search 消费）。"""
    t0 = _time.monotonic()
    pipeline.ensure_retrieval_index_fresh()
    pipeline._prepare_context(
        kb_id, question,
        subject_type=subject_type, department=department,
        permissions=permissions, roles=roles, tenant_id=tenant_id,
    )
    try:
        try:
            from backend.rag.context import get_context
            mf = dict(get_context().metadata_filter or {})
            user_permissions = get_context().identity.permissions
            eff_roles = tuple(getattr(get_context().identity, "roles", ()) or ())
        except Exception:
            mf, user_permissions, eff_roles = {}, None, ()

        from backend.rag.authz import retrieval_authorized_kbs
        authorized = retrieval_authorized_kbs(
            subject_type, department, roles=eff_roles)
        mf = pipeline._constrain_filter_to_authorized(mf, authorized)
        effective_tenant_id = str(tenant_id or "").strip()
        if not effective_tenant_id:
            try:
                from backend.rag.context import get_context
                effective_tenant_id = str(
                    get_context().identity.tenant_id or ""
                ).strip()
            except Exception:
                effective_tenant_id = ""
        effective_tenant_id = effective_tenant_id or "default"
        if effective_tenant_id:
            mf["tenant_id"] = effective_tenant_id

        from backend.rag.retrieval.review_filter import get_review_blocked_doc_ids
        review_blocked = get_review_blocked_doc_ids()

        kb_scope = (
            {k: v for k, v in (mf or {}).items()
             if k in ("kb_id", "$or", "tenant_id")}
            or None
        )

        candidate_mode = candidate_k is not None
        result_limit = max(top_k, int(candidate_k or top_k))
        vector_limit = result_limit if candidate_mode else max(top_k * 2, top_k)
        vector_docs: list = []
        sparse_docs: list = []

        def _keep(doc) -> bool:
            meta = getattr(doc, "metadata", {}) or {}
            if authorized is not None and meta.get("kb_id") not in authorized:
                return False
            if effective_tenant_id and str(meta.get("tenant_id") or "default") != effective_tenant_id:
                return False
            if review_blocked and meta.get("doc_id") in review_blocked:
                return False
            from backend.rag.permissions import filter_documents_by_permission
            return bool(filter_documents_by_permission([doc], user_permissions))

        def _vec(filt):
            return pipeline.chunk_retriever.vectordb.similarity_search_with_score(
                question, k=vector_limit, filter=filt or None)

        try:
            vec = _vec(mf)
            if not vec and mf and kb_scope and kb_scope != mf:
                logger.info(
                    "[RAG.search] 全量过滤 0 命中，放宽 QueryAnalyzer "
                    f"维度重试（保留 kb 范围）: {kb_scope}")
                vec = _vec(kb_scope)
            if not vec and mf:
                vec = _vec({k: v for k, v in (mf or {}).items()
                            if k not in ("kb_id", "$or")} or None)
            for doc, dist in vec:
                if not _keep(doc):
                    continue
                doc.metadata["score"] = dist
                vector_docs.append(doc)
        except Exception as e:
            from backend.rag.vectorstore.pgvector_store import (
                IndexEmbeddingMismatchError,
            )
            if isinstance(e, IndexEmbeddingMismatchError):
                raise
            logger.warning(f"[RAG.search] 向量检索失败: {e}", exc_info=True)

        if pipeline.bm25 is not None:
            try:
                def _bm25_keep(doc, filt):
                    if not _keep(doc):
                        return False
                    return pipeline._doc_matches_filter(
                        getattr(doc, "metadata", {}), filt)
                kept = [d for d in pipeline.bm25.invoke(question)
                        if d.metadata.get("granularity") != "parent"
                        and _bm25_keep(d, mf or None)]
                if not kept and mf and kb_scope and kb_scope != mf:
                    logger.info(
                        "[RAG.search] BM25 全量过滤 0 命中，放宽重试"
                        f"（保留 kb 范围）: {kb_scope}")
                    kept = [d for d in pipeline.bm25.invoke(question)
                            if d.metadata.get("granularity") != "parent"
                            and _bm25_keep(d, kb_scope)]
                if not kept and mf:
                    kept = [d for d in pipeline.bm25.invoke(question)
                            if d.metadata.get("granularity") != "parent"
                            and _bm25_keep(d, None)]
                sparse_docs.extend(kept)
            except Exception as e:
                logger.warning(f"[RAG.search] BM25 检索失败: {e}", exc_info=True)

        from backend.rag.retrieval.candidate_pool import merge_candidate_docs
        results = merge_candidate_docs(
            vector_docs,
            sparse_docs,
            limit=result_limit if candidate_mode else top_k,
            interleave=candidate_mode,
        )
        from backend.rag.retrieval.review_filter import apply_review_visibility
        results = apply_review_visibility(
            results, allow_missing_doc_id=False,
            context="retrieve_documents")
        elapsed = _time.monotonic() - t0
        logger.info(
            f"[RAG.search] {len(results)} docs, {elapsed:.1f}s "
            f"(vector={len(vector_docs)}, bm25={len(sparse_docs)}, "
            f"candidate_mode={candidate_mode}, "
            f"authorized={'yes' if authorized is not None else 'off'})"
        )
        return results[:result_limit if candidate_mode else top_k]
    finally:
        pipeline._cleanup()


def constrain_filter_to_authorized(
    mf: dict | None, authorized: set[str] | list[str] | None
) -> dict:
    """把 metadata_filter 的 kb 范围与授权集合求交（只能收窄）。"""
    if authorized is None:
        return dict(mf or {})
    from backend.rag.retrieval.retrievers import _scope_kb_filter
    return _scope_kb_filter(dict(mf or {}), set(authorized))


def retrieve_knowledge(
    pipeline: RAGPipeline,
    question: str,
    kb_id: str = "default",
    top_k: int = 3,
    subject_type: str = "",
    department: str = "",
    permissions: Iterable[str] | None = None,
    roles: tuple[str, ...] = (),
    *,
    system_subject: str = "",
    tenant_id: str = "",
) -> str:
    """轻量检索：只检索不生成回答。"""
    if not (subject_type or department or roles or system_subject):
        raise ValueError(
            "retrieve_knowledge 拒绝空主体：用户链路请传 subject_type/department，"
            "内部系统调用请传 system_subject=<模块名>"
        )
    if system_subject:
        logger.info("[RAG] 内部系统检索 subject=%s kb=%s", system_subject, kb_id)
    t0 = _time.monotonic()
    pipeline.ensure_retrieval_index_fresh()
    pipeline._prepare_context(
        kb_id,
        question,
        subject_type=subject_type,
        department=department,
        permissions=permissions,
        roles=roles,
        tenant_id=tenant_id,
    )
    try:
        try:
            from backend.rag.context import get_context
            mf = get_context().metadata_filter
            user_permissions = get_context().identity.permissions
            eff_roles = tuple(getattr(get_context().identity, "roles", ()) or ())
            effective_tenant_id = str(
                tenant_id or get_context().identity.tenant_id or "default"
            ).strip()
        except Exception:
            mf = None
            user_permissions = None
            eff_roles = ()
            effective_tenant_id = str(tenant_id or "default").strip()

        mf = dict(mf or {})
        if effective_tenant_id:
            mf["tenant_id"] = effective_tenant_id

        from backend.rag.authz import retrieval_authorized_kbs
        from backend.rag.permissions import filter_documents_by_permission
        authorized = retrieval_authorized_kbs(
            subject_type, department, roles=eff_roles)
        if authorized is not None:
            mf = pipeline._constrain_filter_to_authorized(mf, authorized)

        from backend.rag.retrieval.review_filter import (
            ReviewVisibilityUnavailableError,
            apply_review_visibility,
            get_review_blocked_doc_ids,
        )
        review_blocked = get_review_blocked_doc_ids()

        chunks = []
        kb_scope = (
            {k: v for k, v in (mf or {}).items()
             if k in ("kb_id", "$or", "tenant_id")}
            or None
        )

        def _authorized(doc) -> bool:
            meta = getattr(doc, "metadata", {}) or {}
            if authorized is not None and meta.get("kb_id") not in authorized:
                return False
            if str(meta.get("tenant_id") or "default") != effective_tenant_id:
                return False
            if review_blocked and meta.get("doc_id") in review_blocked:
                return False
            return bool(filter_documents_by_permission([doc], user_permissions))

        try:
            bm25_results = pipeline.bm25.invoke(question)
            kept = [
                d for d in bm25_results
                if d.metadata.get("granularity") != "parent"
                and pipeline._doc_matches_filter(getattr(d, "metadata", {}), mf)
                and _authorized(d)
            ]
            if not kept and mf and kb_scope and kb_scope != mf:
                logger.info(
                    "[RAG.retrieve] BM25 全量过滤 0 命中，放宽 QueryAnalyzer "
                    f"维度重试（保留 kb 范围）: {kb_scope}")
                kept = [
                    d for d in bm25_results
                    if pipeline._doc_matches_filter(getattr(d, "metadata", {}), kb_scope)
                    and _authorized(d)
                ]
            visible = apply_review_visibility(
                kept, allow_missing_doc_id=False,
                context="retrieve_knowledge:bm25")
            for doc in visible:
                chunks.append(doc.page_content if hasattr(doc, 'page_content') else str(doc))
        except ReviewVisibilityUnavailableError:
            raise
        except Exception as e:
            logger.warning(f"[RAG.retrieve] BM25 检索失败，跳过: {e}", exc_info=True)

        def _vec_retrieve(filt):
            return pipeline.chunk_retriever.retrieve(
                question, k=top_k, metadata_filter=filt,
            )

        try:
            vec_results = _vec_retrieve(mf)
            if not vec_results and mf and kb_scope and kb_scope != mf:
                logger.info(
                    "[RAG.retrieve] 全量过滤 0 命中，放宽 QueryAnalyzer "
                    f"维度重试（保留 kb 范围）: {kb_scope}")
                vec_results = _vec_retrieve(kb_scope)
            allowed = []
            for doc in vec_results[:top_k]:
                if _authorized(doc):
                    allowed.append(doc)
            visible = apply_review_visibility(
                allowed, allow_missing_doc_id=False,
                context="retrieve_knowledge:vector")
            for doc in visible:
                content = doc.page_content if hasattr(doc, 'page_content') else str(doc)
                if content not in chunks:
                    chunks.append(content)
        except ReviewVisibilityUnavailableError:
            raise
        except Exception as e:
            from backend.rag.vectorstore.pgvector_store import (
                IndexEmbeddingMismatchError,
            )
            if isinstance(e, IndexEmbeddingMismatchError):
                logger.error(f"[RAG.retrieve] {e}")
                raise
            logger.warning(f"[RAG.retrieve] 向量检索失败，跳过: {e}", exc_info=True)

        elapsed = _time.monotonic() - t0
        logger.info(
            f"[RAG.retrieve] {len(chunks)} chunks, "
            f"{elapsed:.1f}s (skip LLM generation)"
        )

        if not chunks:
            return ""
        return "\n\n---\n\n".join(chunks[:top_k])
    finally:
        pipeline._cleanup()


def doc_matches_filter(meta: dict, mf: dict | None) -> bool:
    """按 Chroma where 表达式语义对单个文档 metadata 做匹配。"""
    if not mf:
        return True

    def match(cond, val) -> bool:
        if isinstance(cond, dict):
            if "$in" in cond:
                return val in cond["$in"]
            if "$eq" in cond:
                return val == cond["$eq"]
            if "$ne" in cond:
                return val != cond["$ne"]
            return True
        return val == cond

    def where(expr: dict) -> bool:
        for k, v in expr.items():
            if k == "$and":
                if not all(where(sub) for sub in v):
                    return False
            elif k == "$or":
                if not any(where(sub) for sub in v):
                    return False
            elif (
                k == "tenant_id" and v == "default"
                and k not in (meta or {})
            ):
                continue
            elif not match(v, (meta or {}).get(k)):
                return False
        return True

    return where(mf)


def cleanup_context() -> None:
    """清理 contextvars。"""
    from backend.rag.context import clear_context
    clear_context()
