"""RAG Pipeline 单例管理与运行时状态。"""
from __future__ import annotations

import sys
import threading as _threading
import time as _time
from typing import TYPE_CHECKING, Any

from backend.rag.pipeline_modules.models import PipelineNotReadyError
from backend.shared.logger import logger

if TYPE_CHECKING:
    from backend.rag.pipeline import RAGPipeline

_pipeline_lock = _threading.Lock()
_pipeline_singleton: Any = None
_pipeline_init_error: str | None = None
_pipeline_initializing: bool = False
_pipeline_last_init_failure_at: float = 0.0
_PIPELINE_INIT_RETRY_BACKOFF_SECONDS = 30


def _host_mod():
    return sys.modules.get("backend.rag.pipeline")


def _get_state_var(name: str, fallback: Any) -> Any:
    mod = _host_mod()
    if mod is not None and hasattr(mod, name):
        return getattr(mod, name)
    return fallback


def _set_state_var(name: str, value: Any) -> None:
    globals()[name] = value
    mod = _host_mod()
    if mod is not None:
        setattr(mod, name, value)


def get_local_pipeline(pipeline_cls: Any = None) -> RAGPipeline:
    """惰性初始化本地 RAGPipeline 单例（线程安全，可能阻塞数十分钟）。"""
    mod = _host_mod()
    active_cls = getattr(mod, "RAGPipeline", pipeline_cls) if mod is not None else pipeline_cls
    singleton = _get_state_var("_pipeline_singleton", _pipeline_singleton)
    if singleton is None:
        lock = _get_state_var("_pipeline_lock", _pipeline_lock)
        with lock:
            singleton = _get_state_var("_pipeline_singleton", _pipeline_singleton)
            if singleton is None:
                init_error = _get_state_var("_pipeline_init_error", _pipeline_init_error)
                last_fail_at = float(
                    _get_state_var("_pipeline_last_init_failure_at", _pipeline_last_init_failure_at) or 0.0
                )
                backoff = float(
                    _get_state_var("_PIPELINE_INIT_RETRY_BACKOFF_SECONDS", _PIPELINE_INIT_RETRY_BACKOFF_SECONDS)
                )
                if init_error is not None:
                    if (_time.monotonic() - last_fail_at) < backoff:
                        raise PipelineNotReadyError(
                            f"RAG 服务不可用（退避窗口内）: {init_error}")
                    logger.warning("[pipeline] 上次初始化失败已过退避窗口，重新尝试初始化")
                    _set_state_var("_pipeline_init_error", None)
                _set_state_var("_pipeline_initializing", True)
                try:
                    singleton = active_cls(mode="runtime")
                    _set_state_var("_pipeline_singleton", singleton)
                    _set_state_var("_pipeline_init_error", None)
                    logger.info("[pipeline] RAGPipeline 单例初始化成功")
                except Exception as e:
                    _set_state_var("_pipeline_init_error", str(e))
                    _set_state_var("_pipeline_last_init_failure_at", _time.monotonic())
                    logger.error(f"[pipeline] RAGPipeline 初始化失败: {e}")
                finally:
                    _set_state_var("_pipeline_initializing", False)
    singleton = _get_state_var("_pipeline_singleton", _pipeline_singleton)
    init_error = _get_state_var("_pipeline_init_error", _pipeline_init_error)
    if init_error is not None and singleton is None:
        raise PipelineNotReadyError(f"RAG 服务不可用（重试中）: {init_error}")
    return singleton


def get_rag_pipeline(pipeline_cls: Any = None):
    """RAG pipeline 统一入口。"""
    from backend.config.rag import RAG_MODE
    if RAG_MODE == "remote":
        from backend.rag.client import get_rag_proxy
        return get_rag_proxy()
    mod = _host_mod()
    local_fn = getattr(mod, "_get_local_pipeline", None) if mod is not None else None
    if callable(local_fn):
        return local_fn()
    return get_local_pipeline(pipeline_cls)


def get_local_pipeline_state() -> dict:
    """本地单例状态 —— 不触碰 _pipeline_lock，可在事件循环线程安全调用。"""
    current_singleton = _get_state_var("_pipeline_singleton", _pipeline_singleton)
    current_initializing = _get_state_var("_pipeline_initializing", _pipeline_initializing)
    current_error = _get_state_var("_pipeline_init_error", _pipeline_init_error)

    if current_singleton is not None:
        return {"state": "ready"}
    if current_initializing:
        return {"state": "initializing", "message": "RAG 管道初始化中（含索引同步），请稍后重试"}
    if current_error is not None:
        return {"state": "error", "error": current_error}
    return {"state": "not_started"}


def get_rag_pipeline_state() -> dict:
    """非阻塞状态查询（供 deps.get_rag_status 等使用）。"""
    from backend.config.rag import RAG_MODE
    if RAG_MODE == "remote":
        from backend.config.rag import RAG_SERVICE_URL
        return {"state": "remote", "endpoint": RAG_SERVICE_URL}
    mod = _host_mod()
    local_state_fn = getattr(mod, "_get_local_pipeline_state", None) if mod is not None else None
    if callable(local_state_fn):
        return local_state_fn()
    return get_local_pipeline_state()
