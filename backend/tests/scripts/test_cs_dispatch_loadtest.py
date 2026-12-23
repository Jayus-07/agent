"""cs_dispatch_loadtest 修正版回归（Q4 2026-11-03）。

锁定三件事：
  1. 延迟分位数只统计 2xx，错误（4xx/5xx/异常）独立计数不混入；
  2. 小样本 p95/p99 索引不越界；
  3. 持续负载为 open-loop 定时发射——短窗口内实际发射速率应接近目标，
     而不是旧串行实现的 1/延迟。
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest

import scripts.cs_dispatch_loadtest as loadtest
from scripts.cs_dispatch_loadtest import _pool_size, summarize


def test_summary_excludes_errors_from_latency_percentiles():
    records = [(0.10 * i, 200) for i in range(1, 101)]  # 0.1s..10.0s
    records.append((0.001, 429))   # 网关限流
    records.append((99.0, 500))    # 服务端错误
    records.append((98.0, "ConnectError"))
    s = summarize(records)
    assert s["total"] == 103
    assert s["success"] == 100
    assert s["success_ratio"] == round(100 / 103, 4)
    assert s["errors"] == {"429": 1, "500": 1, "ConnectError": 1}
    # 99s/98s 的错误耗时不得污染成功延迟分位数
    assert s["max_s"] == 10.0
    assert s["p95_s"] == 9.5


def test_summary_small_sample_indices_do_not_underflow():
    s = summarize([(0.5, 200)])
    assert s["p95_s"] == 0.5 and s["p99_s"] == 0.5 and s["count"] == 1
    empty = summarize([])
    assert empty["count"] == 0 and empty["success"] == 0
    assert "p95_s" not in empty


@pytest.mark.parametrize("rps,duration", [(20, 2), (50, 1)])
async def test_sustained_emits_near_target_rate(rps, duration, monkeypatch):
    """open-loop 发射速率必须接近目标（旧串行实现达不到）。

    发射节拍由虚拟时钟驱动：脚本里的时钟与 sleep 只在本用例内换成按节拍
    精确推进的假实现，请求桩仍按真实时间耗 50ms。旧写法拿真实墙上时钟
    断言，CI 负载高时 asyncio.sleep 多睡，50rps×1s 实测只发出 28 个。
    """

    class _SlowClient:
        """每个请求耗 50ms 的最小桩（不触网），并记下每次发起的真实时刻。"""

        def __init__(self):
            self.calls = 0
            self.called_at = []

        async def get(self, url, headers=None):  # noqa: ARG002
            self.calls += 1
            self.called_at.append(time.perf_counter())
            await asyncio.sleep(0.05)

            class _Resp:
                status_code = 200

            return _Resp()

    virtual_now = [0.0]

    async def _advance(seconds):
        virtual_now[0] += max(0.0, seconds)
        await asyncio.sleep(0)

    monkeypatch.setattr(loadtest, "time", SimpleNamespace(perf_counter=lambda: virtual_now[0]))
    monkeypatch.setattr(loadtest, "asyncio", SimpleNamespace(
        create_task=asyncio.create_task, gather=asyncio.gather, sleep=_advance,
        TimeoutError=asyncio.TimeoutError,
    ))

    client = _SlowClient()
    records, emit_rps, _finish_rps = await loadtest.run_sustained(
        client, "http://stub", {}, rps=rps, duration_s=duration,
    )
    # 节拍由时钟精确决定，浮点累计误差最多多发出一个
    assert abs(len(records) - rps * duration) <= 1
    assert emit_rps == pytest.approx(rps, rel=0.05)
    # open-loop 不等待响应：全部请求在远短于串行耗时（每请求 50ms）内发起
    assert client.called_at[-1] - client.called_at[0] < len(records) * 0.05 / 2
    assert all(status == 200 for _lat, status in records)


def test_pool_size_covers_open_loop_inflight():
    """Review P2：连接池必须覆盖 open-loop 在途上界（rps×超时），否则客户端排队虚报发射速率。"""
    # 8rps×15s=120 在途 → 池至少 512 下限
    assert _pool_size(concurrency=50, rps=8) == 512
    # 25rps×15s=375 < 512 → 仍取下限
    assert _pool_size(concurrency=10, rps=25) == 512
    # 200rps×15s=3000 → 被 2000 上界钳制
    assert _pool_size(concurrency=200, rps=200) == 2000
    # 突发并发大于稳态在途时取并发
    assert _pool_size(concurrency=1000, rps=1) == 1000
