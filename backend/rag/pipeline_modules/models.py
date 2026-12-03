"""RAG Pipeline 数据模型与异常类。"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class AskOutcome:
    """单次问答的请求级结果（2026-09-23 D1-6）。

    answer/sources/answer_meta 随返回值带回，调用方不再从 RAGChain /
    RAGPipeline 单例实例属性读取——并发请求下后者互相覆盖串扰
    （A 的响应可能带 B 的 sources）。
    """
    answer: str
    sources: list = None
    answer_meta: dict = None
    citation_evidence: list = None

    def __post_init__(self):
        self.sources = list(self.sources or [])
        self.answer_meta = dict(self.answer_meta or {})
        self.citation_evidence = list(self.citation_evidence or [])


class PipelineNotReadyError(RuntimeError):
    """RAGPipeline 尚未就绪（初始化失败后的退避窗口内）。

    TD-16（2026-10-03）：专用类型供任务错误分类器识别为可重试
    （service_unavailable）——此前裸 RuntimeError 被消息特征误分类为
    validation_error 终态，引擎重启竞态下索引任务一次失败即终败、
    只能手动重启容器。
    """
