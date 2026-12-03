"""MCP 通用结果分页工具：仅结果所属用户和租户可以继续读取。"""
from __future__ import annotations

from typing import Any

from mcp_servers.manager import MCPServer, MCPToolError
from mcp_servers.output import MAX_PAGE_SIZE, page_result


class MCPResultServer(MCPServer):
    name = "results"
    description = "按用户与租户隔离的大结果分页读取"

    def list_tools(self) -> list[dict[str, Any]]:
        return [{
            "name": "get_result_page",
            "audit": {
                "operation": "read",
                "risk": "R1",
                "approval": "none",
            },
            "description": (
                "读取本用户先前 MCP 大结果的指定页。适用于结果包含 result_ref 时；"
                "每页最多 20 条，返回首屏确定的固定页大小并完整保留字段；"
                "引用在 24 小时后失效，并绑定原用户与租户。"
            ),
            "parameters": {
                "result_ref": {
                    "type": "string",
                    "required": True,
                    "minLength": 1,
                    "maxLength": 80,
                    "description": "首屏结果返回的 result_ref。",
                },
                "page": {
                    "type": "integer",
                    "required": True,
                    "minimum": 1,
                    "maximum": 10000,
                    "description": "从 1 开始的页码。",
                },
                "page_size": {
                    "type": "integer",
                    "required": False,
                    "default": 20,
                    "minimum": 1,
                    "maximum": MAX_PAGE_SIZE,
                    "description": (
                        "可省略并沿用首屏默认页宽；显式指定时必须传首屏实际"
                        " page_size，避免页码偏移变化。最多 20。"
                    ),
                },
            },
        }]

    def call_tool(self, tool_name: str, params: dict) -> Any:
        if tool_name != "get_result_page":
            raise MCPToolError(
                "未知结果读取工具，请使用 get_result_page",
                "tool_not_found",
                next_step="检查 tools/list 返回的工具名",
            )
        from backend.core.request_context import (
            get_tool_tenant_id,
            get_tool_user_id,
        )

        user_id = get_tool_user_id()
        tenant_id = get_tool_tenant_id()
        if not user_id or not tenant_id:
            raise MCPToolError(
                "读取结果页需要可信用户和租户身份",
                "unauthenticated",
                next_step="使用已认证的 MCP 用户身份重新连接",
            )
        reference = str(params.get("result_ref") or "").strip()
        try:
            page = int(params.get("page", 0))
            page_size = int(params.get("page_size", 20))
        except (TypeError, ValueError):
            raise MCPToolError(
                "页码和每页条数必须是整数",
                "invalid_arguments",
                next_step="page 设为正整数，page_size 设为 1 到 20",
            ) from None
        if not reference or len(reference) > 80 or page < 1 or not 1 <= page_size <= 20:
            raise MCPToolError(
                "结果引用或分页参数不符合范围",
                "invalid_arguments",
                next_step="检查 result_ref；page 从 1 开始，page_size 为 1 到 20",
            )
        try:
            from backend.orchestration.result_refs import resolve_ref

            payload = resolve_ref(
                reference,
                tenant_id,
                user_id,
                require_user_match=True,
            )
        except PermissionError:
            raise MCPToolError(
                "结果引用不属于当前用户或租户，已拒绝访问",
                "permission_denied",
                next_step="仅使用当前账号首屏返回的 result_ref",
            ) from None
        except LookupError:
            raise MCPToolError(
                "结果引用不存在或已过期",
                "result_not_found",
                next_step="重新执行原查询以生成新的结果引用",
            ) from None
        except Exception:
            raise MCPToolError(
                "结果分页服务暂不可用",
                "service_unavailable",
                retryable=True,
                next_step="稍后重试；如果持续失败，请联系平台管理员",
            ) from None
        response = page_result(payload, page=page, page_size=page_size)
        if isinstance(response.get("error"), dict):
            details = response["error"]
            raise MCPToolError(
                str(details.get("reason") or "无法读取结果页"),
                str(details.get("error_code") or "result_page_failed"),
                retryable=bool(details.get("retryable", False)),
                next_step=str(details.get("next_step") or "重新检查页码与结果大小"),
            )
        return response


__all__ = ["MCPResultServer"]
