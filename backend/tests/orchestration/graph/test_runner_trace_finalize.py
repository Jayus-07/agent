"""stream_events 各退出路径的 trace 收尾单测（2026-09-23 P0-3 回归）

此前「生成器被 close（客户端断连 / 用户中止后前端停止拉流）」路径不执行
任何收尾：该轮 trace 永不 finish、root span 泄漏在内存 collector 里。
本文件锁定：正常完成 / 用户中止 / generator.close() / 内部异常 四条路径
下，每轮 trace 恰好 finish 一次且 root span 关闭、状态与原因可辨。

用假 graph 驱动 MultiAgentSystem.stream_events 的 worker 线程 + 合并队列
架构（同 test_stream_events_flow.py 的 harness）；finish 打桩避免触真
SQLite 存储，_end_root 走真实 collector 以验证 root span 确实关闭。
"""
import pytest

from backend.infra.llm import proxy as proxy_mod
from backend.observability.tracer import trace_collector
from backend.orchestration.graph.runner import GraphRunner
from backend.orchestration.graph.system import MultiAgentSystem


@pytest.fixture(autouse=True)
def _reset_sink():
    proxy_mod.reset_stream_sink()
    yield
    proxy_mod.reset_stream_sink()


@pytest.fixture(autouse=True)
def _allow_guard(monkeypatch):
    """跳过真 Input Guard（默认问题会被判 CLARIFY 短路，假图跑不到）。"""
    from backend.security.input_guard.types import GuardAction

    class _FakeResult:
        action = GuardAction.ALLOW
        message = ""

        def model_dump(self, mode="json"):
            return {"action": "allow"}

    class _FakeGuard:
        def guard(self, question, session_id=None):
            return _FakeResult()

    import backend.orchestration.graph.runner as runner_mod
    monkeypatch.setattr(runner_mod, "get_input_guard", lambda: _FakeGuard())


class _FinishSpy:
    """trace_collector.finish 替身：记录 (record, answer)，不触真存储。"""

    def __init__(self):
        self.calls: list = []

    def __call__(self, record, answer, total_ms, model, provider=""):
        self.calls.append((record, answer))


@pytest.fixture(autouse=True)
def _spy_finish(monkeypatch):
    spy = _FinishSpy()
    monkeypatch.setattr(trace_collector, "finish", spy)
    return spy


class _FakeMemory:
    def __init__(self):
        self.end_turn_calls = []
        self.failed_attempts = []
        self.end_turn_idempotency_keys = []
        self.end_turn_answer_metadata = []

    # 签名与 MemoryManager.start_session/end_turn 对齐（#420 起带 product/domain，
    # 缺参会让 runner 的记忆加载 TypeError 连锁失败整个套件）；
    # **_kwargs 兜底使 runner 未来再加记忆 kwarg 不再连锁崩本套件
    def start_session(self, session_id, question, user_id="default",
                      tenant_id="", domain=None, event_scope=None, product="",
                      **_kwargs):
        from backend.memory.short_term import ShortTermBuffer
        return ShortTermBuffer()

    def end_turn(self, session_id, question, answer, user_id="default",
                 tenant_id="", idempotency_key="", product="", trace_id="",
                 answer_metadata=None, **_kwargs):
        self.last_answer = answer
        self.end_turn_calls.append((session_id, question, answer))
        self.end_turn_idempotency_keys.append(idempotency_key)
        self.end_turn_answer_metadata.append(answer_metadata)

    def record_failed_attempt(self, session_id, **kwargs):
        self.failed_attempts.append((session_id, kwargs))


def _root(record):
    return next(sp for sp in record.spans if sp.parent_id is None)


def _make_system(graph):
    """绕过 __init__（不建真图），直接注入依赖。"""
    sys_obj = MultiAgentSystem.__new__(MultiAgentSystem)
    sys_obj._graph = graph
    sys_obj._memory = _FakeMemory()
    sys_obj._skill_nodes = {"rag_skill"}
    sys_obj._runner = GraphRunner(
        graph=graph, memory=sys_obj._memory, skill_nodes={"rag_skill"})
    return sys_obj


class _StaticGraph:
    """按序产出节点事件的假图。"""

    def __init__(self, events):
        self._events = events

    def stream(self, initial_state, config=None):
        yield from self._events


def test_background_handoff_returns_task_id_without_fallback_or_memory(_spy_finish):
    system = _make_system(_StaticGraph([
        {"__task_handoff": {"task_id": "durable-1"}},
    ]))
    events = list(system.stream_events("多来源报告", session_id="handoff-result"))
    done = [event["data"] for event in events if event["event"] == "done"]
    assert len(done) == 1
    assert done[0]["task_id"] == "durable-1"
    assert done[0]["answer_source"] == "persistent_task"
    assert "无结果" not in done[0]["answer"]
    assert system._memory.end_turn_calls == []
    assert len(_spy_finish.calls) == 1


class _CheckpointGraph(_StaticGraph):
    """捕获主图提交给 checkpointer 的每轮配置。"""

    checkpointer = object()

    def __init__(self, events):
        super().__init__(events)
        self.configs = []

    def stream(self, initial_state, config=None):
        self.configs.append(config)
        yield from self._events


class _AbortingGraph:
    """产出第一个事件后置位 stop_event，模拟用户在流式中途点停止。"""

    def __init__(self, events, stop_event):
        self._events = events
        self._stop_event = stop_event

    def stream(self, initial_state, config=None):
        for i, evt in enumerate(self._events):
            yield evt
            if i == 0:
                self._stop_event.set()


class _ExplodingGraph:
    """产出第一个事件后抛异常，模拟图执行内部错误。"""

    def __init__(self, events):
        self._events = events

    def stream(self, initial_state, config=None):
        for evt in self._events:
            yield evt
        raise RuntimeError("boom-in-graph")


class _TimedOutGraph:
    """图节点超时后退出：不得把未完成答案写入 Memory。"""

    def stream(self, initial_state, config=None):
        raise TimeoutError("synthetic-timeout")
        yield  # pragma: no cover


class _BlockingGraphUntilStopped:
    """Runner 关闭后等待取消信号的图，模拟仍在后台执行的节点。"""

    def __init__(self):
        import threading

        self.started = threading.Event()
        self.waiting = threading.Event()
        self.stopped = threading.Event()

    def stream(self, initial_state, config=None):
        self.started.set()
        yield {"router": {
            "route_mode": "plan",
            "cs_context": {},
            "query_understanding": {"intent": "general_chat"},
        }}
        self.waiting.set()
        import time
        from backend.core.request_context import is_cancelled

        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and not is_cancelled():
            time.sleep(0.005)
        if is_cancelled():
            self.stopped.set()
            yield {"reporter": {"final_answer": "不应持久化"}}


def _events_normal():
    return [
        {"router": {"route_mode": "plan", "cs_context": {}}},
        {"reporter": {"final_answer": "最终回答"}},
    ]


def test_normal_completion_finishes_once_with_answer(_spy_finish):
    import threading
    sys_obj = _make_system(_StaticGraph(_events_normal()))
    out = list(sys_obj.stream_events(
        "测试问题", "s-1", kb_id="default", user_id="u-1",
        stop_event=threading.Event(), idempotency_key="turn-key-1"))

    names = [e["event"] for e in out]
    assert "done" in names
    # 恰好 finish 一次，answer 为最终回答
    assert len(_spy_finish.calls) == 1
    record, answer = _spy_finish.calls[0]
    assert answer == "最终回答"
    timing = record.metadata["entry_timing"]
    assert 0 <= timing["before_trace_ms"] <= timing["worker_launch_ms"]
    assert all(0 <= timing[key] <= timing["before_trace_ms"] for key in (
        "clarify_cache_ms", "prompt_refresh_ms", "input_guard_ms",
    ))
    assert sys_obj._memory.end_turn_calls == [("s-1", "测试问题", "最终回答")]
    assert sys_obj._memory.end_turn_idempotency_keys == ["turn-key-1"]
    root = _root(record)
    assert root.end_time != ""
    assert root.status == "success"


def test_normal_completion_persists_the_same_rag_display_metadata_as_sse(_spy_finish):
    import threading

    rag_output = (
        '<!--RAGMETA{"answer_status":"rag_retrieval_degraded",'
        '"confidence":0.42}-->\n回答依据有限。\n\n'
        "### 参考文献\n\n"
        "1. **员工手册.pdf** (制度规范) — 第 4 页 · 请假制度 "
        "<!--doc:policy-doc--><!--source_meta:version_id=v2;"
        "effective_from=2026-01-01;effective_to=2026-12-31-->\n"
    )
    rag_step = {
        "1": {
            "step_id": "1", "capability": "rag.search", "status": "success",
            "output": rag_output,
        },
    }
    graph = _StaticGraph([
        {"router": {"route_mode": "plan", "cs_context": {}}},
        {"supervisor": {"step_results": rag_step}},
        {"reporter": {"final_answer": "回答依据有限。"}},
    ])
    system = _make_system(graph)

    events = list(system.stream_events(
        "年假怎么申请？", "s-rag", kb_id="default", user_id="u-rag",
        stop_event=threading.Event(),
    ))

    done = next(event["data"] for event in events if event["event"] == "done")
    saved = system._memory.end_turn_answer_metadata[0]
    assert saved["answer_status"] == done["answer_status"] == "rag_retrieval_degraded"
    assert saved["confidence"] == done["confidence"] == 0.42
    assert saved["sources"] == done["sources"]
    assert saved["sources"][0]["version_id"] == "v2"
    assert saved["sources"][0]["effective_from"] == "2026-01-01"
    assert saved["sources"][0]["effective_to"] == "2026-12-31"
    assert saved["reply_source"] == done["reply_source"] == "knowledge_base"


def test_main_checkpointer_uses_opaque_unique_thread_id_per_turn():
    import threading

    graph = _CheckpointGraph(_events_normal())
    sys_obj = _make_system(graph)
    for _ in range(2):
        list(sys_obj.stream_events(
            "测试问题", "private-session", user_id="private-user",
            tenant_id="private-tenant", stop_event=threading.Event(),
        ))

    thread_ids = [config["configurable"]["thread_id"] for config in graph.configs]
    assert len(thread_ids) == 2
    assert len(set(thread_ids)) == 2
    assert all(value.startswith("agent-") for value in thread_ids)
    assert all(
        sensitive not in thread_id
        for thread_id in thread_ids
        for sensitive in ("private-session", "private-user", "private-tenant")
    )


def test_user_abort_mid_stream_finishes_once_with_reason(_spy_finish):
    import threading
    stop_event = threading.Event()
    sys_obj = _make_system(_AbortingGraph(_events_normal(), stop_event))
    out = list(sys_obj.stream_events(
        "测试问题", "s-1", kb_id="default", user_id="u-1",
        stop_event=stop_event))

    names = [e["event"] for e in out]
    # 中止路径：有 error 帧、无 done 帧
    assert "error" in names
    assert "done" not in names
    assert len(_spy_finish.calls) == 1
    record, _answer = _spy_finish.calls[0]
    root = _root(record)
    assert root.end_time != ""
    # STOP CS-A P0-3/F4（d0c9a5a）：用户主动中止终态语义 = cancelled
    # （纯断连仍为 error，见下方 disconnect 用例）
    assert root.status == "cancelled"
    assert root.metrics.get("reason") == "user_abort"
    assert sys_obj._memory.end_turn_calls == []


def test_generator_close_finishes_once_as_client_disconnect(_spy_finish):
    """断连等价路径：消费方 close() 生成器 → GeneratorExit → 恰好收尾一次。

    修复前：close 后 finally 只管 end_turn，trace 永不 finish（P0-3 本体）。
    """
    import threading
    sys_obj = _make_system(_StaticGraph(_events_normal()))
    gen = sys_obj.stream_events(
        "测试问题", "s-1", kb_id="default", user_id="u-1",
        stop_event=threading.Event())

    first = next(gen)          # 消费一个事件后挂起在 yield 处
    # 假图只有router/reporter；reporter已声明的summary日志也可能是首帧。
    assert first["event"] in ("status", "delta", "log")
    if first["event"] == "log":
        assert (first["data"]["node"], first["data"]["step_id"]) == ("reporter", "summary")
        assert first["data"]["payload"]["char_count"] == len("最终回答")
    gen.close()                # GeneratorExit 在挂起点抛出

    assert len(_spy_finish.calls) == 1
    record, _answer = _spy_finish.calls[0]
    root = _root(record)
    assert root.end_time != ""
    assert root.status == "error"
    # stop_event 未置位 → 归因为客户端断连，而非用户中止
    assert root.metrics.get("reason") == "client_disconnect"
    assert sys_obj._memory.end_turn_calls == []


def test_generator_close_stops_background_graph_without_persisting_memory(_spy_finish):
    """Runner 被关闭时应停止后台图，避免无人消费时继续执行节点副作用。"""
    graph = _BlockingGraphUntilStopped()
    sys_obj = _make_system(graph)
    gen = sys_obj.stream_events(
        "测试问题", "s-1", kb_id="default", user_id="u-1",
    )

    next(gen)
    assert graph.started.wait(timeout=1)
    assert graph.waiting.wait(timeout=1)
    gen.close()

    assert graph.stopped.wait(timeout=1)
    assert sys_obj._memory.end_turn_calls == []
    assert len(_spy_finish.calls) == 1
    record, _answer = _spy_finish.calls[0]
    assert _root(record).metrics.get("reason") == "client_disconnect"


def test_generator_close_after_abort_reports_user_abort(_spy_finish):
    """stop 已置位后再 close → 归因 user_abort（中止在前，断连只是收尾方式）。"""
    import threading
    stop_event = threading.Event()
    sys_obj = _make_system(_AbortingGraph(_events_normal(), stop_event))
    gen = sys_obj.stream_events(
        "测试问题", "s-1", kb_id="default", user_id="u-1",
        stop_event=stop_event)

    next(gen)
    stop_event.set()           # 模拟先 /chat/abort
    gen.close()

    assert len(_spy_finish.calls) == 1
    record, _answer = _spy_finish.calls[0]
    assert _root(record).metrics.get("reason") == "user_abort"
    assert sys_obj._memory.end_turn_calls == []


def test_worker_exception_finishes_once_with_error(_spy_finish):
    sys_obj = _make_system(_ExplodingGraph(_events_normal()))
    out = list(sys_obj.stream_events(
        "测试问题", "s-1", kb_id="default", user_id="u-1"))

    names = [e["event"] for e in out]
    assert "error" in names
    assert len(_spy_finish.calls) == 1
    record, _answer = _spy_finish.calls[0]
    assert next(event for event in out if event["event"] == "error")["data"]["trace_id"] == record.id
    root = _root(record)
    assert root.end_time != ""
    assert root.status == "error"
    assert root.metrics.get("error") == "graph_failed"
    assert sys_obj._memory.end_turn_calls == []


def test_worker_error_finishes_before_client_closes_stream(_spy_finish):
    sys_obj = _make_system(_ExplodingGraph(_events_normal()))
    stream = sys_obj.stream_events(
        "Synthetic failure test", "s-error-close", kb_id="default", user_id="u-1",
        tenant_id="tenant-a", product_id="agent",
    )
    try:
        frame = next(event for event in stream if event["event"] == "error")
        assert len(_spy_finish.calls) == 1
        record, _answer = _spy_finish.calls[0]
        assert frame["data"]["trace_id"] == record.id
        assert _root(record).status == "error"
        [(session, failure)] = sys_obj._memory.failed_attempts
        assert session == "s-error-close"
        assert failure["trace_id"] == record.id
        assert failure["user_id"] == "u-1"
        assert failure["tenant_id"] == "tenant-a"
        assert failure["product"] == "agent"
        assert "question" not in failure
    finally:
        stream.close()
    assert len(_spy_finish.calls) == 1


def test_worker_timeout_does_not_persist_memory(_spy_finish):
    sys_obj = _make_system(_TimedOutGraph())
    out = list(sys_obj.stream_events(
        "Synthetic timeout", "s-timeout", user_id="u-1",
        tenant_id="tenant-a", product_id="agent",
    ))

    assert any(event["event"] == "error" for event in out)
    assert not any(event["event"] == "done" for event in out)
    assert len(_spy_finish.calls) == 1
    assert sys_obj._memory.end_turn_calls == []
    [(session, failure)] = sys_obj._memory.failed_attempts
    assert session == "s-timeout"
    assert failure["error_code"] == "TIMEOUT"
    assert failure["trace_id"] == _spy_finish.calls[0][0].id


def test_double_close_does_not_finish_twice(_spy_finish):
    """幂等：收尾后再次 close 不产生第二次 finish（哨兵竞态防御）。"""
    import threading
    sys_obj = _make_system(_StaticGraph(_events_normal()))
    gen = sys_obj.stream_events(
        "测试问题", "s-1", kb_id="default", user_id="u-1",
        stop_event=threading.Event())

    next(gen)
    gen.close()
    try:
        gen.close()            # 第二次 close 是 no-op，但防御性锁定语义
    except StopIteration:
        pass

    assert len(_spy_finish.calls) == 1
    assert sys_obj._memory.end_turn_calls == []
