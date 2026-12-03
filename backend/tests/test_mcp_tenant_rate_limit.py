"""标准 MCP 租户限流测试。"""
from __future__ import annotations

import os
from urllib.parse import urlparse
from uuid import uuid4

import pytest

from mcp_servers.rate_limit import (
    MCPRateLimiterUnavailableError,
    MCPTenantRateLimiter,
)


def test_local_rate_limit_isolated_by_tenant_and_sliding_window():
    now = [100.0]
    limiter = MCPTenantRateLimiter(
        requests=2,
        window_seconds=10,
        environment="testing",
        redis_getter=lambda: None,
        clock=lambda: now[0],
    )

    assert limiter.check("tenant-a") == (True, 0.0)
    assert limiter.check("tenant-a") == (True, 0.0)
    allowed, retry_after = limiter.check("tenant-a")
    assert not allowed and retry_after == 10
    assert limiter.check("tenant-b") == (True, 0.0)

    now[0] += 10.1
    assert limiter.check("tenant-a") == (True, 0.0)


def test_production_requires_shared_redis_limiter():
    limiter = MCPTenantRateLimiter(
        requests=2,
        window_seconds=10,
        environment="production",
        redis_getter=lambda: None,
    )

    with pytest.raises(MCPRateLimiterUnavailableError):
        limiter.check("tenant-a")


def test_redis_failure_is_fail_closed_in_production():
    class BrokenRedis:
        def eval(self, *_args):
            raise OSError("backend details must not escape")

    limiter = MCPTenantRateLimiter(
        requests=2,
        window_seconds=10,
        environment="production",
        redis_getter=BrokenRedis,
    )

    with pytest.raises(MCPRateLimiterUnavailableError):
        limiter.check("tenant-a")


def test_redis_client_factory_failure_is_fail_closed_in_production():
    def fail_factory():
        raise OSError("Redis config must not escape")

    limiter = MCPTenantRateLimiter(
        requests=2,
        window_seconds=10,
        environment="production",
        redis_getter=fail_factory,
    )

    with pytest.raises(MCPRateLimiterUnavailableError):
        limiter.check("tenant-a")


def test_redis_window_uses_hashed_tenant_key():
    calls = []

    class FakeRedis:
        def eval(self, script, key_count, key, *arguments):
            calls.append((script, key_count, key, arguments))
            return [1, 0]

    def fail_if_local_clock_is_used():
        raise AssertionError("Redis window must use Redis server time")

    limiter = MCPTenantRateLimiter(
        requests=4,
        window_seconds=20,
        environment="production",
        redis_getter=FakeRedis,
        clock=fail_if_local_clock_is_used,
    )

    assert limiter.check("sensitive-tenant-id") == (True, 0.0)
    assert len(calls) == 1
    assert calls[0][1] == 1
    assert "sensitive-tenant-id" not in calls[0][2]
    assert calls[0][2].startswith("agent:mcp:tenant-rate:")
    assert "redis.call('TIME')" in calls[0][0]
    assert calls[0][3][0:2] == (20_000, 4)
    assert len(calls[0][3][2]) == 32


def test_shared_redis_window_is_shared_between_limiter_instances():
    redis_url = os.getenv("MCP_TENANT_RATE_LIMIT_TEST_REDIS_URL", "").strip()
    if not redis_url:
        pytest.skip("需要专用 Redis 才运行 Lua 跨实例验收")

    import redis

    parsed = urlparse(redis_url)
    try:
        database = int(parsed.path.lstrip("/"))
    except ValueError:
        database = -1
    local_isolated_redis = (
        os.getenv("MCP_TENANT_RATE_LIMIT_TEST_LOCAL_REDIS", "").strip() == "1"
    )
    expected_port = 6381 if local_isolated_redis else 6380
    if (
        parsed.scheme != "redis"
        or parsed.hostname not in {"127.0.0.1", "localhost"}
        or parsed.port != expected_port
        or parsed.username is not None
        or parsed.password is not None
        or database != 15
    ):
        pytest.fail(
            "Redis 集成测试仅允许连接本机专用数据库 15；CI 使用 6380，"
            "显式本机隔离模式使用 6381"
        )

    client = redis.Redis.from_url(redis_url, decode_responses=True)
    client.ping()
    tenant_id = f"mcp-ci-{uuid4().hex}"
    other_tenant_id = f"mcp-ci-{uuid4().hex}"
    tenant_key = MCPTenantRateLimiter._tenant_key(tenant_id)
    other_tenant_key = MCPTenantRateLimiter._tenant_key(other_tenant_id)

    def fail_if_worker_clock_is_used():
        raise AssertionError("Redis window must use Redis server time")

    first_worker = MCPTenantRateLimiter(
        requests=2,
        window_seconds=60,
        environment="production",
        redis_getter=lambda: client,
        clock=fail_if_worker_clock_is_used,
    )
    second_worker = MCPTenantRateLimiter(
        requests=2,
        window_seconds=60,
        environment="production",
        redis_getter=lambda: client,
        clock=fail_if_worker_clock_is_used,
    )
    try:
        assert first_worker.check(tenant_id) == (True, 0.0)
        assert second_worker.check(tenant_id) == (True, 0.0)
        allowed, retry_after = first_worker.check(tenant_id)
        assert not allowed
        assert 0 < retry_after <= 60
        assert second_worker.check(other_tenant_id) == (True, 0.0)
    finally:
        client.delete(tenant_key, other_tenant_key)
        client.close()


def test_missing_tenant_is_rejected():
    limiter = MCPTenantRateLimiter(
        requests=2,
        window_seconds=10,
        environment="testing",
        redis_getter=lambda: None,
    )

    with pytest.raises(ValueError):
        limiter.check("")
