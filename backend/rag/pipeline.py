"""RAG 管道 — 主入口门面。

架构解耦说明：
  底层复杂逻辑已物理拆解至 backend.rag.pipeline_modules 专职子包：
  - models: AskOutcome 数据模型与 PipelineNotReadyError 异常
  - store_builder: 存储准备、全量/增量向量索引构建与检索器装配
  - index_manager: BM25 索引管理、语料重建、人名倒排与一致性审计
  - qa_orchestrator: 问答编排、上下文注入、多库路由、缓存读写与会话跟踪
  - retrieval_service: 知识与文档检索、权限范围约束与上下文组装
  - singleton: 线程安全单例与异步非阻塞运行时状态检查
  - compat: 存量测试 monkeypatch 穿透与兼容辅助
  本模块作为 100% 向后兼容门面，对外统一重新导出所有符号与 RAGPipeline 接口。
"""
from __future__ import annotations

import os
from collections import OrderedDict
from collections.abc import Iterable

# R-P0-1（Windows 原生库加载顺序加固）：必须在原生库前预导入
try:
    import langchain_text_splitters  # noqa: F401
except Exception:  # pragma: no cover
    pass

from backend.config import (
    BM25_CANDIDATE_K,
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
)
from backend.infra.async_utils import run_async as _run_async
from backend.observability.resource import resource_monitor
from backend.rag.base import CustomRetriever
from backend.rag.chain import RAGChain
from backend.rag.embedding_singleton import get_embedding
from backend.rag.indexing.doc_id import derive_doc_id_from_path
from backend.rag.pipeline_modules import (
    AskOutcome,
    PipelineNotReadyError,
)
from backend.rag.pipeline_modules import index_manager as _im
from backend.rag.pipeline_modules import qa_orchestrator as _qa
from backend.rag.pipeline_modules import retrieval_service as _rs
from backend.rag.pipeline_modules import singleton as _singleton
from backend.rag.pipeline_modules import store_builder as _sb
from backend.rag.preprocessing.loader import load_documents_from_directory
from backend.rag.preprocessing.metadata import build_all_metadata_async
from backend.rag.retrieval.bm25_store import (
    BM25_META_VERSION,
    BM25Store,
    compute_content_hash,
    compute_content_hash_unordered,
    compute_vector_manifest_hash,
    source_files_out_of_sync,
)
from backend.rag.vectorstore.pgvector_store import PgVectorKnowledgeStore

os.environ['HF_HUB_OFFLINE'] = '1'
os.environ['TRANSFORMERS_OFFLINE'] = '1'

__all__ = [
    "AskOutcome",
    "BM25_CANDIDATE_K",
    "BM25_META_VERSION",
    "BM25Store",
    "CHROMA_PATH",
    "CustomRetriever",
    "DOCS_DIRECTORY",
    "DOC_DB_PATH",
    "DOC_REGISTRY_PATH",
    "EMBEDDING_MODEL_PATH",
    "ENABLE_INCREMENTAL_INDEX",
    "ENABLE_MEMORY",
    "ENABLE_RESOURCE_MONITOR",
    "OVERALL_REQUEST_TIMEOUT",
    "PgVectorKnowledgeStore",
    "PipelineNotReadyError",
    "RAGChain",
    "RAGPipeline",
    "RAG_ANSWER_CACHE_ENABLED",
    "_get_local_pipeline",
    "_get_local_pipeline_state",
    "_run_async",
    "build_all_metadata_async",
    "compute_content_hash",
    "compute_content_hash_unordered",
    "compute_vector_manifest_hash",
    "derive_doc_id_from_path",
    "get_embedding",
    "get_rag_pipeline",
    "get_rag_pipeline_state",
    "load_documents_from_directory",
    "resource_monitor",
    "source_files_out_of_sync",
]


class RAGPipeline:
    """RAG 管道高层门面，统一编排向量检索、BM25 全文检索、权限控制与问答链。"""

    _SEEN_SESSIONS_MAX = 10000
    _VALID_MODES = frozenset({"index", "runtime", "evaluation"})
    _person_to_doc_cache: dict[str, list[str]] = {}

    def __init__(self, mode: str = "index", *, auto_sync: bool = True):
        if mode not in self._VALID_MODES:
            raise ValueError(
                f"RAGPipeline mode 必须是 {sorted(self._VALID_MODES)}，实际为 {mode!r}"
            )
        self.mode = mode
        self.auto_sync = bool(auto_sync)
        self.vectordb = None
        self.doc_db = None
        self.chunk_retriever = None
        self._seen_sessions: OrderedDict[str, None] = OrderedDict()
        self.bm25 = None
        self.bm25_store = None
        self._person_to_doc_cache = {}
        self.last_answer_meta: dict = {}
        self._init()

    def _mark_session_seen(self, session_id: str) -> None:
        _qa.mark_session_seen(self, session_id)

    def _session_has_history(
        self, session_id: str, *, user_id: str = "", tenant_id: str = "",
    ) -> bool:
        return _qa.session_has_history(self, session_id, user_id=user_id, tenant_id=tenant_id)

    def _init(self):
        _sb.init_pipeline(self)

    def _prepare_documents(self):
        _sb.prepare_documents(self)

    def _ensure_docs_loaded(self):
        _sb.ensure_docs_loaded(self)

    def _prepare_vector_store(self):
        _sb.prepare_vector_store(self)

    def _prepare_retrievers(self):
        _sb.prepare_retrievers(self)

    def _load_and_chunk(self):
        _sb.load_and_chunk(self)

    def _build_doc_index(self):
        _sb.build_doc_index(self)

    def _build_metadata(self):
        _sb.build_metadata(self)

    def _init_embedding(self):
        _sb.init_embedding(self)

    def _init_vector_dbs_full(self):
        _sb.init_vector_dbs_full(self)

    def _init_vector_dbs_incremental(self) -> bool:
        return _sb.init_vector_dbs_incremental(self)

    def _load_existing_db(self, db_path: str, db_type: str):
        return _sb.load_existing_db(self, db_path, db_type)

    def _load_or_create_db(self, db_path, create_fn, db_type):
        return _sb.load_or_create_db(self, db_path, create_fn, db_type)

    def _sync_registry_after_full_rebuild(self):
        _sb.sync_registry_after_full_rebuild(self)

    @staticmethod
    def _restore_snapshot_fields(registry, file_path: str, snap: dict) -> None:
        _sb.restore_snapshot_fields(registry, file_path, snap)

    def _init_retrievers(self):
        _sb.init_retrievers(self)

    def _init_rag_chain(self):
        _sb.init_rag_chain(self)

    def _init_legacy_bm25_retriever(self, read_only: bool = False) -> None:
        _im.init_legacy_bm25_retriever(self, read_only=read_only)

    def remove_documents_from_bm25(self, doc_ids: list[str], file_paths: list[str] | None = None) -> None:
        _im.remove_documents_from_bm25(self, doc_ids, file_paths=file_paths)

    def _build_bm25_corpus_from_vectorstore(self) -> list:
        return _im.build_bm25_corpus_from_vectorstore(self)

    def ensure_retrieval_index_fresh(self) -> None:
        _im.ensure_retrieval_index_fresh(self)

    def refresh_bm25_from_store(self) -> None:
        _im.refresh_bm25_from_store(self)

    def refresh_person_index(self) -> None:
        _im.refresh_person_index(self)

    def check_consistency(self):
        return _im.check_consistency(self)

    @staticmethod
    def _need_rebuild(db_path: str) -> bool:
        return _im.need_rebuild(db_path)

    @staticmethod
    def _rebuild_db(db_path: str) -> None:
        _im.rebuild_db(db_path)

    def _build_person_index(self):
        return _im.build_person_index(self)

    def ask(
        self, question: str, session_id: str = "default",
        kb_id: str = "default", kb_ids: list[str] | None = None,
        subject_type: str = "", department: str = "",
        permissions: Iterable[str] | None = None,
        user_id: str = "", tenant_id: str = "",
        roles: tuple[str, ...] = (), persist_memory: bool = True,
    ) -> str:
        return _qa.ask(
            self, question, session_id=session_id, kb_id=kb_id, kb_ids=kb_ids,
            subject_type=subject_type, department=department,
            permissions=permissions, user_id=user_id, tenant_id=tenant_id,
            roles=roles, persist_memory=persist_memory,
        )

    def ask_result(
        self, question: str, session_id: str = "default",
        kb_id: str = "default", kb_ids: list[str] | None = None,
        subject_type: str = "", department: str = "",
        permissions: Iterable[str] | None = None,
        user_id: str = "", tenant_id: str = "",
        roles: tuple[str, ...] = (), persist_memory: bool = True,
    ) -> AskOutcome:
        return _qa.ask_result(
            self, question, session_id=session_id, kb_id=kb_id, kb_ids=kb_ids,
            subject_type=subject_type, department=department,
            permissions=permissions, user_id=user_id, tenant_id=tenant_id,
            roles=roles, persist_memory=persist_memory,
        )

    def _ask_inner(
        self, question: str, session_id: str = "default",
        kb_id: str = "default", kb_ids: list[str] | None = None,
        subject_type: str = "", department: str = "",
        permissions: Iterable[str] | None = None,
        user_id: str = "", tenant_id: str = "",
        roles: tuple[str, ...] = (), persist_memory: bool = True,
    ) -> tuple[str, dict]:
        return _qa.ask_inner(
            self, question, session_id=session_id, kb_id=kb_id, kb_ids=kb_ids,
            subject_type=subject_type, department=department,
            permissions=permissions, user_id=user_id, tenant_id=tenant_id,
            roles=roles, persist_memory=persist_memory,
        )

    def _prepare_context(
        self, kb_id: str, question: str, kb_ids: list[str] | None = None,
        subject_type: str = "", department: str = "",
        permissions: Iterable[str] | None = None,
        user_id: str = "", tenant_id: str = "",
        roles: tuple[str, ...] = (),
    ):
        _qa.prepare_context(
            self, kb_id, question, kb_ids=kb_ids,
            subject_type=subject_type, department=department,
            permissions=permissions, user_id=user_id, tenant_id=tenant_id,
            roles=roles,
        )

    def _check_resources(self) -> bool:
        return _qa.check_resources()

    def _execute_chain(
        self, question: str, session_id: str, persist_memory: bool = True,
    ) -> str:
        return _qa.execute_chain(self, question, session_id=session_id, persist_memory=persist_memory)

    def _snapshot_answer_meta(self):
        _qa.snapshot_answer_meta(self)

    def _check_answer_cache(self, question: str, kb_id: str) -> dict | None:
        return _qa.check_answer_cache(self, question, kb_id)

    def _write_answer_cache(
        self, question: str, kb_id: str, answer: str, meta: dict | None = None,
    ) -> None:
        _qa.write_answer_cache(self, question, kb_id, answer, meta=meta)

    @staticmethod
    def _is_rejection(answer: str) -> bool:
        return _qa.is_rejection(answer)

    @staticmethod
    def _authorization_scope(identity) -> str:
        return _qa.authorization_scope(identity)

    def retrieve_documents(
        self, question: str, kb_id: str = "default", top_k: int = 5,
        subject_type: str = "", department: str = "",
        permissions: Iterable[str] | None = None, roles: tuple[str, ...] = (),
        *, candidate_k: int | None = None, tenant_id: str = "",
    ) -> list:
        return _rs.retrieve_documents(
            self, question, kb_id=kb_id, top_k=top_k,
            subject_type=subject_type, department=department,
            permissions=permissions, roles=roles,
            candidate_k=candidate_k, tenant_id=tenant_id,
        )

    @staticmethod
    def _constrain_filter_to_authorized(
        mf: dict | None, authorized: set[str] | list[str] | None
    ) -> dict:
        return _rs.constrain_filter_to_authorized(mf, authorized)

    def retrieve_knowledge(
        self, question: str, kb_id: str = "default", top_k: int = 3,
        subject_type: str = "", department: str = "",
        permissions: Iterable[str] | None = None, roles: tuple[str, ...] = (),
        *, system_subject: str = "", tenant_id: str = "",
    ) -> str:
        return _rs.retrieve_knowledge(
            self, question, kb_id=kb_id, top_k=top_k,
            subject_type=subject_type, department=department,
            permissions=permissions, roles=roles,
            system_subject=system_subject, tenant_id=tenant_id,
        )

    @staticmethod
    def _doc_matches_filter(meta: dict, mf: dict | None) -> bool:
        return _rs.doc_matches_filter(meta, mf)

    def _cleanup(self):
        _rs.cleanup_context()


# ── 单例管理与运行时状态（兼容存量模块级 patch） ──
_pipeline_lock = _singleton._pipeline_lock
_pipeline_singleton: RAGPipeline | None = None
_pipeline_init_error: str | None = None
_pipeline_initializing: bool = False
_pipeline_last_init_failure_at: float = 0.0
_PIPELINE_INIT_RETRY_BACKOFF_SECONDS = _singleton._PIPELINE_INIT_RETRY_BACKOFF_SECONDS


def _get_local_pipeline() -> RAGPipeline:
    return _singleton.get_local_pipeline(RAGPipeline)


def get_rag_pipeline():
    return _singleton.get_rag_pipeline(RAGPipeline)


def _get_local_pipeline_state() -> dict:
    return _singleton.get_local_pipeline_state()


def get_rag_pipeline_state() -> dict:
    return _singleton.get_rag_pipeline_state()
