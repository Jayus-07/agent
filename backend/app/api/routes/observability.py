"""可观测性 REST API — traces / metrics / resources / alerts / graph

Trace 采集入口：backend.observability.tracer.trace_collector。
持久化由 backend.observability.trace_store.get_trace_store() 委托
backend.observability.trace_store_pg.PostgresTraceStore。
实际存储与访问控制以当前实现及部署配置为准。
"""

import os
import json
import time
import hashlib
import threading
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query, HTTPException, Request
from pydantic import BaseModel
from fastapi.responses import JSONResponse, Response

from backend.shared.logger import logger

from backend.observability.topology import NODE_LABELS, graph_topology
from backend.observability.resource import resource_monitor
from backend.rag.metrics import metrics_collector
from backend.observability.tracer import trace_collector, TraceRecord, Span
from backend.observability.trace_store import (
    _MAX_ROWS as TRACE_RETENTION_LIMIT,
    get_trace_store,
)
from backend.memory.database import AsyncSessionLocal


# -- Trace 读取的统一身份闸（2026-10-10 管理端/API 主题）------------
#
# 此前 /observability/traces 与 /observability/traces/{id} 完全没有后端
# 授权：router 与端点均无守卫，网关 ROLE_GATE_PREFIXES 也不覆盖该前缀，
# 于是任何经网关验签的 viewer 都能读取完整 Trace（含 prompt/answer、
# 用户问题、session/user 标识），且默认 detail_level=full 不做脱敏。
#
# 这里复用既有依赖 deps.require_user_actor（仅 JWT 用户身份）——与
# gateway-access-logs 的 require_admin_operator 同源的收敛实现。采用
# Depends 而非函数内判断，是为了让后端直连同样受保护：守卫由 FastAPI
# 依赖系统强制执行，不依赖任何客户端行为，也不依赖网关照做角色门。
async def _require_trace_reader(request: Request):
    """Trace 读取身份闸：返回 OperatorIdentity，供端点继续做资源级判定。"""
    from backend.app.api.deps import require_user_actor

    return await require_user_actor(request)


async def _require_observability_admin(request: Request):
    """只允许管理员查看全局告警日志和 Skill 健康聚合。"""
    from backend.app.api.deps import require_admin_user

    return await require_admin_user(request)


# 2026-11-09 审计收口：可观测性路由整体要求登录身份。
# 此前只有部分端点单独加了守卫，/rag-traces*、/tokens/*、/graph、
# /gateway-access-logs、/system-health 等仍可匿名读取；改为 router 级
# 依赖，后端直连也必须先通过 require_user_actor（管理端点仍额外要求 admin）。
router = APIRouter(
    prefix="/observability",
    tags=["可观测性"],
    dependencies=[Depends(_require_trace_reader)],
)


# ═══════════════════════════════════════════════════
# 敏感接口收口 —— 网关审计类端点（汇总文档 A3，2026-09-16）
# ═══════════════════════════════════════════════════
#
# 收口前：网关对「无 Bearer 但有 X-API-Key」的请求直接放行（打标 api-key），
# 后端中间件只比对该 Key；而该 Key 正是前端的 NEXT_PUBLIC_API_KEY——编译进
# 浏览器 bundle 的**公开值**。实测仅凭此 Key（无需登录）即可 200 拿到完整
# 网关访问审计明细。同时网关角色闸 ROLE_GATE_PREFIXES 未覆盖 observability，
# 任何 viewer 登录用户也能读全部审计数据。
#
# 收口为：仅允许「经网关验签的 JWT 用户且 role=admin」访问。
#   - 服务凭据通道（X-Internal-Token）**不再**放行：这两个端点是管理端页面
#     专用，无服务间消费方，收窄通道可一并堵住 api-key 匿名访问；
#   - 开关 SENSITIVE_API_GUARD_MODE=audit 可回到「仅记日志、行为不变」，
#     用于灰度回退（与汇总文档 A3 的 audit 先行策略一致）。

def _sensitive_guard_mode() -> str:
    # 2026-09-16 动态化：DB 覆盖层（免重启）→ env 兜底，见 services/sys_config.py
    from backend.services.sys_config import get_mode
    return get_mode("SENSITIVE_API_GUARD_MODE")


async def require_admin_operator(request: Request) -> None:
    """网关审计类端点的管理员闸（A3 收口；enforce 默认 / audit 只读可回退）。

    2026-11-08 安全审计修复（sensitive-api-guard.audit-non-admin-bypass）：
    audit 灰度只放宽**只读**请求；写操作（如任务中心 retry/revoke/
    reexecute）即使 audit 也按管理员闸 enforce。
    """
    from backend.app.api.deps import (  # 局部导入避免循环依赖
        is_platform_admin,
        is_read_only_request,
        resolve_operator_role,
    )

    ident = await resolve_operator_role(request)
    # actor 形如 "user:<id>"（JWT 通道）或 "service:internal-token"（服务凭据）
    if is_platform_admin(ident.role) and ident.actor.startswith("user:"):
        return
    if _sensitive_guard_mode() == "audit" and is_read_only_request(request):
        logger.warning(
            f"[SensitiveGuard] audit 模式放行只读访问网关审计数据: "
            f"actor={ident.actor} role={ident.role} "
            f"method={request.method} path={request.url.path}"
        )
        return
    raise HTTPException(
        status_code=403,
        detail={
            "error": "Forbidden",
            "message": "网关访问审计数据仅限管理员（role=admin）访问；"
                       "服务级 API Key 通道不可访问（该 Key 会下发到浏览器）",
        },
    )


# ═══════════════════════════════════════════════════
# 适配器：TraceRecord + Span → 前端 TraceRecord DTO
# ═══════════════════════════════════════════════════

from backend.app.api.routes._trace_dto import (  # noqa: E402
    to_span_dto as _to_span_dto,
    to_trace_dto as _to_trace_dto,
    stored_dict_to_dto as _stored_dict_to_dto,
    backfill_usage_from_llm_store as _backfill_usage,
)
from backend.observability.error_taxonomy import is_not_configured_text  # noqa: E402
from backend.observability.trace_source import (  # noqa: E402
    SOURCE_AI_ASSISTANT,
    SOURCE_CS,
    SOURCE_TRAVEL,
    SOURCE_UNKNOWN,
    classify_trace_source,
)


# ═══════════════════════════════════════════════════
# Traces
# ═══════════════════════════════════════════════════

def _trace_value(record, key: str, default=None):
    return record.get(key, default) if isinstance(record, dict) else getattr(record, key, default)


def _trace_tags(record) -> dict:
    tags = _trace_value(record, "tags", {})
    return tags if isinstance(tags, dict) else {}


def _evaluation_trace_domain(record) -> str:
    """按评测中心的业务域规则给 Trace 归类，供服务端先筛选再分页。"""
    workflow = str(_trace_value(record, "workflow_name", "") or "").strip().lower()
    workflow_kind = str(_trace_value(record, "workflow_kind", "") or "").strip().lower()
    metadata = _trace_value(record, "metadata", {}) or {}
    metadata = metadata if isinstance(metadata, dict) else {}
    metadata_domain = str(metadata.get("domain") or "").strip().lower()
    aliases = {
        "rag": "rag",
        "sql": "sql",
        "cs": "cs",
        "customer_service": "cs",
        "travel": "travel",
        "travel-provider": "travel",
        "planner": "planner",
        "tool": "planner",
        "e2e": "e2e",
        "agent": "agent",
    }
    if metadata_domain in aliases:
        return aliases[metadata_domain]
    if "e2e" in workflow:
        return "e2e"

    source = classify_trace_source(workflow, _trace_tags(record))
    if source == SOURCE_TRAVEL or "travel" in workflow:
        return "travel"
    if source == SOURCE_CS or "customer_service" in workflow or workflow == "cs":
        return "cs"
    if "sql" in workflow:
        return "sql"
    if (
        workflow_kind == "knowledge_index"
        or workflow == "knowledge_index"
        or metadata.get("workflow_kind") == "knowledge_index"
        or "rag" in workflow
    ):
        return "rag"
    if "planner" in workflow or "tool" in workflow:
        return "planner"
    return "agent"


def _trace_run_status(record) -> str:
    """与运行监控 DTO 一致的安全终态分类，不读取或解析自由文本。"""
    status = str(_trace_value(record, "status", "") or "").strip().lower()
    metadata = _trace_value(record, "metadata", {}) or {}
    outcome = metadata.get("business_outcome") if isinstance(metadata, dict) else None
    if status == "success" and outcome in {"failed", "degraded", "partial"}:
        return outcome
    error = _trace_value(record, "error", {}) or {}
    if status == "success" and isinstance(error, dict) and error:
        return "error"
    known = {
        "success", "failed", "error", "degraded", "partial", "timeout",
        "cancelled", "rejected", "running",
    }
    if status in known:
        return status
    if status:
        return "unknown"
    if isinstance(error, dict) and error:
        return "error"
    return "unknown"


def _as_utc_datetime(value) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _filter_authorized_traces(
    records: list,
    *,
    request: Request | None,
    reader,
    workflow_name: str | None = None,
    session_id: str | None = None,
    has_tag: str | None = None,
    has_tool: str | None = None,
    source: str | None = None,
    status: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    exclude_running: bool = False,
    model: str | None = None,
    kb_id: str | None = None,
    query: str | None = None,
    eval_domain: str | None = None,
) -> list:
    if request is not None:
        from backend.app.api.routes._trace_authz import trace_visible_to

        role = getattr(reader, "role", "") or ""
        records = [r for r in records if trace_visible_to(request, r, role=role)]

    since_utc = _as_utc_datetime(since)
    until_utc = _as_utc_datetime(until)
    normalized_status = (status or "").strip().lower()
    normalized_query = (query or "").strip().lower()
    normalized_eval_domain = (eval_domain or "").strip().lower()
    result = []
    for record in records:
        if (
            normalized_eval_domain
            and _evaluation_trace_domain(record) != normalized_eval_domain
        ):
            continue
        if workflow_name and _trace_value(record, "workflow_name", "") != workflow_name:
            continue
        if session_id and _trace_value(record, "session_id", "") != session_id:
            continue
        tags = _trace_tags(record)
        if has_tag and has_tag not in tags:
            continue
        if source and classify_trace_source(
            _trace_value(record, "workflow_name", ""), tags,
        ) != source:
            continue
        if has_tool:
            spans = _trace_value(record, "spans", []) or []
            if not any(
                _trace_value(span, "type", "") == "tool_call"
                and (
                    (
                        (_trace_value(span, "input", {}) or {}).get("tool")
                        if isinstance(_trace_value(span, "input", {}), dict)
                        else None
                    ) == has_tool
                    or str(_trace_value(span, "name", "")).endswith(has_tool)
                )
                for span in spans
            ):
                continue
        run_status = _trace_run_status(record)
        if normalized_status and normalized_status != "all" and run_status != normalized_status:
            continue
        if exclude_running and run_status == "running":
            continue
        if since_utc is not None or until_utc is not None:
            timestamp = _as_utc_datetime(_trace_value(record, "timestamp", ""))
            if timestamp is None:
                continue
            if since_utc is not None and timestamp < since_utc:
                continue
            if until_utc is not None and timestamp > until_utc:
                continue
        if model:
            record_model = _trace_value(record, "model", "")
            model_name = record_model.get("name", "") if isinstance(record_model, dict) else record_model
            if model_name != model:
                continue
        if kb_id:
            metadata = _trace_value(record, "metadata", {}) or {}
            if tags.get("kb_id") != kb_id and metadata.get("kb_id") != kb_id:
                continue
        if normalized_query:
            searchable = (
                _trace_value(record, "id", ""),
                _trace_value(record, "request_id", ""),
                _trace_value(record, "workflow_name", ""),
                classify_trace_source(_trace_value(record, "workflow_name", ""), tags),
            )
            if not any(normalized_query in str(value or "").lower() for value in searchable):
                continue
        result.append(record)
    return result


def _trace_filter_facets(records: list) -> dict[str, list[str]]:
    """从已授权留存 Trace 中提取筛选维度，不依赖当前页或选中筛选项。"""
    workflow_names: set[str] = set()
    models: set[str] = set()
    kb_ids: set[str] = set()
    for record in records:
        workflow_name = _trace_value(record, "workflow_name", "")
        if isinstance(workflow_name, str) and workflow_name.strip():
            workflow_names.add(workflow_name.strip())

        model = _trace_value(record, "model", "")
        model_name = model.get("name", "") if isinstance(model, dict) else model
        if isinstance(model_name, str) and model_name.strip():
            models.add(model_name.strip())

        tags = _trace_tags(record)
        metadata = _trace_value(record, "metadata", {}) or {}
        kb_id = tags.get("kb_id") or (
            metadata.get("kb_id") if isinstance(metadata, dict) else None
        )
        if isinstance(kb_id, str) and kb_id.strip():
            kb_ids.add(kb_id.strip())
    return {
        "workflow_names": sorted(workflow_names),
        "models": sorted(models),
        "kb_ids": sorted(kb_ids),
    }

@router.get("/traces")
async def list_traces(
        request: Request = None,  # type: ignore[assignment]
        limit: int = Query(20, ge=1, le=200),
        offset: int = Query(0, ge=0, le=TRACE_RETENTION_LIMIT),
        workflow_name: str | None = Query(None),
        session_id: str | None = Query(None),
        has_tag: str | None = Query(None),
        has_tool: str | None = Query(None),
        source: str | None = Query(None),
        status: str | None = Query(None),
        since: datetime | None = Query(None),
        until: datetime | None = Query(None),
        exclude_running: bool = Query(False),
        model: str | None = Query(None),
        kb_id: str | None = Query(None),
        query: str | None = Query(None),
        eval_domain: str | None = Query(
            None,
            pattern="^(rag|sql|cs|travel|planner|e2e|agent)$",
        ),
        _reader=Depends(_require_trace_reader)):
    """在当前 TraceStore 留存范围内筛选并分页返回已授权 Trace。

    workflow_name / session_id 服务端过滤：前端不再拉 200 条本地 filter。
    has_tag：按 tags 键存在性过滤（支持按运行标签定位历史 Trace）。
    has_tool：按 tool_call span 的契约名过滤（span input.tool，治理埋点落键；
    旧 trace 无该键时回退 span name 后缀匹配）——/tools 页失败行「Trace 下钻」
    用它，键与契约 lock/指标同口径。
    source：来源三分类过滤（travel|cs|ai_assistant，2026-10-08 #12），分类
    唯一出口 observability.trace_source；未知值忽略（不 422，前端下拉不产生）。
    eval_domain：评测中心业务域过滤；先于分页执行，total 与当前页使用同一口径。
    """
    # 单测直调 handler 时，FastAPI 的 Query 默认对象不是普通值；归一后继续
    # 沿用同一过滤逻辑。HTTP 请求始终由依赖注入身份并执行资源级授权。
    workflow_name = workflow_name if isinstance(workflow_name, str) else None
    session_id = session_id if isinstance(session_id, str) else None
    has_tag = has_tag if isinstance(has_tag, str) else None
    has_tool = has_tool if isinstance(has_tool, str) else None
    source = source if isinstance(source, str) else None
    status = status if isinstance(status, str) else None
    since = since if isinstance(since, datetime) else None
    until = until if isinstance(until, datetime) else None
    model = model if isinstance(model, str) else None
    kb_id = kb_id if isinstance(kb_id, str) else None
    query = query if isinstance(query, str) else None
    eval_domain = eval_domain if isinstance(eval_domain, str) else None
    exclude_running = exclude_running if isinstance(exclude_running, bool) else False
    limit = limit if isinstance(limit, int) else 20
    offset = offset if isinstance(offset, int) else 0

    # TraceStore 的持久留存上限为 5,000 条。先对这一留存集执行授权和筛选，
    # 再切页，确保总数与页面数据采用相同的租户/资源范围。
    stored = trace_collector.list(
        TRACE_RETENTION_LIMIT, include_spans=bool(has_tool),
    ) if has_tool else trace_collector.list(TRACE_RETENTION_LIMIT)
    authorized = _filter_authorized_traces(
        stored, request=request, reader=_reader,
    )
    facets = _trace_filter_facets(authorized)
    filtered = _filter_authorized_traces(
        authorized, request=None, reader=_reader,
        workflow_name=workflow_name, session_id=session_id,
        has_tag=has_tag, has_tool=has_tool, source=source,
        status=status, since=since, until=until,
        exclude_running=exclude_running, model=model, kb_id=kb_id,
        query=query, eval_domain=eval_domain,
    )
    page = filtered[offset:offset + limit]
    traces = [_stored_dict_to_dto(d) if isinstance(d, dict) else _to_trace_dto(d)
              for d in page]
    return {
        "traces": traces,
        "total": len(filtered),
        "offset": offset,
        "limit": limit,
        "has_more": offset + len(page) < len(filtered),
        "retention_limit": TRACE_RETENTION_LIMIT,
        "facets": facets,
    }


@router.get("/traces/stats")
async def trace_stats(
        request: Request = None,  # type: ignore[assignment]
        hours: float = Query(24, gt=0, le=24 * 30),
        workflow_name: str | None = Query(None),
        _reader=Depends(_require_trace_reader)):
    """在已授权范围内统计 TraceStore 最近 5,000 条留存记录。"""
    from datetime import timedelta

    hours = hours if isinstance(hours, (int, float)) else 24
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    rows = trace_collector.list(TRACE_RETENTION_LIMIT)
    rows = _filter_authorized_traces(
        rows, request=request, reader=_reader,
        workflow_name=workflow_name if isinstance(workflow_name, str) else None,
        since=cutoff, until=datetime.now(timezone.utc),
    )
    statuses = [(_trace_run_status(row), row) for row in rows]
    running_count = sum(1 for status, _row in statuses if status == "running")
    listable = [(status, row) for status, row in statuses if status != "running"]
    counts = {
        "success": 0, "failed": 0, "error": 0, "degraded": 0,
        "partial": 0, "timeout": 0, "cancelled": 0, "rejected": 0,
        "unknown": 0,
    }
    for status, _row in listable:
        if status in counts:
            counts[status] += 1
        else:
            counts["unknown"] += 1

    terminal = [
        row for status, row in listable
        if status not in {"unknown", "running"}
    ]
    durations = sorted(
        int(_trace_value(row, "duration_ms", 0) or 0)
        for row in terminal
        if int(_trace_value(row, "duration_ms", 0) or 0) > 0
    )
    duration_count = len(durations)
    p95 = durations[max(0, int((duration_count - 1) * 0.95))] if duration_count else 0
    error_count = counts["error"]
    success_rate = counts["success"] / len(terminal) if terminal else 0
    total_cost_usd = sum(
        float(_trace_value(row, "cost_usd", 0) or 0)
        for _status, row in listable
    )
    sources = {SOURCE_TRAVEL: 0, SOURCE_CS: 0, SOURCE_AI_ASSISTANT: 0}
    # 业务域分布（2026-10-30 管理端遗留收尾）：与 sources 同源
    # （classify_trace_source 单一事实源），补「其他」桶 + 每域错误计数，
    # 总览面板不再用 200 条样本聚合口径。
    by_domain: dict[str, dict[str, int]] = {
        SOURCE_TRAVEL: {"total": 0, "errors": 0},
        SOURCE_CS: {"total": 0, "errors": 0},
        SOURCE_AI_ASSISTANT: {"total": 0, "errors": 0},
        SOURCE_UNKNOWN: {"total": 0, "errors": 0},
    }
    for status, row in listable:
        source = classify_trace_source(
            _trace_value(row, "workflow_name", ""), _trace_tags(row),
        )
        if source in sources:
            sources[source] += 1
        domain_row = by_domain.setdefault(source, {"total": 0, "errors": 0})
        domain_row["total"] += 1
        if status in ("error", "failed"):
            domain_row["errors"] += 1
    return {
        # 保留旧字段以兼容旧面板消费者；total_24h 名称在 hours != 24 时仅作兼容字段。
        "total_24h": len(listable),
        "total": len(listable),
        "counts": counts,
        "running_count": running_count,
        "success_rate": round(success_rate, 3),
        "avg_duration_ms": round(sum(durations) / duration_count) if duration_count else 0,
        "p50_duration_ms": durations[max(0, int((duration_count - 1) * 0.50))] if duration_count else 0,
        "p95_duration_ms": p95,
        "error_count": error_count,
        "total_cost_usd": round(total_cost_usd, 6),
        "sources": sources,
        # 业务域分布（含 SOURCE_UNKNOWN「其他」桶；errors 只认 error/failed 终态）
        "by_domain": by_domain,
        "window_hours": hours,
        "records_considered": len(rows),
        "retention_limit": TRACE_RETENTION_LIMIT,
        "observed_at": datetime.now(timezone.utc).isoformat(),
    }


@router.get("/traces/active")
async def list_active_traces(request: Request,
                             _reader=Depends(_require_trace_reader)):
    """当前活跃的 trace（contextvar / thread_local 中）。

    2026-10-30 补齐授权（此前端点完全无守卫，是前端「运行中 BLOCKED」的根因）：
      ① 身份闸与其他 trace 端点同源（require_user_actor，仅 JWT 用户）；
      ② 资源级过滤复用 trace_visible_to——活跃记录的 tags（tenant_id/user_id，
         start() 时从权威请求上下文注入）是判定依据，无归属记录仅 super_admin 可见
         （从严口径，与其他端点一致）。
    """
    from backend.app.api.routes._trace_authz import trace_visible_to

    ident = _reader
    active = [
        t for t in trace_collector.list_active()
        if trace_visible_to(request, t, role=ident.role)
    ]
    return {"traces": [_stored_dict_to_dto(t) for t in active]}


@router.get("/cs-quality")
async def cs_quality_report(hours: float = Query(24, gt=0, le=24 * 30)):
    """CS 灰度质量报告：按 cs_variant 分组的路由一致率/兜底率/转人工率/时延 + 告警。"""
    from backend.observability.cs_quality_report import build_cs_quality_report
    return build_cs_quality_report(hours=hours)


@router.get("/traces/{trace_id}")
async def get_trace(trace_id: str, request: Request,
                     _reader=Depends(_require_trace_reader)):
    """获取单条 trace 完整详情。

    2026-10-10 管理端/API 主题：本端点此前**完全无后端授权**，任何通过网关
    验签的 viewer 都能读取含 prompt/answer/用户问题/session 标识的完整 Trace，
    且默认 detail_level=full 不做脱敏。现改为：
      ① 身份闸（require_trace_viewer，复用 deps 既有机制，后端直连同样受保护）；
      ② 资源级归属校验（租户 + 主体），越权统一返回 404 而非 403——
         避免以状态码差异泄露「该 trace 存在」这一事实。
    """
    from backend.app.api.routes._trace_authz import trace_visible_to

    ident = _reader

    # trace_collector.get() 直读 TraceStore；
    # 再保留一层 store 直读兜底（极端情况下 collector 异常）
    data = trace_collector.get(trace_id)
    store = None
    if data is None:
        try:
            store = get_trace_store()
            data = store.get(trace_id)
        except Exception as exc:
            logger.warning("Trace 详情存储不可用: %s", exc)
            raise HTTPException(status_code=503, detail="Trace 存储暂不可用") from exc
    if data is None:
        raise HTTPException(status_code=404, detail=f"Trace {trace_id} 不存在或已过期")
    # 资源级授权：无权访问按「不存在」处理，不泄露存在性。
    if not trace_visible_to(request, data, role=ident.role):
        raise HTTPException(status_code=404, detail=f"Trace {trace_id} 不存在或已过期")
    # 子 Trace 发现（远端 RAG Trace 在父请求超时/断连时可能未回传 ID，
    # 但已按 parent_id 落库）。每个子 Trace **独立执行资源级授权**，无权者
    # 不进入 children_ids，也不作为继续下钻的跳板；循环与深度均有上限。
    try:
        from backend.app.api.routes._trace_authz import (
            collect_authorized_children,
        )

        store = store or get_trace_store()
        authorized_children = collect_authorized_children(
            request, store, trace_id, role=ident.role,
        )
        if authorized_children:
            data = dict(data)
            known = list(data.get("children_ids") or [])
            seen = set(known)
            for child in authorized_children:
                child_id = child.get("id") or child.get("trace_id")
                if child_id and child_id not in seen:
                    known.append(child_id)
                    seen.add(child_id)
            data["children_ids"] = known
    except Exception:
        # 子关系补齐是增强能力：失败不得影响父 Trace 详情返回。
        logger.debug("Trace 子关系补齐失败: %s", trace_id, exc_info=True)
    # 读取时回填：存量 trace 的 usage/model/cost 以 llm_usage 明细补齐（历史数据兼容）
    _backfill_usage(data)
    dto = _to_trace_dto(data)  # 统一转为前端 DTO 格式
    # 内容读取审计（2026-10-30 错误诊断链路）：详情页展示问题/结果/错误原文后，
    # 「谁在何时看了哪条 Trace 的内容」必须可追溯。复用 security_events 旁路
    # 追加机制，软失败不影响读取；仅在实际下发内容（question/answer 非空）时记。
    if dto.get("question") or dto.get("answer_preview"):
        try:
            from backend.security.events import record_security_event

            record_security_event(
                "ADMIN_ACTION",
                category="trace_content_view",
                detail={"trace_id": trace_id},
                user_id=ident.actor or None,
            )
        except Exception:
            logger.debug("Trace 内容读取审计失败: %s", trace_id, exc_info=True)
    return dto


# ═══════════════════════════════════════════════════
# RAG Agent Traces（保留独立路由，向后兼容）
# ═══════════════════════════════════════════════════

@router.get("/rag-traces")
async def list_rag_traces(limit: int = Query(50, ge=1, le=200)):
    """最近 N 条 RAG Trace（与 /traces 共享数据源，仅保留向后兼容）"""
    traces = trace_collector.list(limit)
    return {"traces": [_stored_dict_to_dto(t) if isinstance(t, dict) else _to_trace_dto(t)
                       for t in traces]}


@router.get("/rag-traces/stream")
async def stream_rag_traces():
    """SSE 实时推送新 Trace（轮询式，1s 间隔）"""
    from fastapi.responses import StreamingResponse
    import asyncio

    async def event_stream():
        last_id = ""
        while True:
            traces = trace_collector.list(1)
            tid = traces[0].get("id") if traces and isinstance(traces[0], dict) \
                else (traces[0].id if traces else "")
            if traces and tid and tid != last_id:
                last_id = tid
                data = json.dumps(
                    _stored_dict_to_dto(traces[0]) if isinstance(traces[0], dict)
                    else _to_trace_dto(traces[0]),
                    ensure_ascii=False)
                yield f"data: {data}\n\n"
            await asyncio.sleep(1)

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@router.get("/rag-traces/{trace_id}")
async def get_rag_trace(trace_id: str):
    """获取单条 RAG Trace 详情（SQLite TraceStore）+ usage 读时回填（对齐通用端点）"""
    t = trace_collector.get(trace_id)
    if t is None:
        data = get_trace_store().get(trace_id)
        if data is None:
            raise HTTPException(status_code=404, detail=f"Trace {trace_id} 不存在或已过期")
        _backfill_usage(data)
        return data
    return _to_trace_dto(t)


# ═══════════════════════════════════════════════════
# Token 用量看板
# ═══════════════════════════════════════════════════

@router.get("/tokens/summary")
async def token_summary(days: int = Query(7, ge=1, le=365),
                        component: str | None = Query(None),
                        period: str = Query("day",
                                            description="趋势分桶粒度：day/month")):
    """Token 用量看板聚合（近 N 天）：总量 / 趋势 / 按模型细分 / 按币种分组。

    by_currency（M11）：CNY/USD 价格行分列——此前混进单一 cost_usd 总数。
    period=month（M11 尾项）：趋势按自然月分桶（monthly 键，查询现算）。

    数据源：llm_usage 明细表（每次调用一行，proxy/TokenTracker 层写入），
    按组件类型（llm/embedding/rerank）和模型精确聚合。

    Args:
        days: 时间窗天数（默认 7）
        component: 组件类型过滤（all/llm/embedding/rerank，默认 all）
        period: 趋势分桶粒度（day 默认 / month）
    """
    from backend.observability.llm_usage_store import get_llm_usage_store
    data = get_llm_usage_store().dashboard(days, component=component,
                                           period=period)
    data["days"] = days
    return data


@router.get("/tokens/breakdown")
async def token_breakdown(
    request: Request,
    days: int = Query(7, ge=1, le=365),
    group_by: str = Query("model",
                          description="聚合维度：user/tenant/model/skill/tool/domain"),
    component: str | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
):
    """M11（台账 D11）：用量/成本按六维聚合。

    skill/tool/domain 依赖 M5 归因列（空串=未归因桶——历史行或未接
    contextvar 的链路）。权限：管理员（成本归属含用户维度）。
    """
    await require_admin_operator(request)
    from backend.observability.llm_usage_store import get_llm_usage_store
    rows = get_llm_usage_store().breakdown(
        days=days, group_by=group_by, component=component, limit=limit)
    return {"group_by": group_by, "days": days, "rows": rows}


@router.get("/tokens/calls")
async def token_calls(days: int = Query(7, ge=1, le=365),
                      model: str | None = Query(None),
                      component: str | None = Query(None),
                      limit: int = Query(20, ge=1, le=200),
                      offset: int = Query(0, ge=0)):
    """调用明细（分页，最新在前）—— 每次调用的 token/成本记录。"""
    from backend.observability.llm_usage_store import get_llm_usage_store
    return get_llm_usage_store().list_calls(
        days=days, model=model, component=component, limit=limit, offset=offset)


# ═══════════════════════════════════════════════════
# Metrics
# ═══════════════════════════════════════════════════

@router.get("/metrics")
async def get_metrics():
    """聚合指标：Pipeline（成功率+P50/P95/P99）+ Retrieval（检索延迟/召回数）"""
    pipeline = trace_collector.compute_metrics()  # 替代已删的 trace_store
    retrieval = metrics_collector.summary()
    return {"pipeline": pipeline, "retrieval": retrieval}


# ═══════════════════════════════════════════════════
# Resources
# ═══════════════════════════════════════════════════

@router.get("/resources")
async def get_resources():
    """实时系统资源快照：CPU / Memory / 运行时间 / 请求计数"""
    return {
        "cpu": resource_monitor.get_cpu_info(),
        "memory": resource_monitor.get_memory_info(),
        "uptime_seconds": round(resource_monitor.get_uptime(), 1),
        "request_count": resource_monitor.request_count,
        "warning_count": resource_monitor.warning_count,
    }


# ═══════════════════════════════════════════════════
# Circuit Breakers（R2 熔断器状态）
# ═══════════════════════════════════════════════════

@router.get("/breakers")
async def get_breakers():
    """返回所有熔断器当前状态（CLOSED/OPEN/HALF_OPEN）"""
    from backend.infra.circuit_breaker import get_all_breakers
    return {"breakers": [cb.stats() for cb in get_all_breakers().values()]}


# ═══════════════════════════════════════════════════
# Alerts
# ═══════════════════════════════════════════════════

@router.get("/alerts")
async def get_alerts(
    limit: int = Query(50, ge=1, le=500),
    _admin=Depends(_require_observability_admin),
):
    """读取降级/告警日志（degradation.jsonl 尾部 N 行）"""
    from backend.observability.alerts import DEGRADATION_LOG_FILE

    alerts = []
    total = 0
    try:
        if os.path.exists(DEGRADATION_LOG_FILE):
            # 该文件只追加无轮转，整读会随时间线性变慢；至少不占事件循环
            def _read_lines():
                with open(DEGRADATION_LOG_FILE, "r", encoding="utf-8") as f:
                    return f.readlines()

            lines = await asyncio.to_thread(_read_lines)
            total = len(lines)
            for line in lines[-limit:]:
                line = line.strip()
                if line:
                    try:
                        alerts.append(json.loads(line))
                    except json.JSONDecodeError:
                        pass
    except Exception:
        logger.warning("读取告警文件失败", exc_info=True)

    return {
        "alerts": list(reversed(alerts)),
        "total": total,
        "file": DEGRADATION_LOG_FILE,
    }


# ═══════════════════════════════════════════════════
# Skill / 节点健康度
# ═══════════════════════════════════════════════════

@router.get("/skill-health")
async def skill_health(
    limit: int = Query(200, ge=1, le=1000),
    _admin=Depends(_require_observability_admin),
):
    """按节点/Skill 聚合最近 trace 的健康度：调用量/成功率/平均耗时/重试次数。

    数据源为最近 N 条 trace 的 span 明细，按 span.name 分组（排除 route/round
    这类流程控制 span）。前端能力健康度卡片的数据入口，也为熔断/错误预算
    策略提供依据。
    """
    rows = trace_collector.list(limit=limit, include_spans=True)

    def _get(obj, key, default=None):
        if isinstance(obj, dict):
            return obj.get(key, default)
        return getattr(obj, key, default)

    stats: dict[str, dict] = {}
    for row in rows:
        spans = _get(row, "spans", []) or []
        ts = _get(row, "timestamp", "")
        for sp in spans:
            sp_type = str(_get(sp, "type", "") or "")
            if sp_type in ("route", "round"):
                continue  # 流程控制 span 不计入能力健康度
            name = str(_get(sp, "name", "?") or "?")
            status = str(_get(sp, "status", "") or "unknown")
            duration = int(_get(sp, "duration_ms", 0) or 0)
            events = _get(sp, "events", []) or []
            retries = sum(
                1 for ev in events
                if str(_get(ev, "name", "")).startswith("retry_")
            )
            s = stats.setdefault(name, {
                "name": name, "type": sp_type,
                "total": 0, "success": 0, "error": 0, "skipped": 0,
                # 展示分级（2026-10-08 #11）：neutral = 未配置/策略拦截——
                # 不是能力故障，前端三色展示里归灰；real_errors 才是红。
                "neutral": 0, "real_errors": 0, "last_error_kind": "",
                "duration_sum_ms": 0, "retries": 0,
                "last_status": "", "last_error": "", "last_ts": "",
                "_last_err_ts": "",
            })
            s["total"] += 1
            if status == "success":
                s["success"] += 1
            elif status in ("error", "failed"):
                s["error"] += 1
                metrics = _get(sp, "metrics", {}) or {}
                # 错误摘要回退链（#11）：span.error 字段多数失败路径不填，
                # 真正的消息在 metrics.error / metrics.error_detail 里——
                # 只有这样「最近失败」才不是恒空。
                err_text = str(
                    _get(sp, "error", None)
                    or metrics.get("error_detail")
                    or metrics.get("error")
                    or "")
                if (metrics.get("decision") == "deny"
                        or str(metrics.get("reason_code") or "").endswith("_DENIED")):
                    kind = "denied"
                elif (metrics.get("not_configured")
                        or is_not_configured_text(err_text)):
                    kind = "not_configured"
                else:
                    kind = "failure"
                if kind == "denied" and not err_text:
                    # sql.guard 拦截 span 只有 decision/reason_code 没有消息键
                    err_text = f"策略拦截：{metrics.get('reason_code') or 'policy_denied'}"
                if kind in ("denied", "not_configured"):
                    s["neutral"] += 1
                if err_text and ts >= s["_last_err_ts"]:
                    s["_last_err_ts"] = ts
                    s["last_error"] = err_text[:200]
                    s["last_error_kind"] = kind
            elif status == "skipped":
                s["skipped"] += 1
            s["duration_sum_ms"] += duration
            s["retries"] += retries
            if ts > s["last_ts"]:
                s["last_ts"] = ts
                s["last_status"] = status

    items = []
    for s in stats.values():
        executed = s["success"] + s["error"]
        s["real_errors"] = s["error"] - s["neutral"]
        s.pop("_last_err_ts", None)
        items.append({
            **s,
            "avg_duration_ms": round(s["duration_sum_ms"] / s["total"]) if s["total"] else 0,
            "success_rate": round(s["success"] / executed, 4) if executed else None,
        })
    # 失败多的排前，其次按调用量
    items.sort(key=lambda x: (-x["error"], -x["total"]))
    return {"skills": items, "trace_window": limit}


# ═══════════════════════════════════════════════════
# Trace 重放
# ═══════════════════════════════════════════════════

@router.post("/traces/{trace_id}/replay")
async def replay_trace(
    trace_id: str,
    request: Request,
    _operator=Depends(_require_observability_admin),
):
    """重放一条历史 trace：用原问题重新走一遍 Agent 链路（异步启动）。

    失败/降级 trace 的"重试"按钮后端。fire-and-forget：立即返回，
    新 trace 稍后出现在链路追踪列表中。
    """
    data = trace_collector.get(trace_id)
    if data is None:
        store = get_trace_store()
        data = store.get(trace_id)
    if data is None:
        raise HTTPException(status_code=404, detail=f"Trace {trace_id} 不存在或已过期")

    def _get(obj, key, default=None):
        if isinstance(obj, dict):
            return obj.get(key, default)
        return getattr(obj, key, default)

    question = str(_get(data, "question", "") or "")
    if not question.strip():
        raise HTTPException(status_code=400, detail="该 trace 无原始问题，无法重放")
    session_id = str(_get(data, "session_id", "") or "default")
    tags = _get(data, "tags", {}) or {}
    kb_id = str(tags.get("kb_id", "default") or "default")

    # 审计 #9：重放不再以 internal 默认主体执行——绑定触发者身份，
    # 产品能力过滤与记忆归属按真实主体裁决（此前 user/tenant 落 default）。
    from backend.app.api.identity import resolve_identity

    _ident = resolve_identity(request)

    def _run():
        try:
            from backend.orchestration.graph.system import MultiAgentSystem
            MultiAgentSystem().ask(
                question, session_id=session_id, kb_id=kb_id,
                user_id=_ident.user_id or "default",
                tenant_id=_ident.tenant_id or "",
                roles=tuple(_ident.roles or ()),
                product_source="observability_replay",
            )
            logger.info(f"[Replay] trace {trace_id[:12]} 重放完成")
        except Exception:
            logger.warning(f"[Replay] trace {trace_id[:12]} 重放失败", exc_info=True)

    # fire-and-forget：重放可能耗时数十秒，绝不能占用 API worker
    threading.Thread(target=_run, name=f"replay-{trace_id[:8]}", daemon=True).start()
    logger.info(f"[Replay] 已启动: 原 trace {trace_id[:12]} question={question[:60]}")
    return {
        "started": True,
        "source_trace_id": trace_id,
        "question": question[:120],
        "session_id": session_id,
        "kb_id": kb_id,
    }


# ═══════════════════════════════════════════════════
# Graph
# ═══════════════════════════════════════════════════

@router.get("/graph")
async def get_graph():
    """返回 LangGraph 静态拓扑 + 节点标签

    topology.nodes / node_labels 均由 builder 真源派生（零手写），
    topology.edges 为人工语义示意（端点受测试守护，防断链）。
    """
    return {
        "topology": graph_topology(),
        "node_labels": dict(NODE_LABELS),
    }


# ═══════════════════════════════════════════════════
# Gateway Auth（2026-09-16：管理端「网关安全」页数据源）
# ═══════════════════════════════════════════════════

_PROMETHEUS_TIMEOUT_S = 3.0


def _prometheus_url() -> str:
    from backend.config.observability import PROMETHEUS_URL
    return PROMETHEUS_URL.rstrip("/")


async def _prom_instant(promql: str) -> list[dict]:
    """即时查询。返回 [{labels, value}]，Prometheus 不可达时抛异常由上层降级。"""
    import httpx
    import time as _time

    async with httpx.AsyncClient(timeout=_PROMETHEUS_TIMEOUT_S) as client:
        resp = await client.get(
            f"{_prometheus_url()}/api/v1/query",
            params={"query": promql, "time": f"{_time.time():.3f}"},
        )
        resp.raise_for_status()
        body = resp.json()
    if body.get("status") != "success":
        raise RuntimeError(f"prometheus query failed: {body.get('errorType')}")
    return [
        {"labels": r.get("metric", {}), "value": float(r["value"][1])}
        for r in body.get("data", {}).get("result", [])
    ]


async def _prom_range(promql: str, hours: float, step_seconds: int) -> list[dict]:
    """区间查询。返回 [{ts, value}]，点数上限约 120（步长按窗口自动放大）。"""
    import httpx
    import time as _time

    end = _time.time()
    start = end - hours * 3600
    async with httpx.AsyncClient(timeout=_PROMETHEUS_TIMEOUT_S) as client:
        resp = await client.get(
            f"{_prometheus_url()}/api/v1/query_range",
            params={
                "query": promql,
                "start": f"{start:.3f}",
                "end": f"{end:.3f}",
                "step": str(step_seconds),
            },
        )
        resp.raise_for_status()
        body = resp.json()
    if body.get("status") != "success":
        raise RuntimeError(f"prometheus query failed: {body.get('errorType')}")
    series = body.get("data", {}).get("result", [])
    if not series:
        return []
    merged: dict[int, float] = {}
    for s in series:  # 多条（按 route 分片）求和为总量
        for ts, val in s.get("values", []):
            merged[int(float(ts))] = merged.get(int(float(ts)), 0.0) + float(val)
    return [{"ts": ts, "value": round(v, 4)} for ts, v in sorted(merged.items())]


@router.get("/gateway-auth")
async def get_gateway_auth(request: Request, hours: float = Query(6, gt=0, le=24 * 30)):
    """网关认证/限流指标（代理 Prometheus，只读）。

    数据源：apisix_gateway_auth_denied_total / _would_deny_total（gateway-auth 插件）
    与 apisix_http_status（prometheus 插件）。Prometheus 未启动（observability
    profile 可选）时返回 available=false，前端显式降级而不是报错。

    权限：仅管理员（A3 收口，见 require_admin_operator）。
    """
    await require_admin_operator(request)
    window = f"{hours:g}h"
    job = '{job="agent-platform-apisix"}'
    # ⚠️ 状态码查询必须与 job 写在**同一个**选择器内，用逗号分隔。
    # 曾写成 `apisix_http_status{job="..."}{code=~"401|429"}`（两段并列花括号），
    # 是非法 PromQL → Prometheus 400 parse error → 整个接口降级为
    # available=false（2026-09-16 实测修复）。
    status_sel = '{job="agent-platform-apisix",code=~"401|429"}'
    step = max(300, int(hours * 3600 / 120))
    import asyncio

    # 单点容错：任一查询失败不应拖垮整个接口。此前四路 gather 中只要一路抛
    # 异常就整体降级，导致明明有数据的 denied_by_reason 也一并拿不到
    # （2026-09-16 实测：status_codes 拼错后全盘 available=false）。
    gathered = await asyncio.gather(
        _prom_instant(f"sum by (reason) (increase(apisix_gateway_auth_denied_total{job}[{window}]))"),
        _prom_instant(f"sum by (reason) (increase(apisix_gateway_auth_would_deny_total{job}[{window}]))"),
        _prom_instant(f"sum by (code) (increase(apisix_http_status{status_sel}[{window}]))"),
        _prom_range(f"sum(increase(apisix_gateway_auth_denied_total{job}[5m]))", hours, step),
        return_exceptions=True,
    )

    errors: list[str] = []

    def _or_default(idx: int, default):
        r = gathered[idx]
        if isinstance(r, BaseException):
            errors.append(f"query#{idx}: {r}")
            logger.warning(f"[GatewayAuth] Prometheus 查询 {idx} 失败（该分项置空）: {r}")
            return default
        return r

    denied_by_reason = _or_default(0, [])
    would_deny = _or_default(1, [])
    codes = _or_default(2, [])
    series = _or_default(3, [])

    # 全部失败 = Prometheus 不可达/未启动 → 整体降级（前端显示启动指引）
    if len(errors) == len(gathered):
        logger.warning(f"[GatewayAuth] Prometheus 不可达: {errors[0]}")
        return {"available": False, "window_hours": hours, "error": errors[0]}

    def _top(items: list[dict], label: str) -> list[dict]:
        rows = [
            # 计数取整：increase() 补偿 counter 重置时会产生浮点（如 21.03 次），
            # 次数语义必须是整数，否则前端出现「认证拒绝 21.03」这种显示
            {label: (i["labels"].get(label) or "unknown"), "count": int(round(i["value"]))}
            for i in items if i["value"] > 0
        ]
        return sorted(rows, key=lambda r: -r["count"])

    return {
        "available": True,
        "window_hours": hours,
        # 分项查询失败时非空：此时数据是**部分可用**的（前端未消费该字段，
        # 仅用于排障——避免"整体 available=false"掩盖"其实有数据"）
        "partial_errors": errors,
        "total_denied": int(round(sum(r["count"] for r in _top(denied_by_reason, "reason")))),
        "denied_by_reason": _top(denied_by_reason, "reason"),
        "would_deny_by_reason": _top(would_deny, "reason"),
        "status_codes": _top(codes, "code"),
        "denied_series": series,
    }


# ═══════════════════════════════════════════════════
# System Health（2026-09-16：管理端「系统健康」数据源）
# ═══════════════════════════════════════════════════
#
# 设计约束：celery inspect 是阻塞广播（秒级），绝不能随页面请求实时打。
# 采集函数整体在 threadpool 执行 + 进程内 15s 缓存——多标签页/轮询共享一份
# 快照（与 gateway-access-logs 微缓存同模式，但 TTL 更长：广播成本更高）。

_SYSTEM_HEALTH_CACHE_TTL = 15.0
_system_health_cache: dict[str, tuple[float, dict]] = {}
_system_health_lock = threading.Lock()


def _redis_health_block() -> dict:
    """业务 Redis(db0) + Celery broker(db1) + result(db2) 三段健康。"""
    import redis as redis_lib

    from backend.config.tasks import CELERY_BROKER_URL, CELERY_RESULT_BACKEND

    def _probe(url: str) -> dict:
        t0 = time.monotonic()
        client = redis_lib.Redis.from_url(
            url, socket_connect_timeout=2, socket_timeout=2, decode_responses=True)
        try:
            client.ping()
            latency_ms = round((time.monotonic() - t0) * 1000, 1)
            info = client.info("server")
            mem = client.info("memory")
            return {
                "available": True,
                "latency_ms": latency_ms,
                "version": info.get("redis_version", ""),
                "used_memory_human": mem.get("used_memory_human", ""),
                "connected_clients": client.info("clients").get("connected_clients"),
                "keys": int(client.dbsize()),
            }
        except Exception as e:  # noqa: BLE001 — 单段失败不拖垮整体
            return {"available": False, "error": str(e)[:200]}
        finally:
            try:
                client.close()
            except Exception:
                pass

    from backend.config.redis import REDIS_URL
    block = {"db0": _probe(REDIS_URL),
             "broker": _probe(CELERY_BROKER_URL),
             "result": _probe(CELERY_RESULT_BACKEND)}

    # 队列长度（broker db1；默认队列名取 celery 配置）
    if block["broker"]["available"]:
        try:
            from backend.tasks.celery_app import celery_app

            qname = celery_app.conf.task_default_queue or "agent"
            client = redis_lib.Redis.from_url(
                CELERY_BROKER_URL, socket_connect_timeout=2, socket_timeout=2,
                decode_responses=True)
            try:
                block["queues"] = {qname: int(client.llen(qname))}
            finally:
                client.close()
        except Exception as e:  # noqa: BLE001
            block["queues"] = {}
            block["queues_error"] = str(e)[:200]
    return block


def _db_health_block() -> dict:
    """PG 健康健查：PING 延迟 / 版本 / 活跃连接 / tasks 表可用性。"""
    t0 = time.monotonic()
    try:
        from backend.config.database import MEMORY_DB_CONFIG
        import psycopg

        c = MEMORY_DB_CONFIG
        with psycopg.connect(
            f"postgresql://{c['user']}:{c['password']}@{c['host']}:{c['port']}/{c['dbname']}",
            connect_timeout=3, autocommit=True,
        ) as conn, conn.cursor() as cur:
            cur.execute("SELECT 1")
            latency_ms = round((time.monotonic() - t0) * 1000, 1)
            cur.execute("SHOW server_version")
            version = str(cur.fetchone()[0]).split()[0]  # type: ignore[index]
            cur.execute("SELECT count(*) FROM pg_stat_activity WHERE state = 'active'")
            active = int(cur.fetchone()[0])  # type: ignore[index]
            cur.execute("SELECT count(*) FROM tasks WHERE status IN "
                        "('PENDING','RUNNING','WAITING_USER','PAUSED')")
            open_tasks = int(cur.fetchone()[0])  # type: ignore[index]
        return {"available": True, "latency_ms": latency_ms, "version": version,
                "active_connections": active, "open_tasks": open_tasks}
    except Exception as e:  # noqa: BLE001
        return {"available": False, "error": str(e)[:200]}


def _worker_health_block() -> dict:
    """Celery Worker 广播采集（阻塞调用，仅在缓存 miss 的 threadpool 里执行）。"""
    try:
        from backend.tasks.celery_app import celery_app

        insp = celery_app.control.inspect(timeout=2.0)
        ping = insp.ping() or {}
        stats = insp.stats() or {}
        active = insp.active() or {}
        workers = [
            {
                "name": name,
                "concurrency": (stats.get(name, {}) or {}).get("pool", {}).get("max-concurrency"),
                "version": (stats.get(name, {}) or {}).get("version", ""),
                "active_tasks": len(active.get(name, []) or []),
            }
            for name in ping
        ]
        return {"available": True, "online_count": len(workers), "workers": workers,
                "collected_at": time.time()}
    except Exception as e:  # noqa: BLE001
        return {"available": False, "error": str(e)[:200], "workers": []}


def _tasks_health_block() -> dict:
    """任务面统计（24h）+ 最近失败 TOP5。"""
    try:
        from backend.services import task_service

        stats = task_service.stats_tasks(hours=24)
        fails, _total = task_service.list_tasks_admin(status="FAILED", hours=24, limit=5)
        stats["recent_failures"] = [
            {"task_id": r.id, "error_type": r.error_type,
             "error_message": r.error_message[:200],
             "worker": r.worker, "retry_count": r.retry_count,
             "finished_at": r.finished_at.isoformat() if r.finished_at else None}
            for r in fails
        ]
        return {"available": True, **stats}
    except Exception as e:  # noqa: BLE001
        return {"available": False, "error": str(e)[:200]}


def _collect_system_health() -> dict:
    return {
        "collected_at": time.time(),
        "redis": _redis_health_block(),
        "db": _db_health_block(),
        "worker": _worker_health_block(),
        "tasks": _tasks_health_block(),
    }


@router.get("/system-health")
async def get_system_health(request: Request):
    """系统健康快照（Redis/DB/Worker/任务面，只读）。

    权限：仅管理员（require_admin_operator）。15s 进程内缓存——celery inspect
    广播是秒级阻塞操作，页面轮询共享同一份快照，不随请求实时广播。
    单段不可用以 available=false 降级，不影响其余段。
    """
    await require_admin_operator(request)
    now = time.monotonic()
    with _system_health_lock:
        cached = _system_health_cache.get("v")
        if cached and cached[0] > now:
            return JSONResponse(cached[1], headers={"Cache-Control": "no-cache"})
    from starlette.concurrency import run_in_threadpool

    payload = await run_in_threadpool(_collect_system_health)
    with _system_health_lock:
        _system_health_cache["v"] = (now + _SYSTEM_HEALTH_CACHE_TTL, payload)
    return JSONResponse(payload, headers={"Cache-Control": "no-cache"})


# ═══════════════════════════════════════════════════
# Gateway Access Logs（2026-09-16：访问审计明细，管理端「网关安全」页）
# ═══════════════════════════════════════════════════

# 微缓存（2026-09-16）：管理端 30s 轮询 × 多标签会把同一查询参数打到 PG；
# 进程内 5s 缓存把重叠轮询合并为 1 次 DB 查询。数据为管理员全局审计视图
# （require_admin_operator 后），同参数同结果，无按用户越权风险。
_ACCESS_LOGS_CACHE_TTL = 5.0
_access_logs_cache: dict[str, tuple[float, str, dict]] = {}  # key -> (expires_at, etag, payload)
_access_logs_cache_lock = threading.Lock()


def _etag_of(payload: dict) -> str:
    body = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return f'"{hashlib.sha256(body.encode()).hexdigest()[:32]}"'


@router.get("/gateway-access-logs")
async def get_gateway_access_logs(
    request: Request,
    hours: float = Query(6, gt=0, le=24 * 30),
    user_id: str | None = Query(None, max_length=128),
    ip: str | None = Query(None, max_length=64),
    path: str | None = Query(None, max_length=200),
    abnormal_only: bool = Query(False, description="仅看 4xx/5xx（安全审计默认视角）"),
    include_noise: bool = Query(False, description="包含 /health 心跳与 /observability 自引用（默认排除）"),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    """网关访问审计明细（APISIX → Redis Streams → ai.gateway_access_logs）。

    user_id 可信性说明（前端需展示提示）：经 gateway-auth 验签注入的头可信；
    /api/auth/*、/api/sys/* 白名单路由不挂插件，客户端自带头原样透传，
    对应行的 auth_type 为空。username 由 auth.users LEFT JOIN 回显
    （user_id 为纯数字才尝试关联，u-* / user:* 等格式安全跳过）。

    默认排除两类噪音（include_noise=true 可看回）：
    - /health 心跳；- /observability/* 自引用——审计查询本身也会被记录，
      30s 轮询下列表会持续自我膨胀。

    排序恒为异常优先：status>=400 在前，其余按时间倒序。

    表未建（迁移未跑）或 PG 不可达时 available=false，前端显式降级。

    权限：仅管理员（A3 收口，见 require_admin_operator）。
    """
    await require_admin_operator(request)

    # 微缓存命中：同参数 5s 内复用上次结果（多标签轮询合并为一次 DB 查询）
    cache_key = "&".join(f"{k}={v}" for k, v in sorted(request.query_params.items()))
    now = time.monotonic()
    with _access_logs_cache_lock:
        cached = _access_logs_cache.get(cache_key)
        cache_hit = bool(cached and cached[0] > now)
        if cache_hit:
            etag, payload = cached[1], cached[2]
    if cache_hit:
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers={"ETag": etag, "Cache-Control": "no-cache"})
        return JSONResponse(payload, headers={"ETag": etag, "Cache-Control": "no-cache"})

    from datetime import datetime, timedelta, timezone

    from sqlalchemy import text
    from sqlalchemy.exc import NoSuchTableError, ProgrammingError

    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    where = ["l.ts >= :cutoff"]
    params: dict = {"cutoff": cutoff, "limit": limit, "offset": offset}
    if user_id:
        where.append("l.user_id = :user_id")
        params["user_id"] = user_id
    if ip:
        where.append("l.client_ip = :ip")
        params["ip"] = ip
    if path:
        where.append("(l.uri ILIKE :path OR l.query ILIKE :path)")
        params["path"] = f"%{path}%"
    if abnormal_only:
        where.append("l.status >= 400")
    if not include_noise:
        where.append("l.uri NOT LIKE '/observability/%'")
        where.append("l.uri NOT LIKE '/api/observability/%'")
        where.append("l.uri NOT IN ('/health', '/api/health')")
    where_sql = " AND ".join(where)

    try:
        async with AsyncSessionLocal() as db:
            total = (await db.execute(
                text(f"SELECT count(*) FROM ai.gateway_access_logs l WHERE {where_sql}"),
                params,
            )).scalar_one()
            rows = (await db.execute(
                text(f"""
                    SELECT l.ts, l.client_ip, l.user_id, u.username, l.auth_type,
                           l.trace_id, l.method, l.uri, l.query, l.status, l.bytes,
                           l.duration_ms, l.ua
                    FROM ai.gateway_access_logs l
                    LEFT JOIN auth.users u
                      ON u.id = CASE WHEN l.user_id ~ '^[0-9]+$' THEN l.user_id::bigint END
                    WHERE {where_sql}
                    ORDER BY (l.status >= 400) DESC, l.ts DESC
                    LIMIT :limit OFFSET :offset
                """),
                params,
            )).mappings().all()
    except (ProgrammingError, NoSuchTableError, OSError) as e:
        # 42P01 undefined_table 等归为数据源不可用；OSError=PG 连不上
        logger.warning(f"[GatewayAccessLogs] 数据源不可用: {e}")
        return {"available": False, "window_hours": hours, "error": str(e)}

    payload = {
        "available": True,
        "window_hours": hours,
        "total": total,
        "logs": [
            {
                "ts": r["ts"].isoformat(),
                "client_ip": r["client_ip"],
                "user_id": r["user_id"],
                "username": r["username"],
                "trace_id": r["trace_id"],
                "method": r["method"],
                "uri": r["uri"],
                "query": r["query"],
                "status": r["status"],
                "bytes": r["bytes"],
                "duration_ms": r["duration_ms"],
                "ua": r["ua"],
            }
            for r in rows
        ],
    }

    # 写缓存 + ETag 协商：浏览器持有旧 ETag 时回 304，省响应体传输
    etag = _etag_of(payload)
    now = time.monotonic()
    with _access_logs_cache_lock:
        if len(_access_logs_cache) > 256:  # 机会式清理，防参数组合爆炸
            expired = [k for k, v in _access_logs_cache.items() if v[0] <= now]
            for k in expired:
                _access_logs_cache.pop(k, None)
        _access_logs_cache[cache_key] = (now + _ACCESS_LOGS_CACHE_TTL, etag, payload)
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers={"ETag": etag, "Cache-Control": "no-cache"})
    return JSONResponse(payload, headers={"ETag": etag, "Cache-Control": "no-cache"})


# ═══════════════════════════════════════════════════
# 域引导（handoff）点击埋点（多域隔离收官 M3，2026-10-06）
# ═══════════════════════════════════════════════════
# §七退役指标的数据源：引导卡 曝光（handoff 帧下发时后端自计）→ 点击
# （前端跳转前 fire-and-forget 上报）。只递增 Prometheus 计数器，不落
# 明细、不收问题原文——target_domain 只认契约枚举，其余值 422。


class HandoffClickRequest(BaseModel):
    target_domain: str


@router.post("/handoff/click", summary="域引导卡点击埋点（只计数，不落明细）")
async def report_handoff_click(req: HandoffClickRequest) -> dict:
    from backend.observability.metrics import agent_handoff_total

    domain = (req.target_domain or "").strip()
    if domain not in ("travel", "customer_service"):
        raise HTTPException(status_code=422, detail=f"未知 target_domain: {domain!r}")
    agent_handoff_total.labels(target_domain=domain, phase="clicked").inc()
    return {"ok": True}
