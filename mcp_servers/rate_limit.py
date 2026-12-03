"""标准 MCP HTTP 工具调用的跨域租户限流。"""
from __future__ import annotations

import hashlib
import os
import secrets
import time
from collections import defaultdict, deque
from threading import Lock
from typing import Callable

_TENANT_WINDOW_LUA = """
local key = KEYS[1]
local redis_time = redis.call('TIME')
local now_ms = (tonumber(redis_time[1]) * 1000)
    + math.floor(tonumber(redis_time[2]) / 1000)
local window_ms = tonumber(ARGV[1])
local limit = tonumber(ARGV[2])
local member = ARGV[3]
redis.call('ZREMRANGEBYSCORE', key, 0, now_ms - window_ms)
local count = redis.call('ZCARD', key)
if count >= limit then
    local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
    local retry_ms = window_ms
    if oldest[2] then
        retry_ms = math.max(1, window_ms - (now_ms - tonumber(oldest[2])))
    end
    return {0, retry_ms}
end
redis.call('ZADD', key, now_ms, member)
redis.call('PEXPIRE', key, window_ms)
return {1, 0}
"""


class MCPRateLimiterUnavailableError(RuntimeError):
    """生产环境无法使用跨实例租户限流存储。"""


class MCPTenantRateLimiter:
    """以认证控制面 Redis 滑动窗口限制租户总调用量。"""

    def __init__(
        self,
        *,
        requests: int | None = None,
        window_seconds: int | None = None,
        environment: str | None = None,
        redis_getter: Callable[[], object | None] | None = None,
        clock: Callable[[], float] = time.time,
    ):
        try:
            self.requests = int(
                requests if requests is not None else os.getenv(
                    "MCP_TENANT_RATE_LIMIT_REQUESTS", "300",
                )
            )
            self.window_seconds = int(
                window_seconds if window_seconds is not None else os.getenv(
                    "MCP_TENANT_RATE_LIMIT_WINDOW_SECONDS", "60",
                )
            )
        except (TypeError, ValueError) as exc:
            raise RuntimeError("MCP 租户限流窗口和请求数必须是正整数") from exc
        if self.requests < 1 or self.window_seconds < 1:
            raise RuntimeError("MCP 租户限流窗口和请求数必须是正整数")

        env_name = str(
            environment if environment is not None else os.getenv("ENVIRONMENT", "development")
        ).strip().lower()
        self.production_like = env_name in {"staging", "stage", "production", "prod"}
        self._redis_getter = redis_getter or self._get_control_plane_redis
        self._clock = clock
        self._local: dict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()

    @staticmethod
    def _get_control_plane_redis():
        from backend.infra.redis.client import get_auth_redis

        return get_auth_redis()

    @staticmethod
    def _tenant_key(tenant_id: str) -> str:
        tenant_digest = hashlib.sha256(tenant_id.encode("utf-8")).hexdigest()
        return f"agent:mcp:tenant-rate:{tenant_digest}"

    def check(self, tenant_id: str) -> tuple[bool, float]:
        """返回 (是否允许, 被限流时建议等待秒数)。"""
        tenant = str(tenant_id or "").strip()
        if not tenant:
            raise ValueError("缺少已验证的 MCP 租户身份")

        try:
            redis = self._redis_getter()
        except Exception as exc:
            if self.production_like:
                raise MCPRateLimiterUnavailableError(
                    "Redis tenant limiter unavailable"
                ) from exc
            return self._check_local(tenant)
        if redis is None:
            if self.production_like:
                raise MCPRateLimiterUnavailableError(
                    "Redis tenant limiter unavailable"
                )
            return self._check_local(tenant)

        window_ms = self.window_seconds * 1000
        try:
            result = redis.eval(
                _TENANT_WINDOW_LUA,
                1,
                self._tenant_key(tenant),
                window_ms,
                self.requests,
                secrets.token_hex(16),
            )
            allowed = bool(int(result[0]))
            retry_ms = max(0, int(result[1]))
            return allowed, retry_ms / 1000
        except Exception as exc:  # Redis 失败时，生产仍须 fail-closed
            if self.production_like:
                raise MCPRateLimiterUnavailableError(
                    "Redis tenant limiter unavailable"
                ) from exc
            return self._check_local(tenant)

    def _check_local(self, tenant_id: str) -> tuple[bool, float]:
        now = self._clock()
        cutoff = now - self.window_seconds
        with self._lock:
            events = self._local[tenant_id]
            while events and events[0] <= cutoff:
                events.popleft()
            if len(events) >= self.requests:
                return False, max(0.001, self.window_seconds - (now - events[0]))
            events.append(now)
            return True, 0.0


_limiter: MCPTenantRateLimiter | None = None
_limiter_lock = Lock()


def get_mcp_tenant_rate_limiter() -> MCPTenantRateLimiter:
    """按服务进程配置惰性创建单例。"""
    global _limiter
    if _limiter is None:
        with _limiter_lock:
            if _limiter is None:
                _limiter = MCPTenantRateLimiter()
    return _limiter


def enforce_mcp_tenant_rate_limit(tenant_id: str) -> None:
    """超限或生产 Redis 不可用时，以安全错误拒绝工具执行。"""
    from mcp_servers.manager import MCPToolError

    try:
        allowed, retry_after = get_mcp_tenant_rate_limiter().check(tenant_id)
    except ValueError:
        raise MCPToolError(
            "调用缺少可信租户身份，已拒绝执行",
            "unauthenticated",
            next_step="使用已绑定租户的 OAuth MCP 访问令牌重新连接",
        ) from None
    except MCPRateLimiterUnavailableError:
        raise MCPToolError(
            "租户限流服务暂不可用，工具调用已拒绝",
            "service_unavailable",
            retryable=True,
            next_step="稍后重试；持续失败时联系平台管理员检查 Redis",
        ) from None
    if not allowed:
        retry_seconds = max(1, int(retry_after + 0.999))
        raise MCPToolError(
            "当前租户 MCP 调用频率已达到上限",
            "rate_limited",
            retryable=True,
            next_step=f"等待约 {retry_seconds} 秒后重试，或联系管理员调整租户限额",
        )


__all__ = [
    "MCPRateLimiterUnavailableError",
    "MCPTenantRateLimiter",
    "enforce_mcp_tenant_rate_limit",
    "get_mcp_tenant_rate_limiter",
]
