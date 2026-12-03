"""approvals.py — 写操作工具审批管理 API

供管理员（或运维后台）查看/批准/驳回审批单。
鉴权: 走全局 api_key_middleware（X-API-Key），与其他管理路由一致。

P3（docs/auth 03 修复清单②）：reviewer 不再默认 "admin"——
请求体可传 reviewer 覆盖，但缺省时取网关注入的 X-User-Name；
都拿不到记 "unknown" 而不是冒充 admin（审计字段不许有默认身份）。
"""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from backend.app.api.deps import (
    OperatorIdentity,
    is_platform_admin,
    require_admin_user,
    resolve_operator_role,
)
from backend.app.api.identity import require_product_identity, resolve_identity
from backend.security.tool_approval import (
    ApprovalStorageUnavailableError,
    decide_request,
    is_degraded,
    list_requests,
)

router = APIRouter(prefix="/approvals", tags=["工具审批"])


class ApprovalDecision(BaseModel):
    reviewer: str = Field("", description="审批人标识；缺省取网关身份头（X-User-Name/X-User-Id）")
    reason: str = Field("", description="批准/驳回理由")


def _resolve_reviewer(request: Request, body: ApprovalDecision,
                      operator: OperatorIdentity | None = None) -> str:
    if body.reviewer.strip():
        return body.reviewer.strip()
    # JWT 通道优先用 operator 审计标识（user:<id>）；服务凭据通道回退身份头
    if operator is not None and operator.actor.startswith("user:"):
        return operator.actor
    ident = resolve_identity(request)
    return ident.user_name or ident.user_id or "unknown"


def _require_admin(operator: OperatorIdentity) -> None:
    """批准/驳回是写操作处置权，映射到 prompts RBAC 的最高档：仅 admin。

    viewer/editor 在管理端审批页能看到队列（read 不限），但处置按钮会收到 403。
    服务凭据（internal-token）映射 admin，内部闭环不受影响。
    """
    if not is_platform_admin(operator.role):
        raise HTTPException(403, f"仅 admin 可处置审批单（当前角色 {operator.role}）")


def _decide_request(request_id: str, *, approve: bool, reviewer: str,
                    reason: str, tenant_id: str):
    try:
        return decide_request(
            request_id,
            approve=approve,
            reviewer=reviewer,
            reason=reason,
            tenant_id=tenant_id,
        )
    except ApprovalStorageUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None


@router.get("")
async def list_approvals(
    request: Request, status: str = "", limit: int = 50, tool: str = "",
    _admin=Depends(require_admin_user),
):
    """审批单列表。status=pending/approved/rejected/executed，空=全部；
    tool=按工具名筛选（如 tool=email.send 只看邮件发送审批，空=全部）。"""
    limit = max(1, min(limit, 200))
    principal = require_product_identity(request)
    return {
        "degraded": is_degraded(),
        "items": list_requests(
            status=status or None, limit=limit, tool=tool or None,
            tenant_id=principal.tenant_id,
        ),
    }


@router.post("/{request_id}/approve")
async def approve(request_id: str, body: ApprovalDecision, request: Request,
                  operator: OperatorIdentity = Depends(resolve_operator_role),
                  principal=Depends(require_product_identity)):
    """批准审批单。批准后 TTL 内重试相同操作即可执行（仅 admin）。"""
    _require_admin(operator)
    rec = _decide_request(
        request_id,
        approve=True,
        reviewer=_resolve_reviewer(request, body, operator),
        reason=body.reason,
        tenant_id=principal.tenant_id,
    )
    if rec is None:
        raise HTTPException(404, "审批单不存在或已处理")
    return {"ok": True, "request": rec}


@router.post("/{request_id}/reject")
async def reject(request_id: str, body: ApprovalDecision, request: Request,
                 operator: OperatorIdentity = Depends(resolve_operator_role),
                 principal=Depends(require_product_identity)):
    """驳回审批单。被驳回的指纹再次触发不会重复建单前需先处理 pending（仅 admin）。"""
    _require_admin(operator)
    rec = _decide_request(
        request_id,
        approve=False,
        reviewer=_resolve_reviewer(request, body, operator),
        reason=body.reason,
        tenant_id=principal.tenant_id,
    )
    if rec is None:
        raise HTTPException(404, "审批单不存在或已处理")
    return {"ok": True, "request": rec}
