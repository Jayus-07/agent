"""动态 MCP 用户令牌的短期委托上下文。

在线请求令牌只在请求上下文和进程内 Trace 索引中保存。Agent 长任务若需跨
Worker 执行，则由 task_delegation 单独加密保存并受原 JWT 到期限制；两种路径
都不把令牌写入 Prompt、任务输入、LangGraph checkpoint、日志或 Trace。
Trace ID 仅作为进程内索引；执行 scope 结束后立即清理登记。
"""
from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Iterator

_MAX_TOKEN_CHARS = 8192
_MAX_ACTIVE_TRACES = 2048
_TOKEN_TTL_SECONDS = 15 * 60


@dataclass
class _RequestScope:
    token: str
    user_id: str
    tenant_id: str
    expires_at: float
    trace_ids: set[str] = field(default_factory=set)


@dataclass(frozen=True)
class _TraceToken:
    token: str
    user_id: str
    tenant_id: str
    expires_at: float


_active_scope: ContextVar[_RequestScope | None] = ContextVar(
    "mcp_delegated_request_scope", default=None,
)
_lock = threading.Lock()
_trace_tokens: dict[str, _TraceToken] = {}


def verified_local_access_token(
    authorization: str | None,
    *,
    user_id: str,
    tenant_id: str,
) -> str:
    """只接受签名有效且身份、租户与认证依赖完全相同的本平台 access token。"""
    raw = str(authorization or "")
    if raw[:7].lower() != "bearer ":
        return ""
    token = raw[7:].strip()
    if not token or len(token) > _MAX_TOKEN_CHARS:
        return ""
    try:
        from backend.security.local_jwt import verify_access_token

        claims = verify_access_token(token)
    except Exception:
        return ""
    if not isinstance(claims, dict) or claims.get("type") != "access":
        return ""
    claim_user = str(claims.get("userId") or "")
    claim_tenant = str(claims.get("tenant_id") or "default")
    expected_tenant = str(tenant_id or "default")
    if claim_user != str(user_id or "") or claim_tenant != expected_tenant:
        return ""
    return token


def active_local_access_token_claims(
    token: str,
    *,
    user_id: str,
    tenant_id: str,
) -> dict | None:
    """校验委托令牌身份、有效期和 Redis 会话闸；任何不确定状态都拒绝。"""
    clean_token = str(token or "")
    if not clean_token or len(clean_token) > _MAX_TOKEN_CHARS:
        return None
    try:
        from backend.security.local_jwt import session_key, verify_access_token

        claims = verify_access_token(clean_token)
    except Exception:
        return None
    if not isinstance(claims, dict) or claims.get("type") != "access":
        return None
    if str(claims.get("userId") or "") != str(user_id or ""):
        return None
    expected_tenant = str(tenant_id or "default")
    if str(claims.get("tenant_id") or "default") != expected_tenant:
        return None
    try:
        expires_at = int(claims.get("exp") or 0)
    except (TypeError, ValueError):
        return None
    if expires_at <= int(time.time()):
        return None
    key = session_key(claims)
    if not key:
        return None
    try:
        from backend.infra.redis.client import get_auth_redis

        client = get_auth_redis()
        if client is None or client.exists(key) != 1:
            return None
    except Exception:
        return None
    return claims


@contextmanager
def scoped_request_subject_token(
    token: str,
    *,
    user_id: str,
    tenant_id: str,
    ttl_seconds: float | None = None,
) -> Iterator[None]:
    """绑定短期 token；上下文退出时清理其全部 Trace 登记。"""
    clean_token = str(token or "")
    clean_user = str(user_id or "")
    clean_tenant = str(tenant_id or "default")
    ttl = _TOKEN_TTL_SECONDS if ttl_seconds is None else min(
        _TOKEN_TTL_SECONDS, max(0.0, float(ttl_seconds)),
    )
    scope = None
    if (clean_token and clean_user and ttl > 0
            and len(clean_token) <= _MAX_TOKEN_CHARS):
        scope = _RequestScope(
            token=clean_token,
            user_id=clean_user,
            tenant_id=clean_tenant,
            expires_at=time.monotonic() + ttl,
        )
    context_token = _active_scope.set(scope)
    try:
        yield
    finally:
        if scope is not None:
            with _lock:
                for trace_id in scope.trace_ids:
                    current = _trace_tokens.get(trace_id)
                    if current is not None and current.token == scope.token:
                        _trace_tokens.pop(trace_id, None)
        _active_scope.reset(context_token)


def register_subject_token_for_trace(
    trace_id: str,
    *,
    user_id: str,
    tenant_id: str,
) -> bool:
    """把当前请求的 token 暂存到 Trace 索引；身份不匹配或容量满时拒绝。"""
    scope = _active_scope.get()
    trace_key = str(trace_id or "")
    if (
        scope is None
        or not trace_key
        or len(trace_key) > 128
        or scope.expires_at <= time.monotonic()
        or scope.user_id != str(user_id or "")
        or scope.tenant_id != str(tenant_id or "default")
    ):
        return False
    with _lock:
        now = time.monotonic()
        for key, value in tuple(_trace_tokens.items()):
            if value.expires_at <= now:
                _trace_tokens.pop(key, None)
        if trace_key not in _trace_tokens and len(_trace_tokens) >= _MAX_ACTIVE_TRACES:
            return False
        _trace_tokens[trace_key] = _TraceToken(
            scope.token, scope.user_id, scope.tenant_id, scope.expires_at,
        )
        scope.trace_ids.add(trace_key)
    return True


def get_subject_token_for_trace(
    trace_id: str,
    *,
    user_id: str,
    tenant_id: str,
) -> str:
    """仅向同一用户、租户及 Trace 的执行链返回短期 subject token。"""
    trace_key = str(trace_id or "")
    if not trace_key:
        return ""
    with _lock:
        item = _trace_tokens.get(trace_key)
        if item is None:
            return ""
        if item.expires_at <= time.monotonic():
            _trace_tokens.pop(trace_key, None)
            return ""
        if (
            item.user_id != str(user_id or "")
            or item.tenant_id != str(tenant_id or "default")
        ):
            return ""
        return item.token


def get_current_subject_token(*, user_id: str, tenant_id: str) -> str:
    """读取当前 API 上下文 token；供管理端连接测试等不启动 Agent Trace 的入口使用。"""
    scope = _active_scope.get()
    if (
        scope is None
        or scope.expires_at <= time.monotonic()
        or scope.user_id != str(user_id or "")
        or scope.tenant_id != str(tenant_id or "default")
    ):
        return ""
    return scope.token


def reset_for_tests() -> None:
    """清空模块级缓存，供隔离测试使用。"""
    with _lock:
        _trace_tokens.clear()


__all__ = [
    "active_local_access_token_claims",
    "get_current_subject_token",
    "get_subject_token_for_trace",
    "register_subject_token_for_trace",
    "reset_for_tests",
    "scoped_request_subject_token",
    "verified_local_access_token",
]
