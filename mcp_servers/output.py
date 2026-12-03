"""MCP 统一结果瘦身与分页。超过 8KB 的结果落入共享引用表，首屏默认 20 项。"""
from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable
from typing import Any

from backend.shared.logger import logger

OUTPUT_THRESHOLD_BYTES = 8 * 1024
DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 20
MAX_PAGE_BYTES = 16 * 1024
# 结果引用摘要最多 500 字符，按 JSON 控制字符最坏 6 字节/字符预留
# 3,000 字节；其余引用字段留有约 1 KiB 余量。每页统一扣除此空间，
# 避免首屏附加引用信息缩小页宽后，后续默认页宽又变大而跳过记录。
RESULT_REFERENCE_OVERHEAD_RESERVE_BYTES = 4 * 1024
# 最坏情况下 JSON 会把每个控制字符编码为 6 个 ASCII 字节；为分页字段、
# 引用摘要和错误说明预留空间，避免最终 MCP 响应突破 16 KiB。
MAX_TEXT_CHARS = 1800


def _output_error_trace_id() -> str:
    """读取活动 Trace；没有安全 Trace 时生成可用于日志检索的关联号。"""
    candidates = []
    try:
        from mcp_servers.trace_context import current_mcp_request_trace_id

        candidates.append(current_mcp_request_trace_id())
    except Exception:  # noqa: BLE001 - Trace 诊断不可用时仍提供安全关联号
        pass
    try:
        from backend.observability.tracer import current_trace_context

        trace_id, _ = current_trace_context()
        candidates.append(trace_id)
    except Exception:  # noqa: BLE001 - Trace 诊断不可用时仍提供安全关联号
        pass
    for trace_id in candidates:
        if isinstance(trace_id, str) and re.fullmatch(
            r"[A-Za-z0-9._:-]{1,128}", trace_id,
        ):
            return trace_id
    return uuid.uuid4().hex


def _json_bytes(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, default=str).encode("utf-8"))


def _rows_page(
    payload: Any,
    page: int,
    page_size: int,
    *,
    include_rows: bool = True,
) -> dict[str, Any] | None:
    if isinstance(payload, dict) and isinstance(payload.get("rows"), list):
        rows = payload["rows"]
        total = len(rows)
        start = (page - 1) * page_size
        row_count = min(page_size, max(0, total - start))
        page_rows = rows[start:start + page_size] if include_rows else []
        return {
            **{key: value for key, value in payload.items() if key != "rows"},
            "mcp_page": True,
            "rows": page_rows,
            "page": page,
            "page_size": page_size,
            "total_rows": total,
            "has_more": start + row_count < total,
            "cells_truncated": False,
        }
    if isinstance(payload, list):
        total = len(payload)
        start = (page - 1) * page_size
        item_count = min(page_size, max(0, total - start))
        items = payload[start:start + page_size] if include_rows else []
        return {
            "mcp_page": True,
            "items": items,
            "page": page,
            "page_size": page_size,
            "total": total,
            "has_more": start + item_count < total,
            "cells_truncated": False,
        }
    return None


def _fit_page(payload: Any, page: int, requested_page_size: int) -> dict[str, Any]:
    """选取整个结果都能使用的固定页大小，完整保留每行字段值。"""
    if isinstance(payload, dict) and isinstance(payload.get("rows"), list):
        total = len(payload["rows"])
    elif isinstance(payload, list):
        total = len(payload)
    else:
        return {"error": {"error_code": "invalid_result_shape"}}

    rows = payload["rows"] if isinstance(payload, dict) else payload
    row_sizes = [_json_bytes(row) for row in rows]
    row_size_prefix = [0]
    for row_size in row_sizes:
        row_size_prefix.append(row_size_prefix[-1] + row_size)

    for page_size in range(requested_page_size, 0, -1):
        total_pages = max(1, (total + page_size - 1) // page_size)
        fits_all_pages = True
        for candidate_page in range(1, total_pages + 1):
            candidate = _rows_page(
                payload, candidate_page, page_size, include_rows=False,
            )
            if candidate is None:
                fits_all_pages = False
                break
            start = (candidate_page - 1) * page_size
            end = min(total, start + page_size)
            rows_bytes = row_size_prefix[end] - row_size_prefix[start]
            separators_bytes = max(0, end - start - 1) * 2
            page_bytes = _json_bytes(candidate) + rows_bytes + separators_bytes
            if page_bytes + RESULT_REFERENCE_OVERHEAD_RESERVE_BYTES > MAX_PAGE_BYTES:
                fits_all_pages = False
                break
        if fits_all_pages:
            if page > total_pages:
                return {
                    "error": {
                        "error_code": "page_out_of_range",
                        "reason": "请求页码超出结果范围",
                        "retryable": False,
                        "next_step": f"页码应在 1 到 {total_pages} 之间",
                    }
                }
            result = _rows_page(payload, page, page_size)
            if result is not None:
                return result
    return {
        "error": {
            "error_code": "result_item_too_large",
            "reason": "至少一页或单条结果超过 MCP 单页大小上限，完整字段没有返回",
            "retryable": False,
            "next_step": "缩小查询字段或拆分超长内容后重新执行查询",
        }
    }


def page_result(payload: Any, *, page: int = 1, page_size: int = DEFAULT_PAGE_SIZE) -> dict[str, Any]:
    """返回有界页；行/列表使用全结果固定页宽，其他大内容按 JSON/文本切片。"""
    safe_page = max(1, int(page))
    safe_page_size = min(MAX_PAGE_SIZE, max(1, int(page_size)))
    if (isinstance(payload, dict) and isinstance(payload.get("rows"), list)) or isinstance(payload, list):
        return _fit_page(payload, safe_page, safe_page_size)

    if isinstance(payload, str):
        content = payload
        content_format = "text"
    else:
        content = json.dumps(payload, ensure_ascii=False, default=str)
        content_format = "json"
    total_pages = max(1, (len(content) + MAX_TEXT_CHARS - 1) // MAX_TEXT_CHARS)
    if safe_page > total_pages:
        return {
            "error": {
                "error_code": "page_out_of_range",
                "reason": "请求页码超出结果范围",
                "retryable": False,
                "next_step": f"页码应在 1 到 {total_pages} 之间",
            }
        }
    start = (safe_page - 1) * MAX_TEXT_CHARS
    return {
        "mcp_page": True,
        "content": content[start:start + MAX_TEXT_CHARS],
        "content_format": content_format,
        "page": safe_page,
        "total_pages": total_pages,
        "has_more": safe_page < total_pages,
        "reassembly_hint": "按页码顺序拼接 content 可还原完整内容",
    }


def _fit_decorated_first_page(
    payload: Any,
    decorate: Callable[[dict[str, Any]], dict[str, Any]],
) -> dict[str, Any] | None:
    """按最终响应对象核算字节；必要时缩小首屏行数。"""
    is_collection = (
        isinstance(payload, list)
        or isinstance(payload, dict) and isinstance(payload.get("rows"), list)
    )
    page_sizes = (
        range(DEFAULT_PAGE_SIZE, 0, -1)
        if is_collection
        else (DEFAULT_PAGE_SIZE,)
    )
    for requested_size in page_sizes:
        page = page_result(payload, page=1, page_size=requested_size)
        if page.get("mcp_page") is not True:
            return None
        response = decorate(page)
        try:
            if _json_bytes(response) <= MAX_PAGE_BYTES:
                return response
        except (TypeError, ValueError):
            return None
    return None


def _bounded_preview_error(
    payload: Any,
    error: dict[str, Any],
    *,
    trace_id: str,
) -> dict[str, Any]:
    """错误响应携带预览时也遵守同一个字节上限。"""
    error_with_trace = {**error, "trace_id": trace_id}
    response = _fit_decorated_first_page(
        payload,
        lambda page: {
            "preview": page,
            "truncated": True,
            "error": error_with_trace,
        },
    )
    if response is not None:
        return response
    return {
        "truncated": True,
        "preview_omitted": True,
        "error": error_with_trace,
    }


def compact_mcp_output(payload: Any) -> Any:
    """大结果持久化并返回首屏；存储失败时返回显式截断标记和修复建议。"""
    row_count = (
        len(payload.get("rows", []))
        if isinstance(payload, dict) and isinstance(payload.get("rows"), list)
        else len(payload) if isinstance(payload, list) else 0
    )
    try:
        over_bytes = _json_bytes(payload) > OUTPUT_THRESHOLD_BYTES
    except (TypeError, ValueError):
        over_bytes = True
    if not over_bytes and row_count <= DEFAULT_PAGE_SIZE:
        return payload

    first_page = page_result(payload)
    page_error = first_page.get("error") if isinstance(first_page, dict) else None
    if not first_page.get("mcp_page") and isinstance(page_error, dict):
        from mcp_servers.manager import MCPToolError

        raise MCPToolError(
            str(page_error.get("reason") or "MCP 结果页无法安全返回"),
            str(page_error.get("error_code") or "result_page_failed"),
            retryable=bool(page_error.get("retryable", False)),
            next_step=str(page_error.get("next_step") or "缩小查询范围后重试"),
        )

    from backend.core.request_context import get_tool_tenant_id, get_tool_user_id
    user_id = get_tool_user_id()
    tenant_id = get_tool_tenant_id()
    if not user_id or not tenant_id:
        trace_id = _output_error_trace_id()
        logger.warning(
            f"[MCP-Output] 大结果未绑定可信用户/租户，拒绝返回完整内容 "
            f"trace={trace_id}"
        )
        return _bounded_preview_error(payload, {
            "error_code": "result_identity_missing",
            "reason": "大结果无法绑定可信用户和租户",
            "retryable": False,
            "next_step": "通过已认证的 MCP 用户身份重新调用，或缩小查询范围",
        }, trace_id=trace_id)

    try:
        from backend.orchestration.result_refs import (
            RESULT_REF_KEY,
            is_result_ref,
            maybe_offload,
        )

        reference = maybe_offload(
            payload,
            capability="mcp.protocol.result",
            tenant_id=tenant_id,
            user_id=user_id,
            threshold_bytes=(1 if row_count > DEFAULT_PAGE_SIZE else OUTPUT_THRESHOLD_BYTES),
        )
        if not is_result_ref(reference):
            # 已判定为超限结果；如果 offload 没有生成引用，不能把整包退回
            # MCP/模型上下文。非 JSON 值和引用存储关闭都必须走有界降级。
            trace_id = _output_error_trace_id()
            logger.warning(
                "[MCP-Output] 大结果未生成受控引用，已拒绝返回完整内容 "
                f"trace={trace_id}"
            )
            return _bounded_preview_error(payload, {
                "error_code": "result_reference_unavailable",
                "reason": "大结果未能保存为受控引用，完整数据没有返回",
                "retryable": False,
                "next_step": "缩小查询范围或减少返回字段后重试",
            }, trace_id=trace_id)
        ref_meta = reference[RESULT_REF_KEY]

        def with_reference(page: dict[str, Any]) -> dict[str, Any]:
            return {
                **page,
                "result_ref": ref_meta["ref_id"],
                "result_summary": ref_meta.get("summary", ""),
                "result_expires_in_hours": 24,
                "next_step": (
                    "需要后续数据时调用 get_result_page(result_ref, page, page_size)；"
                    "后续页保持首屏返回的 page_size，页内完整字段不会静默截断"
                ),
            }

        response = _fit_decorated_first_page(payload, with_reference)
        if response is not None:
            return response
        logger.warning("[MCP-Output] 首屏引用元数据无法与结果页共同装入单页")
        return {
            "result_ref": ref_meta["ref_id"],
            "result_summary": ref_meta.get("summary", ""),
            "result_expires_in_hours": 24,
            "preview_omitted": True,
            "next_step": (
                "首屏附加信息超过单页上限；调用 get_result_page(result_ref, 1, 1) 获取数据"
            ),
        }
    except Exception:
        # 结果存储故障不回退到整包输出；返回可操作的有限预览。
        trace_id = _output_error_trace_id()
        logger.warning(
            f"[MCP-Output] 大结果引用存储失败，已返回有限预览 "
            f"trace={trace_id}"
        )
        return _bounded_preview_error(payload, {
            "error_code": "result_store_unavailable",
            "reason": "结果引用存储暂不可用，完整结果没有进入上下文",
            "retryable": True,
            "next_step": "稍后重试；也可以缩小查询范围或减少返回字段",
        }, trace_id=trace_id)


__all__ = [
    "DEFAULT_PAGE_SIZE",
    "MAX_PAGE_SIZE",
    "OUTPUT_THRESHOLD_BYTES",
    "compact_mcp_output",
    "page_result",
]
