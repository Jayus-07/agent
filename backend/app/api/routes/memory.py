"""
api/routes/memory.py — 会话记忆 API

端点:
  /memory/agent/* 与 /memory/customer-service/* — 产品专属会话与画像入口
  /memory/* 旧共享路径保留兼容路由，但拒绝持久记忆访问

Agent Memory 保留历史 raw user/session key，存量会话和画像继续归 Agent；
客服会话与消息读取 customer_service.conversations/messages，避免双写或空历史。

PR-2.x: 业务逻辑已迁移至 MemoryService，路由仅做参数提取和委托。

2026-09-16 按登录用户隔离：user_id 一律取网关验签后注入的身份头
（resolve_identity，IDENTITY_SOURCE=header），不再接受查询参数自报——
此前 ?user_id=xxx 谁都能传，所有用户实际共享 "default" 桶。
单会话读/删/改名额外校验可信 tenant/user 双重归属，跨域访问按 404 处理。
未认证（guest，即未经网关 JWT 的直连流量）一律 401。
"""
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from backend.app.api.identity import require_product_identity, resolve_identity
from backend.core.product_context import (
    memory_user_id, namespace_session_id, product_for_memory_path,
    unnamespace_session_id,
)

from backend.memory.manager import memory_manager

router = APIRouter(prefix="/memory", tags=["记忆"])

# 惰性初始化 MemoryService 单例（避免启动时加载 DB 连接池）
_memory_service = None

# MemoryService 用 {"error": "会话不存在"} 表达业务性缺失，其余 error 都来自
# except 分支（DB 连不上、SQL 失败等基础设施故障），两者 HTTP 语义不同
_NOT_FOUND_MESSAGES = {"会话不存在", "记忆不存在"}


def _get_service():
    global _memory_service
    if _memory_service is None:
        from backend.memory.service import MemoryService
        _memory_service = MemoryService()
    return _memory_service


def _raise_for_error(result: dict) -> dict:
    """把 service 层的 error 字段映射为对应 HTTP 状态码。

    service 保持「返回 error 字段」的契约（Agent 侧依赖它，不能改成抛异常），
    但 HTTP 边界必须区分「会话不存在」(404) 和「记忆库故障」(503)：
    否则 DB 挂掉会以 200 + 空列表返回，前端只能显示成"没有会话"，
    真因得去翻 PostgreSQL 日志才找得到。
    """
    error = result.get("error")
    if not error:
        return result
    if error in _NOT_FOUND_MESSAGES:
        raise HTTPException(status_code=404, detail=error)
    raise HTTPException(status_code=503, detail=f"记忆库不可用: {error}")


class RenameRequest(BaseModel):
    title: str


def _product_for_request(request: Request):
    """产品身份由已注册的 Memory API 路径决定。"""
    route = request.scope.get("route")
    return product_for_memory_path(str(getattr(route, "path", "") or ""))


def _require_identity(request: Request):
    """记忆只接受可信用户；专属产品还要求可信租户。"""
    product = _product_for_request(request)
    ident = (
        require_product_identity(request)
        if product.requires_identity else resolve_identity(request)
    )
    if not ident.authenticated:
        raise HTTPException(status_code=401, detail="未认证：记忆库按登录用户隔离")
    if not product.persist_memory:
        raise HTTPException(
            status_code=403,
            detail="共享对话入口不开放持久记忆，请使用产品专属入口",
        )
    return ident


def _session_id(request: Request, session_id: str) -> str:
    try:
        return namespace_session_id(_product_for_request(request), session_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="会话标识过长") from exc


@router.get("/sessions")
@router.get("/agent/sessions")
@router.get("/customer-service/sessions")
def list_sessions(request: Request,
                  limit: int = 50, before: str | None = None,
                  before_session_id: str | None = None):
    """列出当前登录用户的所有持久化会话（支持游标分页）。

    Query:
      limit: 单次返回上限（默认 50，最大 200）
      before: ISO timestamp 游标；与 before_session_id 一起定位下一页起点
      before_session_id: 时间相同时用于稳定排序的会话 ID

    注意必须经 memory_manager 后台 loop 桥接执行：DB engine 在该 loop
    上初始化后即绑死（asyncpg 连接不可跨 loop），路由若在主 loop 直接
    await 会抛 "attached to a different loop"（前端侧栏红色报错的根因）。
    同步 def 由 FastAPI 放线程池执行，阻塞等待桥接结果不占主 loop。
    """
    ident = _require_identity(request)
    product = _product_for_request(request)
    if product.product_id == "customer_service":
        from backend.customer_service import memory_history

        result = _raise_for_error(memory_history.list_sessions(
            user_id=ident.user_id,
            tenant_id=ident.tenant_id,
            limit=limit,
            before=before,
            before_session_id=(
                _session_id(request, before_session_id)
                if before_session_id else None
            ),
        ))
    else:
        result = _raise_for_error(
            memory_manager.run_tool(
                lambda: _get_service().list_sessions(
                    user_id=memory_user_id(product, ident.user_id),
                    tenant_id=ident.tenant_id,
                    limit=limit, before=before,
                    before_session_id=(
                        _session_id(request, before_session_id)
                        if before_session_id else None
                    ),
                )
            )
        )
    for session in result.get("sessions", []):
        session["session_id"] = unnamespace_session_id(
            product, session.get("session_id", ""),
        )
    return result


@router.get("/profile")
@router.get("/agent/profile")
@router.get("/customer-service/profile")
def get_profile(request: Request, limit: int = 50):
    """当前用户的长期画像记忆（设置页只读展示，仅本人）。

    返回 memory_records 全部 eligible active 行（preference/user_fact/
    decision/knowledge），不做语义召回、不更新 access_count。前端分组
    按 memory_type 自行渲染。
    """
    ident = _require_identity(request)
    product = _product_for_request(request)
    return _raise_for_error(
        memory_manager.run_tool(
            lambda: _get_service().get_profile(
                user_id=memory_user_id(product, ident.user_id),
                tenant_id=ident.tenant_id, limit=limit,
            )
        )
    )


@router.get("/profile/pending")
@router.get("/agent/profile/pending")
@router.get("/customer-service/profile/pending")
def get_pending_profile(request: Request, limit: int = 100):
    """列出当前用户需确认的自动推断候选；候选不会进入有效画像。"""
    ident = _require_identity(request)
    product = _product_for_request(request)
    return _raise_for_error(
        memory_manager.run_tool(
            lambda: _get_service().get_pending_profile(
                user_id=memory_user_id(product, ident.user_id),
                tenant_id=ident.tenant_id, limit=limit,
            )
        )
    )


@router.post("/profile/{memory_id}/verify")
@router.post("/agent/profile/{memory_id}/verify")
@router.post("/customer-service/profile/{memory_id}/verify")
def verify_profile_memory(memory_id: str, request: Request):
    """用户明确确认本人候选记忆；仅服务端身份可以提升 verification 状态。"""
    ident = _require_identity(request)
    product = _product_for_request(request)
    result = _raise_for_error(
        memory_manager.run_tool(
            lambda: _get_service().verify_profile_memory(
                user_id=memory_user_id(product, ident.user_id),
                tenant_id=ident.tenant_id,
                memory_id=memory_id,
            )
        )
    )
    if not result.get("ok"):
        if result.get("error") == "记忆不存在":
            raise HTTPException(status_code=404, detail="记忆不存在")
        raise HTTPException(status_code=503, detail="记忆库不可用")
    return result


@router.delete("/profile/{memory_id}")
@router.delete("/agent/profile/{memory_id}")
@router.delete("/customer-service/profile/{memory_id}")
def delete_profile_memory(memory_id: str, request: Request):
    """删除本人画像记忆；身份和租户来自验签上下文，不能由请求参数自报。"""
    ident = _require_identity(request)
    product = _product_for_request(request)
    result = _raise_for_error(
        memory_manager.run_tool(
            lambda: _get_service().delete_profile_memory(
                user_id=memory_user_id(product, ident.user_id),
                tenant_id=ident.tenant_id,
                memory_id=memory_id,
            )
        )
    )
    if not result.get("ok"):
        if result.get("error") == "记忆不存在":
            raise HTTPException(status_code=404, detail="记忆不存在")
        raise HTTPException(status_code=503, detail="记忆库不可用")
    return result


@router.get("/sessions/{session_id}")
@router.get("/agent/sessions/{session_id}")
@router.get("/customer-service/sessions/{session_id}")
def get_session(session_id: str, request: Request):
    """获取指定会话的消息列表（仅属主）"""
    ident = _require_identity(request)
    product = _product_for_request(request)
    namespaced_session_id = _session_id(request, session_id)
    if product.product_id == "customer_service":
        from backend.customer_service import memory_history

        return _raise_for_error(memory_history.get_session_messages(
            session_id=namespaced_session_id,
            user_id=ident.user_id,
            tenant_id=ident.tenant_id,
        ))
    return _raise_for_error(
        memory_manager.run_tool(
            lambda: _get_service().get_session_messages(
                namespaced_session_id,
                user_id=memory_user_id(product, ident.user_id),
                tenant_id=ident.tenant_id,
                include_failed_attempts=product.product_id == "agent",
            )
        )
    )


@router.get("/sessions/{session_id}/context")
@router.get("/agent/sessions/{session_id}/context")
@router.get("/customer-service/sessions/{session_id}/context")
def get_session_context(session_id: str, request: Request):
    """获取会话的 Agent 工作上下文（SQL结果/RAG文档/报告摘要，仅属主）"""
    ident = _require_identity(request)
    return _raise_for_error(
        memory_manager.run_tool(
            lambda: _get_service().get_session_context(
                _session_id(request, session_id),
                user_id=memory_user_id(_product_for_request(request), ident.user_id),
                tenant_id=ident.tenant_id,
            )
        )
    )


@router.get("/sessions/{session_id}/extractions")
@router.get("/agent/sessions/{session_id}/extractions")
@router.get("/customer-service/sessions/{session_id}/extractions")
def list_extraction_jobs(
    session_id: str,
    request: Request,
    # 分页收口（audit P3/B2）：路由层限幅，与 service 层 safe_limit≤200 同口径
    limit: int = Query(100, ge=1, le=200),
):
    """查询本人会话的长期记忆抽取状态；身份域来自网关验签上下文。"""
    ident = _require_identity(request)
    return _raise_for_error(
        memory_manager.run_tool(
            lambda: _get_service().list_extraction_jobs(
                session_id=_session_id(request, session_id),
                user_id=memory_user_id(_product_for_request(request), ident.user_id),
                tenant_id=ident.tenant_id,
                limit=limit,
            )
        )
    )


@router.delete("/sessions/{session_id}")
@router.delete("/agent/sessions/{session_id}")
@router.delete("/customer-service/sessions/{session_id}")
def delete_session(session_id: str, request: Request):
    """删除会话及其所有消息（仅属主）"""
    ident = _require_identity(request)
    product = _product_for_request(request)
    namespaced_session_id = _session_id(request, session_id)
    if product.product_id == "customer_service":
        from backend.customer_service import memory_history

        return _raise_for_error(memory_history.delete_session(
            session_id=namespaced_session_id,
            user_id=ident.user_id,
            tenant_id=ident.tenant_id,
        ))
    return _raise_for_error(
        memory_manager.run_tool(
            lambda: _get_service().delete_session(
                namespaced_session_id,
                user_id=memory_user_id(product, ident.user_id),
                tenant_id=ident.tenant_id,
            )
        )
    )


@router.patch("/sessions/{session_id}")
@router.patch("/agent/sessions/{session_id}")
@router.patch("/customer-service/sessions/{session_id}")
def rename_session(session_id: str, req: RenameRequest, request: Request):
    """重命名会话标题（仅属主）"""
    ident = _require_identity(request)
    product = _product_for_request(request)
    namespaced_session_id = _session_id(request, session_id)
    if product.product_id == "customer_service":
        from backend.customer_service import memory_history

        return _raise_for_error(memory_history.rename_session(
            session_id=namespaced_session_id,
            title=req.title,
            user_id=ident.user_id,
            tenant_id=ident.tenant_id,
        ))
    return _raise_for_error(
        memory_manager.run_tool(
            lambda: _get_service().rename_session(
                namespaced_session_id, req.title,
                user_id=memory_user_id(product, ident.user_id),
                tenant_id=ident.tenant_id,
            )
        )
    )
