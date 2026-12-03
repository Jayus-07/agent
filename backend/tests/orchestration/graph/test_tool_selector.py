# -*- coding: utf-8 -*-
"""tool_selector（FC 工具选择节点）单测——全部 mock LLM，不依赖外部服务。

覆盖:
  - 门控: 校验后的 fast_path 零 LLM / 灰区受限消歧 / 非 direct 模式 / 无候选阻断
  - FC 成功: 选定候选 + 填参 + candidates 重排
  - 降级: 越界选择重试后成功 / 重试仍失败澄清 / 参数校验失败重试
  - 无 tool_calls（无匹配）→ 澄清阻断
  - LLM 异常 → 澄清阻断
  - events 层: fc/no_match 发 log 事件，直通不发
"""
from unittest.mock import patch

import pytest
from langchain_core.messages import AIMessage

import backend.orchestration.graph.tool_selector as ts
from backend.orchestration.graph.tool_selector import tool_selector_node


def _tc(name: str, args: dict) -> dict:
    return {"name": name, "args": args, "id": "call_1"}


class _FakeBound:
    def __init__(self, fake: "_FakeLLM"):
        self._fake = fake

    def invoke(self, input=None, **kwargs):
        # 真实链路经 safe_call_with_timeout 以 input=/max_tokens= 关键字传参
        # （与 llm_router 同模式）
        self._fake.bound_calls += 1
        self._fake.last_messages = input
        resp = self._fake.responses.pop(0) if self._fake.responses else AIMessage(content="")
        if isinstance(resp, Exception):
            raise resp
        return resp


class _FakeLLM:
    """bind_tools 桩：记录绑定的 tools，按序返回 AIMessage / 抛异常。"""

    def __init__(self, responses=None):
        self.responses = list(responses or [])
        self.bound_calls = 0
        self.bound_tools = None
        self.last_messages = None

    def bind_tools(self, tools):
        self.bound_tools = tools
        return _FakeBound(self)


def _state(candidates, question="生成上个月 Amazon US 的销售日报",
           route_mode="direct", **extra):
    domain = extra.pop("domain", "")
    selection_mode = extra.pop("selection_mode", "llm_selection")
    top = candidates[0] if candidates else {}
    second = candidates[1] if len(candidates) > 1 else {}
    top_score = float(top.get("score") or 0.0)
    second_score = float(second.get("score") or 0.0)
    routing_meta = {
        "domain": domain,
        "selection_mode": selection_mode,
        "tool_route_mode": selection_mode,
        "fine_top1_score": top_score,
        "fine_top2": second.get("name", ""),
        "fine_top2_score": second_score,
        "fine_margin": top_score - second_score,
        "score_type": extra.pop("score_type", "vector_similarity_heuristic"),
        "selected_tool": top.get("name", "") if selection_mode == "fast_path" else "",
    }
    st = {
        "question": question,
        "route_mode": route_mode,
        "domain": domain,
        "tool_route_mode": selection_mode,
        "selected_tool": extra.pop("selected_tool", routing_meta["selected_tool"]),
        "route_decision": {"execution_mode": "direct", "candidates": candidates,
                           "confidence": 0.7, "routing_meta": routing_meta},
    }
    st.update(extra)
    return st


def _valid_fast_path_state():
    return _state([{
        "name": "sql.query", "score": 0.9, "risk": "LOW",
        "fast_path_enabled": True, "permission_ready": True,
    }], domain="data", selection_mode="fast_path")


class TestGating:
    @pytest.mark.parametrize(
        "denied_field", [None, "permission_ready", "fast_path_enabled", "risk", "missing"],
    )
    def test_engine_projection_preserves_fast_path_evidence(self, denied_field):
        """真实引擎序列化和V2投影后，可用能力直通，缺失安全条件仍阻断。"""
        from backend.orchestration.router.engine import RoutingEngine
        from backend.orchestration.router.models import ExecutionModeDecision
        from backend.orchestration.router.projection import (
            build_route_decision_v2_from_engine,
            project_route_decision_to_legacy_state,
        )

        row = {"name": "rag.search", "score": 0.899, "risk": "LOW",
               "fast_path_enabled": True, "permission_ready": True}
        if denied_field == "missing":
            row = {"name": "rag.search", "score": 0.899}
        elif denied_field:
            row[denied_field] = "HIGH" if denied_field == "risk" else False
        decision = RoutingEngine._assemble(
            {"domain": "knowledge", "confidence": 0.95, "source": "rule"},
            {"domain": "knowledge", "capability": "rag.search",
             "candidates": [row, {"name": "web.search", "score": 0.3}],
             "confidence": 0.899, "selection_mode": "fast_path",
             "top1_score": 0.899, "top2": "web.search", "top2_score": 0.3,
             "margin": 0.599, "score_type": "vector_similarity_heuristic"},
            ExecutionModeDecision(mode="direct", target="rag.search"),
            decision_source="domain_capability_policy",
        )
        # 经过JSON往返，不能只测手写的selector状态字典。
        decision = type(decision).model_validate_json(decision.model_dump_json())
        state = project_route_decision_to_legacy_state(
            build_route_decision_v2_from_engine(decision),
        )
        state["question"] = "退款流程是什么？"
        fake = _FakeLLM()
        with patch.object(ts, "llm", fake):
            out = tool_selector_node(state)
        assert fake.bound_calls == 0
        if denied_field:
            assert out["selection_blocked"] is True
        else:
            assert out["_tool_selection"]["reason"] == "validated_hierarchical_fast_path"
            assert out["_tool_selection"]["capability"] == "rag.search"

    def test_fast_path_skips_llm(self):
        """已注册、低风险且分数与 margin 达标的 hierarchical Fast Path 直通。"""
        fake = _FakeLLM()
        with patch.object(ts, "llm", fake):
            out = tool_selector_node(_state([{
                "name": "sql.query", "score": 0.91, "risk": "LOW",
                "fast_path_enabled": True, "permission_ready": True,
            }], domain="data", selection_mode="fast_path"))
        assert fake.bound_calls == 0
        assert out["_tool_selection"]["reason"] == "validated_hierarchical_fast_path"
        assert "resolved_params" not in out

    def test_fast_path_pins_executor_to_validated_target(self):
        state = _state([
            {"name": "sql.query", "score": 0.9, "risk": "LOW",
             "fast_path_enabled": True, "permission_ready": True},
            {"name": "data.collect", "score": 0.7, "risk": "HIGH",
             "fast_path_enabled": False, "permission_ready": True},
        ], domain="data", selection_mode="fast_path")
        state["route_decision"]["candidates"].reverse()
        out = tool_selector_node(state)
        assert out["_tool_selection"]["capability"] == "sql.query"
        assert [row["name"] for row in out["route_decision"]["candidates"]] == ["sql.query"]

    def test_direct_hint_without_selection_mode_is_blocked(self):
        out = tool_selector_node(_state(
            [{"name": "sql.query", "score": 0.99}], selection_mode=""))
        assert out["selection_blocked"] is True
        assert out["_tool_selection"]["reason"] == "selection_mode_missing_or_invalid"

    def test_gray_zone_uses_fc_even_for_fast_path_capability(self):
        """Fast Path allowlist 能力的低分候选仍必须经过 FC 灰区消歧。"""
        fake = _FakeLLM([AIMessage(content="", tool_calls=[
            _tc("rag__search", {"question": "退款政策"})])])
        with patch.object(ts, "llm", fake):
            out = tool_selector_node(_state(
                [{"name": "rag.search", "score": 0.7}], domain="knowledge"))
        assert fake.bound_calls == 1
        assert out["resolved_params"] == {"question": "退款政策"}

    def test_not_direct_mode_passthrough(self):
        fake = _FakeLLM()
        with patch.object(ts, "llm", fake):
            out = tool_selector_node(_state(
                [{"name": "report.generate", "score": 0.7}], route_mode="plan"))
        assert out["_tool_selection"]["reason"] == "not_direct"

    def test_no_candidates_passthrough(self):
        fake = _FakeLLM()
        with patch.object(ts, "llm", fake):
            out = tool_selector_node(_state([]))
        assert out["selection_blocked"] is True
        assert out["_tool_selection"]["reason"] == "no_valid_candidates"

    def test_unregistered_candidates_passthrough(self):
        fake = _FakeLLM()
        with patch.object(ts, "llm", fake):
            out = tool_selector_node(_state([{"name": "ghost.cap", "score": 0.9}]))
        assert out["selection_blocked"] is True
        assert out["_tool_selection"]["reason"] == "no_valid_candidates"


class TestFCSelection:
    def test_select_and_fill_params(self):
        """正常路径：模型在候选内选择 + 填 enum 参数，候选重排到首位"""
        fake = _FakeLLM([AIMessage(content="", tool_calls=[
            _tc("report__generate", {"report_type": "daily_sales"})])])
        with patch.object(ts, "llm", fake):
            out = tool_selector_node(_state([
                {"name": "report.generate", "score": 0.7},
                {"name": "rag.search", "score": 0.65},
            ]))
        assert fake.bound_calls == 1
        # 只把已注册候选绑给模型（2 个）
        assert len(fake.bound_tools) == 2
        assert out["resolved_params"] == {"report_type": "daily_sales"}
        # candidates[0] 更新为模型选中的能力
        assert out["route_decision"]["candidates"][0]["name"] == "report.generate"
        assert out["route_decision"]["candidates"][1]["name"] == "rag.search"
        assert out["_tool_selection"]["source"] == "fc"
        assert out["_tool_selection"]["attempts"] == 1

    def test_empty_args_do_not_inject_auto_only_parameters(self):
        """business.analyze 全 auto 参数 → 模型返回空 args → 保持运行时注入"""
        fake = _FakeLLM([AIMessage(content="", tool_calls=[
            _tc("business__analyze", {})])])
        with patch.object(ts, "llm", fake):
            out = tool_selector_node(_state([{"name": "business.analyze", "score": 0.7}]))
        assert out["resolved_params"] == {}

    def test_out_of_candidate_retry_then_success(self):
        """越界选择 → 带反馈重试 1 次 → 第二次合法则采纳"""
        fake = _FakeLLM([
            AIMessage(content="", tool_calls=[_tc("email__send", {"to": "x"})]),
            AIMessage(content="", tool_calls=[
                _tc("report__generate", {"report_type": "daily_sales"})]),
        ])
        with patch.object(ts, "llm", fake):
            out = tool_selector_node(_state([
                {"name": "report.generate", "score": 0.7},
            ]))
        assert fake.bound_calls == 2
        # 重试时反馈已拼进 prompt
        assert "上次尝试失败" in fake.last_messages[1][1]
        assert out["resolved_params"] == {"report_type": "daily_sales"}
        assert out["_tool_selection"]["attempts"] == 2

    def test_invalid_enum_retry_then_give_up(self):
        """参数校验失败重试 1 次仍失败 → 澄清，候选与参数不动"""
        fake = _FakeLLM([
            AIMessage(content="", tool_calls=[
                _tc("report__generate", {"report_type": "bad_type"})]),
            AIMessage(content="", tool_calls=[
                _tc("report__generate", {"report_type": "still_bad"})]),
        ])
        with patch.object(ts, "llm", fake):
            out = tool_selector_node(_state([{"name": "report.generate", "score": 0.7}]))
        assert fake.bound_calls == 2
        assert out["_tool_selection"]["reason"] == "fc_invalid_after_retry"
        assert "resolved_params" not in out
        # 候选未被改写
        assert out["route_decision"]["candidates"][0]["name"] == "report.generate"

    def test_no_tool_calls_means_no_match(self):
        """模型明确不调工具（无匹配/降级话术）→ 澄清阻断，不重试"""
        fake = _FakeLLM([AIMessage(content="无匹配工具")])
        with patch.object(ts, "llm", fake):
            out = tool_selector_node(_state([{"name": "report.generate", "score": 0.7}]))
        assert fake.bound_calls == 1
        assert out["_tool_selection"]["source"] == "no_match"
        assert "resolved_params" not in out

    def test_no_tool_calls_with_multiple_candidates_blocks_execution(self):
        fake = _FakeLLM([AIMessage(content="无匹配工具")])
        with patch.object(ts, "llm", fake):
            out = tool_selector_node(_state([
                {"name": "report.generate", "score": 0.7},
                {"name": "web.search", "score": 0.68},
            ]))
        assert out["selection_blocked"] is True
        assert out["_tool_selection"]["reason"] == "model_declined"

    def test_llm_exception_passthrough(self, monkeypatch):
        monkeypatch.setattr(ts, "_selector_llm_retries", lambda: 1)
        fake = _FakeLLM([RuntimeError("connection refused")])
        fake.responses.append(RuntimeError("connection refused"))
        with patch.object(ts, "llm", fake):
            out = tool_selector_node(_state([{"name": "report.generate", "score": 0.7}]))
        assert out["_tool_selection"]["reason"] == "llm_failed"
        assert "resolved_params" not in out
        assert out["_tool_selection"]["selector_invocation_attempts"] == 2
        assert out["_tool_selection"]["selector_reported_total_tokens"] == 0
        assert out["_tool_selection"]["selector_usage_complete"] is False

    def test_llm_exception_with_multiple_candidates_requires_clarification(self):
        fake = _FakeLLM([RuntimeError("connection refused")])
        with patch.object(ts, "llm", fake):
            out = tool_selector_node(_state([
                {"name": "report.generate", "score": 0.7},
                {"name": "web.search", "score": 0.68},
            ]))
        assert out["selection_blocked"] is True
        assert out["_tool_selection"]["source"] == "clarify"
        assert out["_tool_selection"]["next_action"] == "clarify"

    def test_candidates_truncated_to_max(self):
        """候选超过 MAX_FC_CANDIDATES(3) 截断——防 prompt 膨胀"""
        fake = _FakeLLM([AIMessage(content="", tool_calls=[
            _tc("rag__search", {"question": "q"})])])
        cands = [{"name": c, "score": 0.6} for c in
                 ("report.generate", "rag.search", "web.search", "web.crawl", "data.export")]
        with patch.object(ts, "llm", fake):
            tool_selector_node(_state(cands))
        assert len(fake.bound_tools) == 3


class TestEvents:
    """events 层：FC 介入时发 log 事件，直通不发（避免每条 direct 查询多噪音）"""

    def _build(self, sel):
        from backend.orchestration.graph.events import _build_tool_selector_events
        return list(_build_tool_selector_events({"_tool_selection": sel}))

    def test_fc_emits_info_event(self):
        evts = self._build({"source": "fc", "capability": "report.generate",
                            "candidates": ["report.generate", "rag.search"],
                            "params": {"report_type": "daily_sales"},
                            "attempts": 1, "elapsed_ms": 800})
        assert len(evts) == 1
        assert evts[0]["data"]["level"] == "info"
        assert evts[0]["data"]["node"] == "tool_selector"
        # 2026-10-01 用户面去内部键：message 下发业务标签，capability
        # 本体只在 payload 保留（trace/审计口径不变）
        assert "报告生成" in evts[0]["data"]["message"]
        assert "report.generate" not in evts[0]["data"]["message"]
        assert evts[0]["data"]["payload"]["capability"] == "报告生成"

    def test_no_match_emits_warn_event(self):
        evts = self._build({"source": "no_match", "candidates": ["report.generate"]})
        assert len(evts) == 1
        assert evts[0]["data"]["level"] == "warn"

    def test_passthrough_emits_nothing(self):
        assert self._build({"source": "passthrough", "reason": "fast_path"}) == []
        assert self._build({}) == []


class TestDedicatedModel:
    """TOOL_SELECTOR_MODEL 专用轻量模型：配置时优先，空/失败回退全局。"""

    def test_dedicated_model_used_when_configured(self, monkeypatch):
        monkeypatch.setattr(ts, "TOOL_SELECTOR_MODEL", "deepseek-v4-flash")
        dedicated = _FakeLLM([AIMessage(content="", tool_calls=[
            _tc("report__generate", {"report_type": "daily_sales"})])])
        global_llm = _FakeLLM()
        monkeypatch.setattr(
            ts, "bind_tools_for_model",
            lambda name, tools: dedicated.bind_tools(tools))
        with patch.object(ts, "llm", global_llm):
            out = tool_selector_node(_state([{"name": "report.generate", "score": 0.7}]))
        assert dedicated.bound_calls == 1
        assert global_llm.bound_calls == 0
        assert out["resolved_params"] == {"report_type": "daily_sales"}

    def test_fallback_to_global_when_dedicated_unavailable(self, monkeypatch):
        """专用模型未注册/构建失败（bind_tools_for_model 返回 None）→ 走全局"""
        monkeypatch.setattr(ts, "TOOL_SELECTOR_MODEL", "ghost-model")
        monkeypatch.setattr(ts, "bind_tools_for_model", lambda name, tools: None)
        global_llm = _FakeLLM([AIMessage(content="", tool_calls=[
            _tc("report__generate", {"report_type": "daily_sales"})])])
        with patch.object(ts, "llm", global_llm):
            out = tool_selector_node(_state([{"name": "report.generate", "score": 0.7}]))
        assert global_llm.bound_calls == 1
        assert out["resolved_params"] == {"report_type": "daily_sales"}


class TestTextToolCallFallback:
    """文本兜底：模型把工具调用写成 JSON 文本而非 tool_calls 结构（评测实测）。"""

    def test_json_fence_recovered(self):
        cap_args = ts._parse_text_tool_call(
            '```json\n{"tool": "web__crawl", "parameters": {"url": "https://x.com"}}\n```',
            {"web__crawl": "web.crawl"})
        assert cap_args == ("web.crawl", {"url": "https://x.com"})

    def test_name_arguments_variant(self):
        cap_args = ts._parse_text_tool_call(
            '{"name": "report__generate", "arguments": {"report_type": "daily_sales"}}',
            {"report__generate": "report.generate"})
        assert cap_args == ("report.generate", {"report_type": "daily_sales"})

    def test_unknown_tool_rejected(self):
        assert ts._parse_text_tool_call(
            '{"tool": "email__send", "parameters": {}}',
            {"report__generate": "report.generate"}) is None

    def test_plain_text_rejected(self):
        assert ts._parse_text_tool_call("无匹配工具", {"report__generate": "report.generate"}) is None
        assert ts._parse_text_tool_call("", {}) is None

    def test_end_to_end_recovery(self):
        """no_match 场景 + JSON 文本 → 兜底解析后按 fc 处理"""
        fake = _FakeLLM([AIMessage(
            content='{"tool": "report__generate", "parameters": {"report_type": "daily_sales"}}')])
        with patch.object(ts, "llm", fake):
            out = tool_selector_node(_state([{"name": "report.generate", "score": 0.7}]))
        assert out["_tool_selection"]["source"] == "fc"
        assert out["resolved_params"] == {"report_type": "daily_sales"}


class TestMetricsRecording:
    def _recorder(self, monkeypatch):
        calls = []
        monkeypatch.setattr(ts, "_record",
                            lambda source, reason="", capability="", t0=None:
                            calls.append((source, reason, capability)))
        return calls

    def test_fc_success_records_capability(self, monkeypatch):
        calls = self._recorder(monkeypatch)
        fake = _FakeLLM([AIMessage(content="", tool_calls=[
            _tc("report__generate", {"report_type": "daily_sales"})])])
        with patch.object(ts, "llm", fake):
            tool_selector_node(_state([{"name": "report.generate", "score": 0.7}]))
        assert ("fc", "ok", "report.generate") in calls

    def test_passthrough_reasons_recorded(self, monkeypatch):
        calls = self._recorder(monkeypatch)
        fake = _FakeLLM()
        with patch.object(ts, "llm", fake):
            tool_selector_node(_valid_fast_path_state())
        assert ("passthrough", "validated_hierarchical_fast_path", "sql.query") in calls

    def test_no_match_recorded(self, monkeypatch):
        calls = self._recorder(monkeypatch)
        fake = _FakeLLM([AIMessage(content="无匹配工具")])
        with patch.object(ts, "llm", fake):
            tool_selector_node(_state([{"name": "report.generate", "score": 0.7}]))
        assert ("no_match", "model_declined", "") in calls


class TestTraceObservability:
    """trace 全链路：LLM span + metadata 决策快照（所有路径都写）。"""

    def _fake_trace(self, monkeypatch):
        """替换 trace_collector 为记录桩，返回 (记录列表, 桩)。"""
        import backend.observability.tracer as tracer_mod

        spans = []
        metadata = {}
        trace_inst = type("T", (), {"metadata": metadata})()

        # 真实 API: start_span/end_span 是 trace_collector 的方法，
        # current() 返回的 trace 对象携带 metadata（cs_prefilter 模式）
        class _FakeCollector:
            def current(self):
                return trace_inst

            def start_span(self, span_id, **kw):
                spans.append(("start", span_id, kw))
                return span_id

            def end_span(self, span, **kw):
                spans.append(("end", span, kw))

        # _write_trace_metadata 与 _select_via_fc 内部 import trace_collector，
        # patch 源模块属性（函数内 import 每次执行都会重新取）
        monkeypatch.setattr(tracer_mod, "trace_collector", _FakeCollector())
        return spans, metadata

    def test_metadata_written_on_fc(self, monkeypatch):
        spans, metadata = self._fake_trace(monkeypatch)
        fake = _FakeLLM([AIMessage(content="", tool_calls=[
            _tc("report__generate", {"report_type": "daily_sales"})])])
        with patch.object(ts, "llm", fake):
            out = tool_selector_node(_state([{"name": "report.generate", "score": 0.7}]))
        snap = metadata["tool_selection"]
        assert snap["source"] == "fc"
        assert snap["capability"] == "report.generate"
        assert snap["model"]  # 模型名已标注
        assert snap["selector_invocation_attempts"] == 1
        assert snap["selector_reported_total_tokens"] == 0
        assert snap["selector_usage_complete"] is False
        # LLM span: 开始 + 结束，挂在 tool_selector 下
        kinds = [s[0] for s in spans]
        assert kinds == ["start", "end"]
        assert spans[0][1] == "tool_selector_llm"
        assert spans[0][2]["parent_id"] == "tool_selector"
        end_kw = spans[1][2]
        assert end_kw["status"] == "success"
        assert end_kw["output"]["capability"] == "report.generate"

    def test_metadata_written_on_passthrough(self, monkeypatch):
        """直通路径（fast_path）也写 metadata——排查需要知道直通原因"""
        spans, metadata = self._fake_trace(monkeypatch)
        fake = _FakeLLM()
        with patch.object(ts, "llm", fake):
            out = tool_selector_node(_valid_fast_path_state())
        assert metadata["tool_selection"]["source"] == "passthrough"
        assert metadata["tool_selection"]["reason"] == "validated_hierarchical_fast_path"
        assert metadata["tool_selection"]["capability"] == "sql.query"
        routing = metadata["routing_decision"]
        assert routing["selection_mode"] == "fast_path"
        assert routing["selection_block_reason"] == ""
        assert routing["block_reason"] == ""
        assert routing["selected_tool"] == "sql.query"
        assert routing["final_destination"] == "skill_executor"
        assert routing["route_policy_version"] == "routing-p0-2"

    def test_llm_failure_span_marked_failed(self, monkeypatch):
        spans, metadata = self._fake_trace(monkeypatch)
        fake = _FakeLLM([RuntimeError("boom")])
        with patch.object(ts, "llm", fake):
            tool_selector_node(_state([{"name": "report.generate", "score": 0.7}]))
        end_kw = spans[1][2]
        assert end_kw["status"] == "failed"

    def test_no_trace_context_is_silent(self, monkeypatch):
        """无 trace 上下文（单测/后台任务）→ 不崩、决策照常返回"""
        import backend.observability.tracer as tracer_mod

        class _NoneCollector:
            def current(self):
                return None

        monkeypatch.setattr(tracer_mod, "trace_collector", _NoneCollector())
        fake = _FakeLLM()
        with patch.object(ts, "llm", fake):
            out = tool_selector_node(_valid_fast_path_state())
        assert out["_tool_selection"]["reason"] == "validated_hierarchical_fast_path"


class TestActiveModelName:
    def test_get_active_model_name_returns_configured(self, monkeypatch):
        from backend.infra.llm.proxy import get_active_model_name
        # 无请求覆盖时返回全局默认（.env/默认值为 MiniMax-M3 或 qwen3.7-plus）
        name = get_active_model_name()
        assert isinstance(name, str) and name


# ==================== selector 预算闸（P1 阶段 2，2026-09-22） ====================

class TestSelectorBudget:
    # span input 与 _fc_decide 都会解析 selector 模型名；patch 掉避免
    # get_active_model_name() 在测试环境真实构建 LLM 客户端
    @pytest.fixture(autouse=True)
    def _fake_selector_model(self, monkeypatch):
        monkeypatch.setattr(ts, "_configured_tool_selector_model", lambda: "fake-selector")

    def test_selector_budget_exhausted_blocks_execution(self):
        """selector 预算耗尽：单候选也必须澄清阻断。"""
        from backend.core.tool_runtime.deadline import RequestDeadline

        dl = RequestDeadline(total_budget_ms=30_000, workflow_budget_ms=25_000)
        dl._mono_started -= 11.0  # 已耗时 11s > selector 预算 10.5s
        st = _state([{"name": "report.generate", "score": 0.7}])
        # 直接 patch 返回对象：dict 通道会触发 from_dict 时钟重校准（checkpoint 语义）
        with patch.object(ts, "_deadline_from_state", lambda _s: dl):
            out = tool_selector_node(st)
        assert out["_tool_selection"]["source"] == "clarify"
        assert out["_tool_selection"]["reason"] == "selector_budget_exhausted"
        assert out["selection_blocked"] is True

    def test_selector_budget_exhausted_multi_candidates_clarify(self):
        """selector 预算耗尽 + 多候选：走澄清阻断（同 LLM 失败语义）。"""
        from backend.core.tool_runtime.deadline import RequestDeadline

        dl = RequestDeadline(total_budget_ms=30_000, workflow_budget_ms=25_000)
        dl._mono_started -= 11.0
        st = _state([{"name": "report.generate", "score": 0.7},
                     {"name": "rag.search", "score": 0.65}])
        with patch.object(ts, "_deadline_from_state", lambda _s: dl):
            out = tool_selector_node(st)
        assert out["selection_blocked"] is True
        assert out["_tool_selection"]["reason"] == "selector_budget_exhausted"

    def test_selector_budget_caps_llm_timeout(self):
        """角色策略超时（如 15s）不得突破 selector 剩余预算。"""
        from backend.core.tool_runtime.deadline import RequestDeadline

        dl = RequestDeadline(total_budget_ms=30_000, workflow_budget_ms=25_000)
        dl._mono_started -= 9.0  # selector 剩余 ≈ 1.5s
        st = _state([{"name": "report.generate", "score": 0.7}])
        fake = _FakeLLM([AIMessage(content="", tool_calls=[
            _tc("report__generate", {"report_type": "daily_sales"})])])
        with patch.object(ts, "_deadline_from_state", lambda _s: dl), \
             patch.object(ts, "llm", fake), \
             patch.object(ts, "_selector_timeout", lambda: 15):
            out = tool_selector_node(st)
        # 不抛超时异常且成功选择（safe_call_with_timeout 用被压缩后的超时）
        assert out["_tool_selection"]["source"] == "fc"
