"""RAG Runner — 完整检索链路（无 LLM）。

链路: Doc检索 -> 关键词过滤 -> 人名匹配 -> BM25+RRF混合 -> Adaptive补全 -> CrossEncoder精排
不含 MultiQuery / HistoryAware / LLM 生成，needs_live=False 即可运行。

支持消融实验：kwargs["ablation_mode"] 可设为 vector_only / bm25_only /
hybrid / hybrid_rerank / hybrid_adaptive / full（默认）。
"""
from __future__ import annotations

import concurrent.futures
import json
import math
import os
import time
from collections import Counter
from contextvars import copy_context
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.evaluation.dataset.query_types import MULTI_HOP_QUERY_TYPES
from backend.evaluation.metrics import (
    answer_correctness_typed,
    context_noise_rate,
    faithfulness_claim_based,
    faithfulness_semantic,
    mrr,
    ndcg_at_k,
    precision_at_k,
    recall_at_k,
    stage_rerank_metrics,
    stage_retrieval_metrics,
)
from backend.evaluation.metrics.retrieval import scored_rerank_details
from backend.evaluation.models import EvalResult, TestCase
from backend.evaluation.registry import register_runner
from backend.evaluation.runners._common import (
    build_ablation_retriever,
    build_scope_metadata_filter,
    entities_all_present,
    extract_query_entities,
    gate_mode,
    get_full_retriever,
    init_rag_pipeline,
    match_by_snippet,
)
from backend.shared.jsonable import safe_jsonable as _safe_jsonable
from backend.shared.logger import logger

_ANSWERS_FILE: Path | None = None

# Stage1 doc 级探针默认 k；运行时可通过 stage1_probe_k 覆盖，避免固定值掩盖 scope 配置。
_DEFAULT_STAGE1_PROBE_K = 5


def _multi_hop_success(
    query_type: str,
    *,
    details: list[dict],
    expected_docs: list[str],
    expected_chunks: set[str],
    expected_snippets: list[str],
    actual_docs: list[str],
) -> float | None:
    """按审核过的证据片段计算多跳覆盖；旧题型仍可回退到文档/块级口径。"""
    if query_type not in MULTI_HOP_QUERY_TYPES | {"multi_doc", "reasoning"}:
        return None
    if expected_snippets:
        return match_by_snippet(details, expected_snippets)[1]
    if expected_chunks:
        actual_chunks = {str(item.get("chunk_id", "")) for item in details}
        return len(actual_chunks & expected_chunks) / len(expected_chunks)
    if expected_docs:
        return len(set(actual_docs) & set(expected_docs)) / len(set(expected_docs))
    return None


def _finish_eval_trace(
    trace: Any,
    *,
    answer: str,
    total_ms: int,
    error_stage: str = "",
    model: str = "",
    provider: str = "",
) -> None:
    """收尾并持久化单条 RAG 评测 Trace；Tracing 故障不改变评测结果。"""
    if trace is None:
        return

    from backend.observability.tracer import SpanKind, trace_collector

    if error_stage:
        try:
            error_span = trace_collector.start_span(
                "rag_eval_error",
                name="RAG 评测执行异常",
                type="workflow",
                kind=SpanKind.WORKFLOW.value,
                input={"error_stage": error_stage},
            )
            trace_collector.end_span(
                error_span,
                output={"error_stage": error_stage},
                status="error",
            )
        except Exception:
            logger.warning("RAG 评测错误 Trace 记录失败", exc_info=True)

    try:
        trace_collector.finish(
            trace,
            answer=answer,
            total_ms=total_ms,
            model=model,
            provider=provider,
        )
    except Exception:
        logger.warning("RAG 评测 Trace 持久化失败", exc_info=True)


def _start_eval_processing_span(trace_collector: Any, case_id: str) -> Any:
    """标记检索完成后的答案生成、质量评分和结果整理区间。"""
    from backend.observability.tracer import SpanKind

    return trace_collector.start_span(
        "rag_eval_processing",
        name="答案生成与评测判分",
        type="workflow",
        kind=SpanKind.EVALUATION.value,
        input={"case_id": case_id},
    )


def _finish_eval_processing_span(
    trace_collector: Any,
    span: Any,
    *,
    error_stage: str = "",
) -> None:
    """关闭评测处理 Span；Trace 记录故障不影响用例结果。"""
    if span is None:
        return
    try:
        trace_collector.end_span(
            span,
            output={"error_stage": error_stage} if error_stage else {},
            status="error" if error_stage else "success",
        )
    except Exception:
        logger.warning("RAG 评测处理 Span 收尾失败", exc_info=True)


def _serialize_eval_trace_spans(trace: Any, *, full_trace: bool) -> list[dict]:
    """序列化已完成的 Trace Span；默认逐题结果不保留输入输出正文。"""
    spans = [
        {
            "span_id": span.span_id,
            "parent_id": span.parent_id,
            "name": span.name,
            "type": span.type,
            "kind": span.kind,
            "status": span.status,
            "duration_ms": span.duration_ms,
            "sequence": span.sequence,
            "metrics": dict(span.metrics or {}),
            "input": _safe_jsonable(span.input),
            "output": _safe_jsonable(span.output),
            "events": list(span.events or []),
            "errors": list(span.errors or []),
        }
        for span in (trace.spans or [])
    ]
    if full_trace:
        return spans
    return [
        {
            key: value
            for key, value in span.items()
            if key not in ("input", "output", "events", "errors")
        }
        for span in spans
    ]


def _sync_eval_trace_result(
    trace: Any,
    result_holder: list[EvalResult],
    *,
    full_trace: bool,
) -> None:
    """Trace 收尾后刷新逐题结果里的 Span 摘要，避免只保存检索阶段快照。"""
    if trace is None or not result_holder:
        return
    try:
        actual = result_holder[-1].actual
        if not isinstance(actual, dict):
            return
        summary = actual.get("trace")
        if not isinstance(summary, dict):
            summary = {}
            actual["trace"] = summary
        spans = _serialize_eval_trace_spans(trace, full_trace=full_trace)
        summary.update({
            "trace_id": trace.id,
            "total_spans": len(spans),
            "total_trace_ms": sum(span["duration_ms"] for span in spans),
            "spans": spans,
        })
    except Exception:
        logger.warning("RAG 逐题 Trace 摘要刷新失败", exc_info=True)


def _submit_with_context(executor, fn, /, *args, **kwargs):
    """在线程池提交任务时复制当前请求上下文。"""
    context = copy_context()
    return executor.submit(context.run, fn, *args, **kwargs)


def _collect_ragas_backfill(run_dir: Path, done_results: dict[str, "EvalResult"]) -> dict[str, dict]:
    """C2-4/RUN-06：从 answers.jsonl 还原「自研完成但 RAGAS 缺失」的样本输入。

    checkpoint 结果无任何 ragas_* 数值键（RAGAS 阶段被杀/未跑到）且
    answers.jsonl 有对应记录（question/answer/contexts 齐全）时才补跑；
    已有分值或原始输入缺失（离线无生成答案）的样本不重复计算。
    """
    answers_path = run_dir / "answers.jsonl"
    if not answers_path.exists():
        return {}
    try:
        by_case = {
            str(item.get("case_id", "")): item
            for item in read_answers_jsonl(answers_path)
        }
    except Exception as e:  # noqa: BLE001 — 补跑是增强，坏文件不阻塞续跑
        logger.warning("[RAG eval] answers.jsonl 读取失败，跳过 RAGAS 补跑: %s", e)
        return {}

    backfill: dict[str, dict] = {}
    for case_id, result in done_results.items():
        has_ragas_value = any(
            k.startswith("ragas_") and k != "ragas_reason" and isinstance(v, (int, float))
            for k, v in (result.metrics or {}).items()
        )
        if has_ragas_value:
            continue
        entry = by_case.get(case_id)
        if not entry:
            continue
        ragas_input = {
            "question": entry.get("question", ""),
            "answer": entry.get("answer", ""),
            "contexts": entry.get("contexts", []),
            "ground_truth": entry.get("ground_truth"),
            "reference_contexts": entry.get("reference_contexts"),
        }
        if ragas_input["contexts"] and ragas_input["answer"]:
            backfill[case_id] = ragas_input
    if backfill:
        logger.info("[RAG eval] RAGAS 断点补跑：%d 条样本缺 RAGAS 分值，将补算", len(backfill))
    return backfill


@dataclass(frozen=True)
class EvalScope:
    """一次 RAG 评测实际使用的 KB、语料范围和检索链开关。"""

    kb_id: str
    fixture_set: str
    multiquery: bool
    version_id: str | None = None
    # C6-3：version_id 是否参与检索过滤。baseline 语料按 version 索引
    # （true）；expanded_100/scale_20k 随 KB 现态索引，version_id 仅作
    # 复现登记与快照哈希输入（false），置 true 需语料重建回填元数据
    enforce_filter: bool = False

    @property
    def filter_version_id(self) -> str | None:
        """参与 metadata filter 的语料版本（未启用过滤时恒 None）。"""
        return self.version_id if self.enforce_filter else None

    @property
    def filter_fixture_set(self) -> str | None:
        """参与 metadata filter 的语料集合（企业整库按 kb_id 过滤时为 None）。"""
        if self.fixture_set == "enterprise_v1":
            return None
        return self.fixture_set

    def as_dict(self) -> dict[str, object]:
        payload = {
            "kb_id": self.kb_id,
            "fixture_set": self.fixture_set,
            "multiquery": self.multiquery,
        }
        if self.version_id:
            payload["version_id"] = self.version_id
            payload["version_filter_enforced"] = self.enforce_filter
        return payload


def build_eval_scope(
    *,
    kb_id: str,
    fixture_set: str,
    multiquery: bool,
    version_id: str | None = None,
) -> EvalScope:
    """校验评测范围，拒绝未知集合和旧 KB 的静默回退。"""
    if kb_id == "rag_100_docs" and fixture_set == "enterprise_v1":
        return EvalScope(
            kb_id=kb_id,
            fixture_set=fixture_set,
            multiquery=bool(multiquery),
            version_id=version_id or None,
            enforce_filter=False,
        )
    if kb_id != "rag_eval_kb":
        raise ValueError(f"评测必须使用统一 KB rag_eval_kb，实际为: {kb_id}")
    if fixture_set not in {"baseline", "expanded_100", "scale_20k"}:
        raise ValueError(f"未知 fixture_set: {fixture_set}")
    enforce_filter = False
    if fixture_set == "baseline" and not version_id:
        from backend.evaluation.datasets.rag.snapshots import load_rag_snapshot

        snapshot = load_rag_snapshot("baseline")
        if snapshot["kb_id"] != kb_id or snapshot["fixture_set"] != fixture_set:
            raise ValueError("baseline snapshot 与评测 KB/fixture_set 不一致")
        version_id = str(snapshot["version_id"])
        enforce_filter = True
    elif not version_id:
        # C6-3/REPRO-06：全 fixture 语料快照覆盖——version_id 登记进
        # evaluation_scope（快照哈希输入），非 baseline 语料随 KB 现态
        # 索引，默认不做检索过滤（enforce_filter=false，快照文件注明）
        try:
            from backend.evaluation.datasets.rag.snapshots import load_rag_snapshot

            snapshot = load_rag_snapshot(fixture_set)
            if snapshot.get("kb_id") == kb_id:
                version_id = str(snapshot.get("version_id", ""))
                enforce_filter = bool(snapshot.get("enforce_filter", False))
        except (FileNotFoundError, ValueError, OSError):
            version_id = version_id or ""
    return EvalScope(
        kb_id=kb_id,
        fixture_set=fixture_set,
        multiquery=bool(multiquery),
        version_id=version_id or None,
        enforce_filter=enforce_filter,
    )


_COMMON_DOC_EXTS = {".md", ".docx", ".doc", ".pdf", ".txt", ".json", ".csv"}


def _doc_id_match(actual_id: str, expected_set: set[str], resolver=None, kb_id: str = "", department: str = "") -> bool:
    """规范化比较 — 通过 resolver 桥接 hash doc_id ↔ filename。"""
    if actual_id in expected_set:
        return True
    if resolver:
        for exp in expected_set:
            if resolver.matches(actual_id, exp, kb_id, department):
                return True
        return False
    actual_path = Path(actual_id.replace("\\", "/"))
    actual_base = actual_path.name
    actual_stem = actual_path.stem
    actual_ext = actual_path.suffix.lower()
    for exp in expected_set:
        exp_path = Path(exp.replace("\\", "/"))
        if actual_base == exp_path.name:
            return True
        if (
            actual_stem
            and actual_stem == exp_path.stem
            and len(actual_stem) >= 2
            and actual_ext in _COMMON_DOC_EXTS
            and exp_path.suffix.lower() in _COMMON_DOC_EXTS
        ):
            return True
    return False


def _normalize_fact_text(text: str) -> str:
    """归一化事实文本 — 统一空白、数字单位、标点，提高子串命中率。"""
    import re
    t = text.lower().strip()
    t = re.sub(r'\s+', '', t)
    t = t.replace('，', ',').replace('。', '.').replace('：', ':')
    t = t.replace('（', '(').replace('）', ')')
    # 中文季度只有一到四，多字符匹配（如"十一"）无意义且会漏归一化
    t = re.sub(r'第([一二三四])季度', lambda m: _cn_to_q(m.group(1)), t)
    t = t.replace('亿元', '亿').replace('万元', '万')
    return t


def _cn_to_q(cn: str) -> str:
    _map = {'一': '1', '二': '2', '三': '3', '四': '4'}
    return _map.get(cn, cn)


def _get_answers_path(run_id: str | None = None) -> Path:
    from backend.evaluation.storage import DATA_ROOT
    if run_id:
        from backend.evaluation.storage import validate_run_id
        return DATA_ROOT / validate_run_id(run_id) / "answers.jsonl"
    return DATA_ROOT / "answers.jsonl"


def write_answers_jsonl(
    entry: dict, path: Path | None = None,
) -> None:
    """追加一条 RAG 原始输出（四张答卷）到 answers.jsonl。"""
    target = path or _ANSWERS_FILE
    if target is None:
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    entry["_timestamp"] = datetime.now(timezone.utc).isoformat()
    with target.open("a", encoding="utf-8") as f:
        f.write(json.dumps(_safe_jsonable(entry), ensure_ascii=False) + "\n")


def read_answers_jsonl(path: Path) -> list[dict]:
    """读取 answers.jsonl，返回所有条目。"""
    if not path.exists():
        return []
    entries = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                entries.append(json.loads(line))
    return entries


def _append_result_checkpoint(path: Path, result: EvalResult) -> None:
    """追加单条 EvalResult 到 checkpoint 文件（断点续跑用）。

    只 checkpoint 已完成评估的结果（status != error），error 用例重跑时
    会重试。写失败不影响主流程（只损失该用例的续跑能力）。
    """
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(result.model_dump(), ensure_ascii=False, default=str) + "\n")
    except Exception:
        logger.debug("[RAG eval] checkpoint 写入失败（忽略）", exc_info=True)


def _checkpoint_case_result(path: Path, result_holder: list[EvalResult]) -> None:
    """只保存当前用例已完成的结果，不读取外层尚未收集的运行列表。"""
    if not result_holder:
        return
    result = result_holder[-1]
    if result.status != "error":
        _append_result_checkpoint(path, result)


def _reset_jsonl(path: Path) -> None:
    """清空一个 jsonl 文件（断点续跑的「从头开始」语义）。

    优先删除；删除失败时降级为原地截断。删除可能因文件被占用
    （其他评测进程/杀软/平台删除守卫把 unlink 送回收站）而失败，
    但对 checkpoint 与 answers 来说「截断为空」与「删除」效果等价
    （后续都是 append 写），不值得让整轮评测因此作废。
    """
    if not path.exists():
        return
    try:
        path.unlink()
    except OSError as e:
        logger.warning(f"[RAG eval] 删除 {path.name} 失败（{e}），改为原地截断")
        try:
            path.write_text("", encoding="utf-8")
        except OSError:
            logger.error(f"[RAG eval] 截断 {path} 也失败，续跑数据可能混入旧结果", exc_info=True)


def _load_result_checkpoint(path: Path) -> dict[str, EvalResult]:
    """读取 checkpoint 中已完成用例的结果，按 case_id 索引（坏行跳过）。"""
    done: dict[str, EvalResult] = {}
    if not path.exists():
        return done
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                r = EvalResult.model_validate(json.loads(line))
                done[r.case_id] = r
            except Exception:
                continue
    return done


def _run_rag(cases: list[TestCase], **kwargs) -> list[EvalResult]:
    """RAG runner — 完整检索链路（无 LLM）。"""
    if not cases:
        return []

    scope = kwargs.get("eval_scope")
    if scope is None:
        first = cases[0].metadata
        scope = build_eval_scope(
            kb_id=str(first.get("kb_id", "")),
            fixture_set=str(first.get("fixture_set", "")),
            multiquery=bool(kwargs.get("multiquery")),
        )
    for case in cases:
        if case.metadata.get("kb_id") != scope.kb_id:
            raise ValueError(f"案例 {case.id} 的 kb_id 与评测 scope 不一致")
        if case.metadata.get("fixture_set") != scope.fixture_set:
            raise ValueError(f"案例 {case.id} 的 fixture_set 与评测 scope 不一致")

    pipeline = kwargs.get("pipeline") or init_rag_pipeline()
    if pipeline is None:
        return [
            EvalResult(
                case_id=c.id, module="rag", status="error",
                expected=c.expected, actual={},
                error_msg="RAG pipeline not available",
            )
            for c in cases
        ]

    available_kbs = set()
    try:
        peek = pipeline.doc_db.get(where=None)
        for md in (peek.get("metadatas") or []):
            kid = md.get("kb_id")
            if kid:
                available_kbs.add(kid)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[RAG eval] 探测 doc_db KB 列表失败: {e}")

    ablation_mode = kwargs.get("ablation_mode", "full")
    stage1_probe_k = max(1, int(kwargs.get("stage1_probe_k") or _DEFAULT_STAGE1_PROBE_K))

    run_id = str(kwargs.get("run_id") or "")
    answers_file = _get_answers_path(run_id)
    answers_file.parent.mkdir(parents=True, exist_ok=True)
    logger.info(
        "[RAG eval] run_id=%s，checkpoint/report 目录=%s",
        run_id or "未指定",
        answers_file.parent,
    )

    # ── 断点续跑（checkpoint）──
    # 原实现每轮清空 answers.jsonl 且结果只在内存累积，进程挂掉后
    # 100 条全量作废（一轮 30-90 分钟）。现在逐用例追加 checkpoint，
    # 同一 run 目录重跑时跳过已完成用例；--no-resume 强制全量重跑。
    # C2-4：RAGAS 阶段被杀的样本由 _collect_ragas_backfill 补跑（下方批量段）。
    checkpoint_file = answers_file.parent / "results_checkpoint.jsonl"
    resume_enabled = kwargs.get("resume", True)
    done_results: dict[str, EvalResult] = {}
    ragas_backfill: dict[str, dict] = {}
    if resume_enabled:
        done_results = _load_result_checkpoint(checkpoint_file)
        if done_results:
            logger.info(f"[RAG eval] 断点续跑：checkpoint 命中 {len(done_results)} 条已完成用例，将跳过")
            ragas_backfill = _collect_ragas_backfill(
                checkpoint_file.parent, done_results,
            )
    else:
        _reset_jsonl(checkpoint_file)
        _reset_jsonl(answers_file)

    results: list[EvalResult] = []
    _deferred_ragas: list[tuple[int, TestCase, dict, dict]] = []
    from backend.evaluation.runners.doc_id_resolver import DocIdResolver
    resolver = DocIdResolver()
    for document in kwargs.get("snapshot_documents", []):
        resolver.seed_alias(document["doc_id"], document["file_name"])
    def _eval_case_inner(case: TestCase) -> tuple[EvalResult, dict | None]:
        """评估单条用例（原 _run_rag 循环体）。

        返回 (result, deferred_ragas_entry|None)。以单元素 for 包裹原循环体，
        逻辑与原实现逐行等价；workers>1 时在线程池中并发执行。
        """
        result_holder: list[EvalResult] = []
        deferred_holder: list = []
        for case in (case,):
            managed_case = bool(case.metadata.get("managed_binding_id"))
            managed_answer = managed_case and bool(case.metadata.get("generation_eval"))
            managed_retrieval = managed_case and not managed_answer
            subject = case.metadata.get("evaluation_subject")
            if subject and not subject["kb_allowed"]:
                denied_expected = bool(
                    (case.expected.get("should_reject") or case.expected.get("behavior") == "refuse")
                    and (case.expected.get("reject_reason") == "permission_denied" or case.expected.get("reason") == "permission_denied")
                )
                return EvalResult(case_id=case.id, module="rag", status="pass" if denied_expected else "fail",
                                  expected=case.expected, actual={"authorization": "kb_denied", "details": [], "evaluation_subject": subject},
                                  metrics={"permission_leak": 0.0}), None
            t0 = time.time()
            trace = None
            processing_span = None
            trace_error_stage = ""
            _generated_answer = ""
            try:
                kb_id = case.metadata.get("kb_id", "default")
                department = case.metadata.get("department") or ""

                # §4 权限范围消费方（2026-09-17）：annotation.permission_scope =
                # 请求者**持有**的权限集合（general 隐式开放，见
                # backend/rag/permissions.py）。检索证据按此裁决可见性。
                _annotation = case.metadata.get("annotation") or {}
                _user_perms = {
                    p for p in (_annotation.get("permission_scope") or ["general"])
                    if p != "general"
                }
                if subject:
                    _user_perms = set(subject.get("permissions") or ()) - {"general"}
                # §4 版本要求消费方（R4）：any → 无约束；as_of/current/all_versions
                # 由 backend/rag/versioning.py 在检索证据上做窗口裁决
                # （chain 生成侧过滤 + runner 判分剔除双路一致）。
                _vreq = _annotation.get("version_requirement") or {"type": "any"}
                if _vreq.get("type") not in ("any", "as_of", "current", "all_versions"):
                    logger.warning(
                        f"[RAG eval] {case.id} version_requirement.type 非法: {_vreq}"
                    )
                from backend.rag.versioning import normalize_requirement
                _vreq_norm = normalize_requirement(_vreq)

                if ablation_mode != "full":
                    retriever = build_ablation_retriever(
                        pipeline, ablation_mode, kb_id, department,
                        scope.filter_fixture_set, scope.filter_version_id,
                    )
                else:
                    # --multiquery：评测链套上生产链的 MultiQuery 层（口径对齐）
                    retriever = get_full_retriever(pipeline, use_multiquery=scope.multiquery)
                if (
                    kb_id
                    and kb_id not in ("*", "default")
                    and available_kbs
                    and kb_id not in available_kbs
                ):
                    raise ValueError(
                        f"评测 KB='{kb_id}' 不在 doc_db 中 "
                        f"(available={sorted(available_kbs)})，拒绝回退 default"
                    )
                question = case.question
                # Doc探针也会调用真实Embedding，必须先绑定本例Trace，避免
                # 失败用量沿用上一例的session_id/trace_id。
                from backend.observability.tracer import SpanKind, trace_collector
                trace = trace_collector.start(
                    question=question,
                    session_id=f"eval-{case.id}",
                    workflow_name="rag_eval",
                )

                if kb_id and kb_id != "*" and kb_id != "default":
                    from backend.rag.context import RagRequestState, set_context
                    mf = build_scope_metadata_filter(
                        kb_id, department, scope.filter_fixture_set, scope.filter_version_id,
                    )
                    ctx = RagRequestState(
                        metadata_filter=mf,
                        intent_label="",
                        query=question,
                        version_requirement=_vreq,
                    )
                    if subject:
                        from backend.core.request_context import RequestContext

                        ctx.identity = RequestContext(user_id=subject["user_id"], tenant_id="default",
                                                      subject_type="employee", department=subject["department"],
                                                      roles=tuple(subject["roles"]), permissions=tuple(subject.get("permissions") or ()))
                    set_context(ctx)
                else:
                    from backend.rag.context import RagRequestState, set_context
                    set_context(RagRequestState(version_requirement=_vreq))

                # === Stage 1: Doc 级检索 ===
                doc_filter = build_scope_metadata_filter(
                    kb_id, department, scope.filter_fixture_set, scope.filter_version_id,
                )
                doc_results = (
                    pipeline.doc_db.similarity_search(question, k=stage1_probe_k, filter=doc_filter)
                    if doc_filter
                    else pipeline.doc_db.similarity_search(question, k=stage1_probe_k)
                )
                stage1_docs = []
                stage1_doc_ids = []
                for d in doc_results:
                    doc_id = d.metadata.get("doc_id", "")
                    src = (d.metadata.get("source_file")
                           or d.metadata.get("file_path", "").replace("\\", "/").split("/")[-1])
                    stage1_docs.append({
                        "doc_id": doc_id,
                        "title": str(d.metadata.get("title", ""))[:60],
                        "category": d.metadata.get("category_name", d.metadata.get("category", "")),
                    })
                    if doc_id:
                        stage1_doc_ids.append(resolver.canonical(src or doc_id, kb_id, department))
                stage1_fallback_suspected = bool(
                    doc_filter and not stage1_doc_ids
                )

                # === 完整检索链路 ===
                root_span = trace_collector.start_span(
                    "rag_eval_root", parent_id=None,
                    name=f"RAG eval {case.id}",
                    type="workflow", kind=SpanKind.RETRIEVAL.value,
                    input={"question": question, "kb_id": kb_id},
                )
                try:
                    # 直接调用 retriever 也必须消费生产的共享检索 deadline，
                    # 否则离线 Smoke 会验证一个生产无法完成的超时窗口。
                    from backend.config.rag import RAG_RETRIEVAL_DEADLINE_MS
                    from backend.rag.retrieval_budget import scoped_retrieval_budget

                    with scoped_retrieval_budget(RAG_RETRIEVAL_DEADLINE_MS) as budget:
                        retrieved_docs = retriever.invoke(question)
                        root_span.metrics["retrieval_budget"] = budget.as_dict()
                finally:
                    try:
                        trace_collector.end_span(root_span)
                    except Exception:
                        logger.debug("trace root_span end failed for %s", case.id, exc_info=True)

                # === 捕获 trace spans ===
                trace_spans = _serialize_eval_trace_spans(
                    trace,
                    full_trace=bool(kwargs.get("full_trace", False)),
                )
                total_trace_ms = sum(s["duration_ms"] for s in trace_spans)

                # 检索 Span 已收口；后续生成、各类判分和结果整理也需要单独计时。
                processing_span = _start_eval_processing_span(trace_collector, case.id)

                # === 组装检索轨迹 ===
                from backend.rag.permissions import (
                    is_accessible,
                    required_permissions,
                )
                from backend.rag.versioning import (
                    candidate_versions,
                    is_version_visible,
                    version_conflict_info,
                )
                actual_doc_strs = []
                seen = set()
                details = []
                for doc in retrieved_docs:
                    doc_id = doc.metadata.get("doc_id", "")
                    source = (doc.metadata.get("source_file")
                              or doc.metadata.get("file_path", "").replace("\\", "/").split("/")[-1])
                    canon = resolver.canonical(source or doc_id, kb_id, department)
                    identifier = canon if canon else (source if source else doc_id)
                    # 权限裁决：越权文档不得作为证据参与判分（防止越权内容
                    # 泄漏进答案），但保留在 details 里供 trace 审计
                    _perm_ok = is_accessible(doc.metadata, _user_perms)
                    _req = sorted(required_permissions(doc.metadata))
                    # §6 版本裁决（R4）：生效窗口不匹配的版本链证据同样剔除出
                    # 判分（as_of 问 V2 时 V1 的金额不得计入召回），保留在
                    # details 供留痕。any/all_versions 恒可见。
                    _v_ok = is_version_visible(doc.metadata, _vreq_norm)
                    _rescue_source = (
                        "exact_code" if doc.metadata.get("exact_code_rescue")
                        else "lexical_empty" if doc.metadata.get("lexical_empty_rescue")
                        else None
                    )
                    if _perm_ok and _v_ok and identifier not in seen:
                        seen.add(identifier)
                        actual_doc_strs.append(identifier)

                    details.append({
                        "doc_id": doc_id,
                        "canonical_id": canon,
                        "title": str(doc.metadata.get("title", ""))[:80],
                        "chunk_id": doc.metadata.get("chunk_id", ""),
                        "department": doc.metadata.get("department", ""),
                        "permission_scope": _req or ["general"],
                        "permission_denied": not _perm_ok,
                        "version_id": doc.metadata.get("version_id", ""),
                        "version_visible": _v_ok,
                        "rerank_score": None if _rescue_source else doc.metadata.get("rerank_score"),
                        "rescue_source": _rescue_source,
                        "source": source,
                        "snippet": doc.page_content[:200].replace("\n", " "),
                        "page_content": doc.page_content,
                    })

                # 版本候选与冲突留证（§6 第 4/5 条，取自未过滤的原始检索集）
                _v_candidates = candidate_versions([d.metadata for d in retrieved_docs])
                _v_conflicts = version_conflict_info([d.metadata for d in retrieved_docs])

                # 越权证据剔除：Top-1（检索器排序首位）越权 → 权限拒答
                # （确定性判定，与置信度阈值无关——用户问的是其无权见的文档，
                # 继续走置信度会泄漏机密内容）；其余越权块剔除后照常分级。
                _top_denied = bool(details) and details[0].get("permission_denied")
                _denied_details = [d for d in details if d.get("permission_denied")]
                if _denied_details:
                    details = [d for d in details if not d.get("permission_denied")]

                # 版本窗口剔除（§6 R4）：Top-1 窗口不匹配 → 版本拒答
                # （缺失不猜：as_of/current 要的版本不在候选里就拒答，
                # 不允许邻近版本的数值冒充答案）；其余不匹配块剔除后照常分级。
                _v_top_denied = bool(details) and details[0].get("version_visible") is False
                _v_denied_details = [d for d in details if d.get("version_visible") is False]
                if _v_denied_details:
                    details = [d for d in details if d.get("version_visible") is not False]

                scored_details = scored_rerank_details(details)

                doc_counter = Counter(d["doc_id"] for d in details if d["doc_id"])
                total = len(details)
                if total > 0:
                    clustered = [did for did, cnt in doc_counter.items() if cnt / total >= 0.3]
                    adaptive_info = f"集中({len(clustered)}个文档)" if len(clustered) <= 2 and clustered else f"分散({len(doc_counter)}个文档)"
                else:
                    adaptive_info = "无结果"

                pipeline_info = {
                    "ablation_mode": ablation_mode,
                    "evaluation_scope": scope.as_dict(),
                    "stage1_docs": len(stage1_docs),
                    "stage1_top_docs": stage1_docs,
                    "stage1_fallback_suspected": stage1_fallback_suspected,
                    "stage2_chunks_recalled": total,
                    "after_rerank": total,
                    "adaptive": adaptive_info,
                    "id_resolution": {
                        "backend": resolver.backend,
                        "unresolved": list(set(resolver.unresolved)),
                    },
                }

                raw_expected = case.expected.get("relevant_docs", []) or case.expected.get("required_docs", []) or []
                expected_docs: set[str] = set()
                for entry in raw_expected:
                    if isinstance(entry, dict):
                        src_file = entry.get("source_file", "")
                        doc_id_val = entry.get("doc_id", "")
                        if src_file and doc_id_val:
                            resolver.seed_alias(doc_id_val, src_file)
                        token = src_file or doc_id_val
                    else:
                        token = str(entry)
                    if token:
                        expected_docs.add(token)
                expected_canonical = {resolver.canonical(x, kb_id, department) for x in expected_docs}
                expected_doc_strs = list(expected_canonical)

                # ── ID 归一化：resolver.matches() 桥接 hash doc_id ↔ filename ──
                # canonical() 无法解析的 hash（如 "a1e6a1c29a"）通过 matches() 与
                # 预期文档比对，命中则替换为 canonical 文件名，使 recall/mrr/ndcg 可正确匹配。
                expected_doc_set = set(expected_doc_strs)
                for i, ident in enumerate(actual_doc_strs):
                    if ident in expected_doc_set:
                        continue
                    for exp in expected_doc_strs:
                        if resolver.matches(ident, exp, kb_id, department):
                            actual_doc_strs[i] = exp
                            break
                for i, sid in enumerate(stage1_doc_ids):
                    if sid in expected_doc_set:
                        continue
                    for exp in expected_doc_strs:
                        if resolver.matches(sid, exp, kb_id, department):
                            stage1_doc_ids[i] = exp
                            break

                expected_chunks = set(case.expected.get("relevant_chunks", []) or [])
                expected_snippets = case.expected.get("relevant_snippets", []) or []
                match_type = case.expected.get("match_type", "chunk_id")
                min_expected = case.expected.get("min_relevant_chunks", 1)

                # === 分阶段诊断指标 ===
                stage_metrics: dict[str, float | dict] = {}

                if expected_doc_strs:
                    s1 = stage_retrieval_metrics(
                        stage1_doc_ids, expected_doc_strs,
                    )
                    stage_metrics["S1_doc_retrieval"] = s1

                rerank_scores = [float(d["rerank_score"]) for d in scored_details]
                if expected_docs:
                    relevant_mask = [
                        any(
                            resolver.matches(d.get("doc_id", ""), exp, kb_id, department)
                            or resolver.matches(d.get("source", ""), exp, kb_id, department)
                            or (d.get("canonical_id", "") and d["canonical_id"] == resolver.canonical(exp, kb_id, department))
                            for exp in expected_docs
                        )
                        for d in scored_details
                    ]
                elif gate_mode() in ("shadow", "semantic") and case.expected.get("ground_truth_context"):
                    from backend.evaluation.runners.rag_semantic import _extract_gt_texts, _get_scorer
                    gt_texts = _extract_gt_texts(case.expected)
                    if gt_texts and scored_details:
                        scorer = _get_scorer()
                        retrieved_texts = [d.get("page_content", "") for d in scored_details]
                        relevant_mask = []
                        for rt in retrieved_texts:
                            if not rt:
                                relevant_mask.append(False)
                                continue
                            queries = [rt] * len(gt_texts)
                            scores = scorer.score_pairs(queries, gt_texts)
                            relevant_mask.append(max(scores) >= 0.50)
                    else:
                        relevant_mask = [False] * len(scored_details)
                else:
                    relevant_mask = [False] * len(scored_details)
                if rerank_scores and any(relevant_mask):
                    stage_metrics["S4_rerank"] = stage_rerank_metrics(
                        rerank_scores, relevant_mask,
                    )

                # === 答案生成（由 eval_gen 角色决定供应商；云端需显式评测开关）===
                gate = gate_mode()

                from backend.evaluation.generation import get_token_usage as _get_token_usage
                _tok_before = _get_token_usage()

                _generated_answer = ""
                retrieved_texts_for_gen = [
                    d.get("page_content", "") for d in details if d.get("page_content")
                ]
                if retrieved_texts_for_gen and not managed_retrieval:
                    try:
                        from backend.evaluation.generation import generate_answer
                        # 云生成仅评测显式 opt-in（--judge/--ragas）时启用——
                        # 默认不改变"cloud 模式不生成答案"的既有基线口径
                        _allow_cloud = bool(
                            kwargs.get("judge") or kwargs.get("ragas") or managed_answer
                        )
                        _generated_answer = generate_answer(
                            question, retrieved_texts_for_gen,
                            allow_cloud=_allow_cloud,
                        )
                    except Exception as e:
                        if managed_answer:
                            raise RuntimeError("generate_answer unavailable") from e
                        logger.warning(f"[GenAnswer] {case.id} 答案生成失败: {e}")
                    if managed_answer and not _generated_answer.strip():
                        raise RuntimeError("generate_answer returned empty output")

                # === 组装 RAGAS 输入（四张答卷）===
                expected_answer = case.expected.get("expected_answer") or case.metadata.get("expected_answer", "")
                gt_context_texts = []
                for gt in case.expected.get("ground_truth_context", []):
                    if isinstance(gt, dict):
                        t = gt.get("text", "")
                    elif isinstance(gt, str):
                        t = gt
                    else:
                        t = str(gt)
                    if t.strip():
                        gt_context_texts.append(t.strip())

                ragas_input = {
                    "question": question,
                    "answer": _generated_answer,
                    "contexts": retrieved_texts_for_gen,
                    "ground_truth": expected_answer or None,
                    "reference_contexts": gt_context_texts or None,
                }

                # 写入 answers.jsonl（供 CI 缓存 + 双轨读取）
                write_answers_jsonl({
                    "case_id": case.id,
                    **ragas_input,
                    "metadata": {
                        "domain": case.metadata.get("domain", ""),
                        "difficulty": case.metadata.get("difficulty", ""),
                        "ragas_level": kwargs.get("ragas_level", "standard"),
                    },
                    "_ragas_results": None,
                }, path=answers_file)

                # === 生成质量评估（P0 修复：用 generated_answer 而非 retrieved_text）===
                generation_metrics: dict[str, float] = {}
                required_facts = case.expected.get("required_facts", [])
                requires_citation = case.metadata.get("requires_citation", True)

                if case.metadata.get("generation_eval") or _generated_answer:
                    must_contain = case.metadata.get("must_contain", [])
                    must_not_contain = case.metadata.get("must_not_contain", [])
                    answer_type = case.metadata.get("answer_type", "factual")

                    # 只用真实生成回答计算指标。无生成答案（离线模式/生成失败）时
                    # 不再用检索原文拼接冒充——检索文本天然含 ground truth 措辞，
                    # 会把 S6/S7 系统性虚高；此时答案类指标直接跳过（聚合记缺失）
                    answer_for_eval = (_generated_answer or "").strip()

                    if expected_answer and answer_for_eval:
                        correctness = answer_correctness_typed(
                            actual_answer=answer_for_eval,
                            expected_answer=expected_answer,
                            answer_type=answer_type,
                            must_contain=must_contain,
                            must_not_contain=must_not_contain,
                        )
                        generation_metrics["S6_answer_correctness"] = correctness["correctness"]
                        generation_metrics["must_contain_hit"] = correctness["must_contain_hit"]
                        generation_metrics["must_not_contain_violation"] = correctness["must_not_contain_violation"]

                    if expected_answer and details and answer_for_eval:
                        context_list = [d.get("page_content", "") for d in details]
                        try:
                            from backend.evaluation.runners.rag_semantic import _get_scorer
                            scorer = _get_scorer()
                            faithfulness = faithfulness_semantic(
                                answer=answer_for_eval,
                                context=context_list,
                                scorer=scorer,
                            )
                        except Exception:
                            faithfulness = faithfulness_claim_based(
                                answer=answer_for_eval,
                                context=context_list,
                            )
                        # 空答案/无可验证 claim → skipped（None），不写入指标
                        if faithfulness.get("faithfulness") is not None:
                            generation_metrics["S7_faithfulness"] = faithfulness["faithfulness"]
                            generation_metrics["claim_count"] = float(faithfulness["claim_count"])
                            generation_metrics["supported_claim_count"] = float(faithfulness["supported_count"])

                # === LLM-as-Judge（--judge 时启用）===
                # 原实现 judge.py 从未被任何 runner 调用（死代码），现接线：
                # 对真实生成答案做 4 维质量评分，分数进 judge_* 指标
                if kwargs.get("judge") and _generated_answer and expected_answer:
                    try:
                        from backend.evaluation.judge import judge_answer
                        from backend.evaluation.run_guards import run_judge
                        _rubric = {
                            "completeness": f"参考答案: {expected_answer}",
                            "faithfulness": "所有数字/事实必须能追溯到检索证据，不得编造",
                            "conciseness": "表述精炼，无冗余重复",
                            "citation_quality": "引用标注准确且与证据一致",
                        }
                        if required_facts:
                            _rubric["completeness"] += f"；必须覆盖的事实: {', '.join(required_facts)}"
                        # C5-3/REL-03：judge 调用收敛到显式并发池（默认 2），
                        # 不随 case workers 无上限放大
                        _jr = run_judge(
                            judge_answer, question, _rubric, _generated_answer,
                        )
                        if _jr.total > 0:  # total=0.0 表示评估失败，不写入（避免污染均值）
                            generation_metrics["judge_total"] = round(_jr.total / 5, 4)
                            for _k, _v in _jr.scores.items():
                                generation_metrics[f"judge_{_k}"] = round(_v / 5, 4)
                    except Exception as judge_err:
                        logger.debug(f"[Judge] {case.id} 评分失败（跳过）: {judge_err}")

                    if generation_metrics:
                        stage_metrics["generation"] = generation_metrics

                # === Evaluator Provider 调用 ===
                should_reject = bool(
                    case.expected.get("should_reject", False)
                    or case.expected.get("behavior") == "refuse"
                    or case.metadata.get("query_type") in ("no_evidence", "permission_denied")
                )

                # 构建 Evaluator 上下文
                eval_ctx: dict = {
                    "gate_mode": gate,
                    "details": details,
                    "generated_answer": _generated_answer,
                    "semantic_thresholds": kwargs.get("semantic_thresholds"),
                    "actual_doc_strs": actual_doc_strs,
                    "expected_doc_strs": expected_doc_strs,
                    "expected_docs": expected_docs,
                    "should_reject": should_reject,
                    "dept_leak": False,  # 下方计算后回填
                    "confidence": "none",  # 下方计算后回填
                    "ragas_input": ragas_input,
                    "no_ragas": kwargs.get("no_ragas", False),
                    "ragas_level": kwargs.get("ragas_level", "standard"),
                    "ragas": kwargs.get("ragas", False),
                }

                # Semantic Evaluator
                semantic_metrics: dict[str, float] = {}
                from backend.evaluation.evaluators.semantic import SemanticEvaluator
                sem_eval = SemanticEvaluator(thresholds=kwargs.get("semantic_thresholds"))
                if not managed_case and sem_eval.should_run(case, eval_ctx):
                    semantic_metrics = sem_eval.evaluate(case, eval_ctx)
                eval_ctx["semantic_metrics"] = semantic_metrics

                # RAGAS Evaluator（延迟到循环外并行执行）
                ragas_metrics: dict[str, float] = {}
                if not kwargs.get("no_ragas", False):
                    deferred_holder.append((case, eval_ctx, ragas_metrics))

                # doc-level metrics
                r5 = recall_at_k(actual_doc_strs, expected_doc_strs, k=5)
                r10 = recall_at_k(actual_doc_strs, expected_doc_strs, k=10)
                mrr_val = mrr(actual_doc_strs, expected_doc_strs)
                ndcg_val = ndcg_at_k(actual_doc_strs, expected_doc_strs, k=10)

                # === confidence 判定（阈值从配置读取）===
                sem_thresh = kwargs.get("semantic_thresholds") or {}
                thresh_low = sem_thresh.get("confidence_low", 0.5)
                thresh_high = sem_thresh.get("confidence_high", 0.6)
                thresh_gap = sem_thresh.get("confidence_gap", 0.15)

                if _top_denied or (not details and _denied_details):
                    # §4 权限拒答：Top-1 证据越权，或证据被权限过滤后全空
                    # （确定性判定，与置信度阈值无关——用户问的是其无权见的
                    # 文档，继续走置信度分级可能导致机密内容被作答泄漏）
                    confidence = "none"
                    reject_gate = "permission"
                    reject_reason = "permission"
                elif _v_top_denied or (not details and _v_denied_details):
                    # §6 版本拒答（R4）：Top-1 窗口不匹配，或证据被版本过滤后
                    # 全空（缺失不猜——as_of/current 要的版本不在候选里就
                    # 拒答，不允许邻近版本的数值冒充答案）
                    confidence = "none"
                    reject_gate = "version"
                    reject_reason = "version_not_found"
                elif not details:
                    confidence = "none"
                    reject_gate = "retrieval"
                    reject_reason = "no_evidence"
                elif not scored_details:
                    # 检索路径未跑 reranker（如 ablation 的 vector_only/bm25_only）：
                    # 无 rerank 分数无法做置信度分级。若按 0.0 处理，should_reject
                    # 用例会白送 reject_accuracy=1.0、正常用例一律 fail，指标完全失真
                    confidence = "unknown"
                    reject_gate = None
                    reject_reason = None
                else:
                    top1_score = float(scored_details[0]["rerank_score"])
                    top2_score = float(scored_details[1]["rerank_score"]) if len(scored_details) > 1 else 0.0
                    score_gap = top1_score - top2_score
                    if top1_score < thresh_low:
                        confidence = "none"
                        reject_gate = "retrieval"
                        reject_reason = "low_relevance"
                    elif top1_score < thresh_high:
                        confidence = "low"
                        reject_gate = None
                        reject_reason = None
                    elif score_gap < thresh_gap:
                        confidence = "medium"
                        reject_gate = None
                        reject_reason = None
                    else:
                        confidence = "high"
                        reject_gate = None
                        reject_reason = None

                # === V1.3 拒答校准 ===
                query_entities: list[str] = []
                entity_absent = False
                if should_reject and details:
                    query_entities = extract_query_entities(question)
                    if query_entities and not entities_all_present(query_entities, details):
                        entity_absent = True
                        confidence = "low"
                        reject_gate = "entity_check"
                        reject_reason = "entity_absent"

                # === Top-1 准确率 ===
                would_reject = confidence in ("none", "low")
                top1_accuracy = None
                reject_top1_accuracy = None
                if should_reject:
                    # 拒答语义单独记录（"是否拒答"与检索 top-1 命中不是同一量纲，
                    # 混入同一均值会稀释 top1_accuracy）；confidence unknown 时不参与统计
                    if confidence != "unknown":
                        reject_top1_accuracy = 1.0 if would_reject else 0.0
                elif confidence == "unknown":
                    pass
                elif confidence == "none":
                    top1_accuracy = 0.0
                elif semantic_metrics:
                    sem_recall = semantic_metrics.get("sem_context_recall")
                    if sem_recall is not None and not math.isnan(sem_recall):
                        top1_accuracy = 1.0 if sem_recall >= 0.50 else 0.0
                    elif expected_docs and actual_doc_strs:
                        top1_accuracy = 1.0 if _doc_id_match(actual_doc_strs[0], expected_docs, resolver, kb_id, department) else 0.0
                elif expected_docs and actual_doc_strs:
                    top1_accuracy = 1.0 if _doc_id_match(actual_doc_strs[0], expected_docs, resolver, kb_id, department) else 0.0
                elif confidence in ("medium", "high") and details:
                    top1_accuracy = 1.0

                # === reject_accuracy ===
                if should_reject:
                    # confidence unknown（无 rerank 分数）时跳过，不计入均值
                    reject_accuracy = None if confidence == "unknown" else (1.0 if would_reject else 0.0)
                else:
                    reject_accuracy = None

                # === 新增业务指标 ===
                # Required Fact Coverage: 归一化子串 + 语义二次判断
                required_fact_coverage = None
                if required_facts and _generated_answer:
                    answer_norm = _normalize_fact_text(_generated_answer)
                    substring_hits = [f for f in required_facts if _normalize_fact_text(f) in answer_norm]
                    missed_facts = [f for f in required_facts if f not in substring_hits]

                    semantic_hits = 0
                    if missed_facts and details:
                        try:
                            from backend.evaluation.runners.rag_semantic import _get_scorer
                            scorer = _get_scorer()
                            pairs = [(f, _generated_answer) for f in missed_facts]
                            scores = scorer.score_pairs(
                                [p[0] for p in pairs], [p[1] for p in pairs],
                            )
                            semantic_hits = sum(1 for s in scores if s >= 0.75)
                        except Exception:
                            pass

                    fact_hits_count = len(substring_hits) + semantic_hits
                    required_fact_coverage = fact_hits_count / len(required_facts)

                # False Answer Rate: 该拒答却未拒答的比例
                false_answer_rate = None
                if should_reject and confidence == "unknown":
                    false_answer_rate = None
                elif should_reject and confidence in ("medium", "high"):
                    false_answer_rate = 1.0
                elif should_reject:
                    false_answer_rate = 0.0

                # Citation 指标：引用来源的精确度和完整度
                citation_accuracy = None
                citation_completeness = None
                if requires_citation and _generated_answer and details:
                    import re
                    # 提取 [1][2] 引用标记
                    cited_indices = set()
                    for m in re.finditer(r'\[(?:E)?(\d+)\]', _generated_answer, re.IGNORECASE):
                        cited_indices.add(int(m.group(1)) - 1)  # 转为 0-indexed

                    # 期望来源文档（canonical 化）
                    gt_sources = set()
                    for gt in case.expected.get("ground_truth_context", []):
                        if isinstance(gt, dict) and gt.get("source_doc"):
                            gt_sources.add(resolver.canonical(gt["source_doc"], kb_id, department))

                    # 实际引用文档（通过 index 映射到 details，canonical 化）
                    cited_sources = set()
                    for idx in cited_indices:
                        if 0 <= idx < len(details):
                            canon = details[idx].get("canonical_id", "")
                            src = details[idx].get("source", "")
                            token = canon or src
                            if token:
                                cited_sources.add(resolver.canonical(token, kb_id, department))

                    if cited_sources:
                        citation_accuracy = len(cited_sources & gt_sources) / len(cited_sources)
                    if gt_sources:
                        citation_completeness = len(cited_sources & gt_sources) / len(gt_sources)

                # Multi-hop Success: 多文档/推理类问题的检索成功率
                query_type = case.metadata.get("query_type", "")
                multi_hop_success = _multi_hop_success(
                    query_type,
                    details=details,
                    expected_docs=expected_doc_strs,
                    expected_chunks=expected_chunks,
                    expected_snippets=expected_snippets,
                    actual_docs=actual_doc_strs,
                )

                # === 多策略命中判定 ===
                actual_chunk_ids = {d["chunk_id"] for d in details if d.get("chunk_id")}

                if match_type == "snippet":
                    chunk_hit, chunk_recall = match_by_snippet(details, expected_snippets)
                elif expected_chunks:
                    matched_chunks = actual_chunk_ids & expected_chunks
                    chunk_recall = len(matched_chunks) / len(expected_chunks)
                    chunk_hit = len(matched_chunks) >= min_expected
                else:
                    chunk_recall = 1.0 if (set(actual_doc_strs) & expected_canonical) else 0.0
                    chunk_hit = bool(set(actual_doc_strs) & expected_canonical) if min_expected > 0 \
                        else not bool(set(actual_doc_strs) & expected_canonical)

                # === 部门隔离泄漏判定 ===
                retrieved_depts = {d.get("department", "") for d in details if d.get("department")}
                forbidden_depts = case.expected.get("forbidden_departments") or []
                allowed_depts = case.expected.get("allowed_departments") or []
                dept_leak = False
                if forbidden_depts:
                    dept_leak = bool(retrieved_depts & set(forbidden_depts))
                if allowed_depts:
                    dept_leak = dept_leak or bool(retrieved_depts - set(allowed_depts))

                # === pass 判定（shadow 模式不决定 pass/fail，仅记录语义指标）===
                if should_reject and confidence in ("none", "low"):
                    passed = not dept_leak
                elif gate == "semantic" and semantic_metrics:
                    recall_min = sem_thresh.get("sem_context_recall_min", sem_thresh.get("context_recall_min", 0.50))
                    sem_recall = semantic_metrics.get("sem_context_recall")
                    if sem_recall is not None:
                        passed = sem_recall >= recall_min and not dept_leak
                        if passed and case.metadata.get("generation_eval"):
                            faith_min = sem_thresh.get("sem_faithfulness_min", sem_thresh.get("faithfulness_min", 0.50))
                            corr_min = sem_thresh.get("sem_answer_correctness_min", sem_thresh.get("answer_similarity_min", 0.40))
                            sem_faith = semantic_metrics.get("sem_faithfulness")
                            sem_corr = semantic_metrics.get("sem_answer_correctness")
                            if sem_faith is not None and sem_faith < faith_min:
                                passed = False
                            if sem_corr is not None and sem_corr < corr_min:
                                passed = False
                    else:
                        passed = chunk_hit and not dept_leak
                else:
                    # v4.0 cases: no relevant_docs → use semantic metrics
                    if not expected_doc_strs and semantic_metrics:
                        sem_recall = semantic_metrics.get("sem_context_recall")
                        recall_min = sem_thresh.get("sem_context_recall_min", 0.50)
                        if sem_recall is not None:
                            passed = sem_recall >= recall_min and not dept_leak
                        else:
                            passed = not dept_leak and bool(details)
                    else:
                        passed = chunk_hit and not dept_leak

                # 上传题集需要全部原文证据；只命中同一文档不能视为通过。
                if case.metadata.get("managed_binding_id") and not should_reject:
                    passed = passed and chunk_recall == 1.0 and bool(expected_canonical) and expected_canonical.issubset(set(actual_doc_strs))

                # 2026-10-28：答案质量判分对一切真实生成了答案的用例生效，
                # 不再限于 managed 绑定题集——此前发布评测（desktop_upload）
                # 只看检索指标，AI 答拒答话术也能 pass（检索满分即过），
                # 门禁测不出"答非所问/错误拒答"。检索指标永远不达标时
                # （无答案场景）不适用本段。
                _has_real_answer = bool((_generated_answer or "").strip()) \
                    and (generation_metrics.get("S6_answer_correctness") is not None)
                if _has_real_answer and not should_reject:
                    passed = passed and generation_metrics.get("S6_answer_correctness", 0) >= 0.5
                    # 忠实度门值：LLM judge 可用时以其为权威（token 命中式
                    # S7 对表格数字/单位答案系统性低估——UFQ-012 事实 3/3、
                    # judge 忠实 1.0，token 版仅 0.667）；judge 缺席回落 S7。
                    _judge_faith = generation_metrics.get("judge_faithfulness")
                    if _judge_faith is not None:
                        passed = passed and _judge_faith >= 0.8
                    else:
                        passed = passed and generation_metrics.get("S7_faithfulness", 0) >= 0.8
                    if required_facts:
                        passed = passed and required_fact_coverage == 1.0
                if _has_real_answer and should_reject:
                    from backend.evaluation.dataset.assertions import is_refusal

                    passed = passed and is_refusal(_generated_answer)

                if managed_answer and not should_reject:
                    from backend.evaluation.dataset.assertions import check_assertions

                    checks = check_assertions(_generated_answer, case.metadata.get("assertions", []))
                    generation_metrics["assertions_passed"] = float(all(checks))
                    passed = passed and all(checks)
                if should_reject and _generated_answer:
                    from backend.evaluation.dataset.assertions import is_refusal

                    passed = passed and is_refusal(_generated_answer)

                # 保留原质量指标；完整链路不能把失败降级当作完整验收。
                incomplete_reason = None
                if ablation_mode == "full":
                    if any(sp["type"] == "rerank" and sp["status"] == "error"
                           for sp in trace_spans):
                        incomplete_reason = "rerank_failed"
                    elif scope.multiquery and any(
                        sp["span_id"] == "query_rewrite"
                        and sp["status"] in {"timeout", "error"}
                        for sp in trace_spans
                    ):
                        incomplete_reason = "multi_query_rewrite_incomplete"
                if incomplete_reason:
                    passed = False

                _tok_after = _get_token_usage()
                _case_prompt_tokens = _tok_after["prompt_tokens"] - _tok_before["prompt_tokens"]
                _case_completion_tokens = _tok_after["completion_tokens"] - _tok_before["completion_tokens"]

                # ── 结果瘦身（--full-trace 保留全量）──
                # per_case JSON 原样携带完整 page_content + 全部 span 的
                # input/output，报告体积随检索量线性膨胀。默认只保留
                # snippet（前 200 字）与 span 的 metrics 摘要。
                # 注意：瘦身在全部打分完成之后执行，不影响指标计算。
                if not kwargs.get("full_trace", False):
                    details = [
                        {k: v for k, v in d.items() if k != "page_content"}
                        for d in details
                    ]

                result_holder.append(EvalResult(
                    case_id=case.id, module="rag",
                    status="pass" if passed else "fail",
                    expected=case.expected,
                    actual={
                        "question": question,
                        "kb_id": kb_id,
                        "fixture_set": scope.fixture_set,
                        "evaluation_scope": scope.as_dict(),
                        "department": department,
                        "retrieved_docs": actual_doc_strs[:10],
                        "retrieved_departments": sorted(retrieved_depts),
                        "dept_leak": dept_leak,
                        "details": details,
                        "pipeline": {**pipeline_info, "gate_mode": gate, "query_type": case.metadata.get("query_type", "")},
                        "stage_metrics": stage_metrics,
                        "execution_complete": incomplete_reason is None,
                        "incomplete_reason": incomplete_reason,
                        "generated_answer": _generated_answer or None,
                        "rejection": {
                            "confidence": confidence,
                            "reject_gate": reject_gate,
                            "reject_reason": reject_reason,
                            "top1_rerank_score": scored_details[0].get("rerank_score") if scored_details else None,
                            "query_entities": query_entities or None,
                            "entity_absent": entity_absent,
                            # §4 权限范围消费方留痕：请求者持有权限 + 越权证据数
                            "user_permissions": sorted(_user_perms) or ["general"],
                            "permission_denied_count": len(_denied_details),
                            # §6 版本治理消费方留痕（R4）：要求 + 窗口剔除数 +
                            # 链候选 + 冲突留证（缺失不猜 → gate=version）
                            "version_requirement": _vreq,
                            "version_filtered_count": len(_v_denied_details),
                            "version_candidates": _v_candidates,
                            "version_conflicts": _v_conflicts,
                        },
                        # EVD-02：router 决策证据——RAG 评测直连检索链（不经
                        # router），诚实标注未捕获及原因，不伪造 tier/domain
                        "router": {
                            "captured": False,
                            "reason": "rag_eval_direct_no_router",
                        },
                        "trace": {
                            "trace_id": trace.id,
                            "total_spans": len(trace_spans),
                            "total_trace_ms": total_trace_ms,
                            "prompt_tokens": _case_prompt_tokens,
                            "completion_tokens": _case_completion_tokens,
                            "spans": trace_spans,
                        },
                    },
                    metrics={
                        # P0-02：None-safe 取整——不可计算指标（无 expected 集）
                        # 保持 None，禁止 round(None) 把用例打成 error（CI 实测回归）
                        "recall@5": r5 if r5 is None else round(r5, 4),
                        "recall@10": r10 if r10 is None else round(r10, 4),
                        "precision@5": round(precision_at_k(actual_doc_strs, expected_doc_strs, 5), 4),
                        "context_noise@10": (lambda v: None if v is None else round(v, 4))(
                            context_noise_rate(actual_doc_strs, expected_doc_strs, 10)),
                        "mrr": mrr_val if mrr_val is None else round(mrr_val, 4),
                        "ndcg@10": ndcg_val if ndcg_val is None else round(ndcg_val, 4),
                        "chunk_recall": round(chunk_recall, 4),
                        **({"top1_accuracy": round(top1_accuracy, 4)} if top1_accuracy is not None else {}),
                        **({"reject_top1_accuracy": round(reject_top1_accuracy, 4)} if reject_top1_accuracy is not None else {}),
                        "dept_leak": int(dept_leak),
                        **({"reject_accuracy": round(reject_accuracy, 4)} if reject_accuracy is not None else {}),
                        **({f"gen_{k}": round(v, 4) if v is not None else None for k, v in generation_metrics.items()} if generation_metrics else {}),
                        **({k: round(v, 4) if v is not None else None for k, v in semantic_metrics.items()} if semantic_metrics else {}),
                        **({k: (v if k == "ragas_reason" else (round(v, 4) if v is not None else None)) for k, v in ragas_metrics.items()} if ragas_metrics else {}),
                        **({"required_fact_coverage": round(required_fact_coverage, 4)} if required_fact_coverage is not None else {}),
                        **({"false_answer_rate": round(false_answer_rate, 4)} if false_answer_rate is not None else {}),
                        **({"citation_accuracy": round(citation_accuracy, 4)} if citation_accuracy is not None else {}),
                        **({"citation_completeness": round(citation_completeness, 4)} if citation_completeness is not None else {}),
                        **({"multi_hop_success": round(multi_hop_success, 4)} if multi_hop_success is not None else {}),
                    },
                    duration_ms=int((time.time() - t0) * 1000),
                ))
            except Exception as e:
                # EVD-08：异常多发生在检索/生成段；judge/ragas 段各自有
                # try 包裹不会到这里。error_stage 供前端徽标与排查定位。
                _err_text = str(e)
                _stage = "retrieval"
                if "RAGAS" in _err_text or "ragas" in _err_text:
                    _stage = "ragas"
                elif "Judge" in _err_text or "judge" in _err_text:
                    _stage = "judge"
                elif "ollama" in _err_text.lower() or "generate" in _err_text.lower():
                    _stage = "generation"
                trace_error_stage = _stage
                result_holder.append(EvalResult(
                    case_id=case.id, module="rag", status="error",
                    expected=case.expected,
                    actual={
                        "question": case.question,
                        "kb_id": case.metadata.get("kb_id", "default"),
                        "fixture_set": scope.fixture_set,
                        "evaluation_scope": scope.as_dict(),
                        **({"trace": {"trace_id": trace.id}} if trace is not None else {}),
                    },
                    error_msg=_err_text, error_stage=_stage,
                    duration_ms=int((time.time() - t0) * 1000),
                ))
            if trace is not None:
                _finish_eval_processing_span(
                    trace_collector,
                    processing_span,
                    error_stage=trace_error_stage,
                )
                _finish_eval_trace(
                    trace,
                    answer=_generated_answer,
                    total_ms=int((time.time() - t0) * 1000),
                    error_stage=trace_error_stage,
                    model=str(kwargs.get("model") or ""),
                    provider=str(kwargs.get("provider") or ""),
                )
                _sync_eval_trace_result(
                    trace,
                    result_holder,
                    full_trace=bool(kwargs.get("full_trace", False)),
                )
            _checkpoint_case_result(checkpoint_file, result_holder)
        return result_holder[0], (deferred_holder[0] if deferred_holder else None)

    def _eval_case(case: TestCase) -> tuple[EvalResult, dict | None]:
        from backend.evaluation.managed_tasks import managed_case_budget

        with managed_case_budget(case, run_id):
            return _eval_case_inner(case)

    # ── 用例执行（workers=1 串行；>1 线程池并发，结果按用例顺序组装）──
    # 检索器/模型为可复用单例，case 间无共享可变状态；本地 Ollama 生成
    # 仍会在服务端排队，并发收益主要来自检索/打分/云端调用场景
    workers = max(1, int(kwargs.get("workers") or 1))
    # 五期守卫（C5-1~C5-5）：取消轮询 / 整批 deadline / token 熔断 /
    # 单条超时，全部默认关或宽松，见 run_guards 模块口径
    from backend.evaluation import run_guards
    guard = run_guards.RunGuard(
        str(kwargs.get("run_id") or ""),
        actor=str(os.getenv("EVAL_TRIGGERED_BY", "") or ""),
    )
    case_timeout_s = run_guards.CASE_TIMEOUT_SECONDS

    def _guarded_case(case: TestCase) -> tuple[EvalResult, dict | None]:
        """C5-1：单条 case 超时包装，并保留延迟评测任务。

        ``_eval_case`` 的第二个返回值承载 RAGAS deferred 输入。此前这里
        只返回 ``EvalResult``，导致串行/并发两条路径都静默丢弃 RAGAS
        任务，报告虽标记 ``self+ragas``，实际 ``ragas_samples`` 却始终为 0。
        """
        from backend.evaluation.managed_tasks import case_boundary

        boundary = case_boundary.get()
        if boundary:
            boundary(case.id)
        if case_timeout_s <= 0:
            return _eval_case(case)
        executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        try:
            return _submit_with_context(executor, lambda: _eval_case(case)).result(
                timeout=case_timeout_s
            )
        except concurrent.futures.TimeoutError:
            logger.warning(
                "[RAG eval] %s 单条超时（>%ss），记 error（checkpoint 不写，续跑重试）",
                case.id, case_timeout_s,
            )
            return (
                EvalResult(
                    case_id=case.id, module="rag", status="error",
                    expected=case.expected, actual={"question": case.question},
                    error_msg=f"case timeout after {case_timeout_s}s",
                    error_stage="timeout",
                    duration_ms=case_timeout_s * 1000,
                ),
                None,
            )
        finally:
            executor.shutdown(wait=False, cancel_futures=True)

    def _skip_remaining(pending_cases: list[TestCase], reason: str) -> list[EvalResult]:
        """守卫触发后剩余样本记 skip（已完结果保留，不覆盖不重跑）。"""
        return [
            EvalResult(
                case_id=c.id, module="rag", status="skip",
                expected=c.expected, actual={"question": c.question},
                error_msg=reason, error_stage=reason,
            )
            for c in pending_cases
        ]

    pending = [c for c in cases if c.id not in done_results]
    evaluated: dict[str, tuple[EvalResult, dict | None]] = {}
    stop_reason = ""
    if workers > 1 and pending:
        logger.info(f"[RAG eval] 并发执行 {len(pending)} 条用例 (workers={workers})")
        _pool = concurrent.futures.ThreadPoolExecutor(max_workers=workers)
        try:
            _futures: dict[concurrent.futures.Future, TestCase] = {}
            for c in pending:
                if stop_reason:
                    break
                _futures[_submit_with_context(_pool, _guarded_case, c)] = c
            remaining = [c for c in pending if c.id not in _futures and c.id not in evaluated]
            for _fut in concurrent.futures.as_completed(_futures):
                _c = _futures[_fut]
                try:
                    evaluated[_c.id] = _fut.result()
                except Exception as e:  # noqa: BLE001 — 单条异常不丢批
                    evaluated[_c.id] = (EvalResult(
                        case_id=_c.id, module="rag", status="error",
                        expected=_c.expected, actual={"question": _c.question},
                        error_msg=str(e), error_stage="aggregate",
                    ), None)
                if not stop_reason:
                    stop_reason = guard.blocking_reason()
                    if stop_reason:
                        for f2 in _futures:
                            f2.cancel()
                        remaining = [
                            c for c in pending if c.id not in evaluated
                        ]
                        break
            if stop_reason and remaining:
                for r in _skip_remaining(remaining, stop_reason):
                    evaluated[r.case_id] = (r, None)
        finally:
            _pool.shutdown(wait=False, cancel_futures=True)
    else:
        for c in pending:
            if not stop_reason:
                stop_reason = guard.blocking_reason()
            if stop_reason:
                break
            evaluated[c.id] = _guarded_case(c)
        if stop_reason:
            remaining = [c for c in pending if c.id not in evaluated]
            for r in _skip_remaining(remaining, stop_reason):
                evaluated[r.case_id] = (r, None)
    for c in cases:
        if c.id in done_results:
            results.append(done_results[c.id])
            # C2-4/RUN-06：断点补跑——checkpoint 有自研结果但缺 RAGAS 分值
            # 的样本，从 answers.jsonl 还原输入重新入批量队列（成功样本不重跑）
            bf_input = ragas_backfill.get(c.id)
            if bf_input is not None and not kwargs.get("no_ragas", False):
                _deferred_ragas.append((len(results) - 1, c, {
                    "no_ragas": False,
                    "ragas_level": kwargs.get("ragas_level", "standard"),
                    "ragas_input": bf_input,
                }, {}))
            continue
        _result, _deferred = evaluated[c.id]
        results.append(_result)
        if _deferred is not None:
            _deferred_ragas.append((len(results) - 1, *_deferred))
        if _result.status != "error":
            _append_result_checkpoint(checkpoint_file, _result)


    # === RAGAS 并行评估（所有 case 批量并发）===
    # 整段包 try/except：RAGAS 阶段失败不应吞掉前面几十条已完成用例的结果
    if _deferred_ragas:
        _ragas_workers = int(kwargs.get("ragas_workers", 2))
        logger.info(f"[RAGAS] 并行评估 {len(_deferred_ragas)} 个 case（workers={_ragas_workers}）")
        try:
            # 守卫（取消/deadline/token 熔断）已触发 → 不再启动 RAGAS 批量，
            # 避免熔断后继续向 provider 轰炸（COST-10/C5-4）
            _guard_stop = guard.blocking_reason()
            if _guard_stop:
                logger.warning("[RAGAS] 守卫已触发（%s），跳过 RAGAS 批量阶段", _guard_stop)
                for result_idx, case, _ctx, _d in _deferred_ragas:
                    if result_idx < len(results):
                        results[result_idx].metrics["ragas_reason"] = _guard_stop
                        results[result_idx].error_stage = _guard_stop
            else:
                from backend.evaluation.evaluators.ragas_provider import RagasEvaluator
                from backend.evaluation.ragas_bridge import (
                    _get_embeddings,
                    _get_llm,
                    probe_eval_llm,
                )
                # C4-7：批量启动前连通性探针——不通整段 skip 并留原因，
                # 失败→unavailable 是设计语义，不伪造分数不硬等待
                probe_ok, probe_err = probe_eval_llm()
                if not probe_ok:
                    logger.error(
                        "[RAGAS] eval_gen 不可用，%d 个样本记 judge_unavailable",
                        len(_deferred_ragas),
                    )
                    for result_idx, _case, _ctx, _d in _deferred_ragas:
                        if result_idx < len(results):
                            results[result_idx].metrics["ragas_reason"] = "judge_unavailable"
                            results[result_idx].error_stage = "ragas"
                    _deferred_ragas.clear()
                else:
                    _get_llm()
                    _get_embeddings()
                    breaker = guard.provider_breaker

                    def _run_ragas(job):
                        result_idx, case, eval_ctx, ragas_metrics_dict = job
                        # C5-5：熔断冷却期直接跳过（不轰炸 provider），留 reason 可辨
                        if not breaker.allow():
                            ragas_metrics_dict["ragas_reason"] = "provider_breaker_open"
                            return
                        ragas_eval = RagasEvaluator()
                        if ragas_eval.should_run(case, eval_ctx):
                            m = ragas_eval.evaluate(case, eval_ctx)
                            ragas_metrics_dict.update(m)
                            got_value = any(
                                k.startswith("ragas_") and k != "ragas_reason"
                                and isinstance(v, (int, float))
                                for k, v in m.items()
                            )
                            if got_value:
                                breaker.record_success()
                            else:
                                breaker.record_failure(
                                    run_id=str(kwargs.get("run_id") or ""),
                                )

                    _ragas_pool = concurrent.futures.ThreadPoolExecutor(max_workers=_ragas_workers)
                    try:
                        _ragas_futures = [
                            _submit_with_context(_ragas_pool, _run_ragas, j)
                            for j in _deferred_ragas
                        ]
                        for i, fut in enumerate(concurrent.futures.as_completed(_ragas_futures)):
                            try:
                                fut.result()
                            except Exception as e:
                                logger.warning(f"[RAGAS] 并行评估失败 ({i}): {e}")
                    finally:
                        _ragas_pool.shutdown(wait=False, cancel_futures=True)

                    # 更新 results 中的 RAGAS 指标
                    for result_idx, case, eval_ctx, ragas_metrics_dict in _deferred_ragas:
                        if ragas_metrics_dict and result_idx < len(results):
                            r = results[result_idx]
                            r.metrics.update(
                                {k: (v if k == "ragas_reason" else (round(v, 4) if v is not None else None))
                                 for k, v in ragas_metrics_dict.items()}
                            )
                            # checkpoint 重新追加（读取时同 case_id 后行覆盖前行）
                            _append_result_checkpoint(checkpoint_file, r)
        except Exception as e:
            logger.error(f"[RAGAS] 批量评估阶段失败（保留已完成用例结果）: {e}", exc_info=True)

    return results


register_runner("rag", _run_rag, needs_live=False)
