"""MCP 不可信内容规则在活跃 Prompt 模板外仍由代码强制注入。"""
from types import SimpleNamespace

from backend.security.mcp_prompt_policy import (
    MCP_UNTRUSTED_DATA_POLICY,
    MCP_UNTRUSTED_DATA_POLICY_KEY,
    MCP_UNTRUSTED_DATA_POLICY_VERSION,
    append_mcp_untrusted_data_policy,
)


def test_policy_is_appended_after_active_prompt_and_is_idempotent(monkeypatch):
    from backend.observability import prompt_trace

    recorded = []
    monkeypatch.setattr(
        prompt_trace,
        "record_prompt_version",
        lambda *args: recorded.append(args),
    )

    rendered = append_mcp_untrusted_data_policy("ACTIVE_DATABASE_PROMPT")

    assert rendered.startswith("ACTIVE_DATABASE_PROMPT\n\n")
    assert rendered.endswith(MCP_UNTRUSTED_DATA_POLICY)
    assert append_mcp_untrusted_data_policy(rendered) == rendered
    assert recorded == [(
        MCP_UNTRUSTED_DATA_POLICY_KEY,
        MCP_UNTRUSTED_DATA_POLICY_VERSION,
        "code",
    )] * 2


def test_prompt_consumers_append_boundary_after_database_template(monkeypatch):
    import backend.prompts.service as prompt_service_module

    monkeypatch.setattr(
        prompt_service_module.prompt_service,
        "render_sync",
        lambda key, **_kwargs: SimpleNamespace(text=f"ACTIVE::{key}"),
    )

    from backend.agents.planner import critique, planner
    from backend.agents.reporter import reporter
    from backend.orchestration.discovery import plan_revision
    from backend.orchestration.graph import tool_selector

    prompts = [
        planner._render_planner_system_prompt(
            schema_overview="schema",
            capabilities_schema="mcp tool schema",
            output_example="{}",
            cap_example="mcp.tool",
        ),
        critique._render_critique_system_prompt("mcp tool schema"),
        plan_revision._render_plan_revision_system_prompt("mcp tool schema"),
        reporter._render_reporter_system_prompt(),
        tool_selector._selector_system_prompt(),
    ]

    assert len(prompts) == 5
    for prompt in prompts:
        assert prompt.startswith("ACTIVE::")
        assert prompt.endswith(MCP_UNTRUSTED_DATA_POLICY)


def test_router_puts_code_boundary_in_system_role(monkeypatch):
    import backend.infra.llm as llm_module
    import backend.infra.timeout as timeout_module
    import backend.orchestration.router.llm_router as router_module
    import backend.prompts.service as prompt_service_module

    class Bound:
        messages = None

        def invoke(self, input=None, **_kwargs):
            self.messages = input
            return SimpleNamespace(content=(
                '{"candidate":"mcp.knowledge.search","reason":"匹配"}'
            ))

    class FakeLLM:
        bound = Bound()

        def bind(self, **_kwargs):
            return self.bound

    fake_llm = FakeLLM()
    monkeypatch.setattr(llm_module, "llm", fake_llm)
    monkeypatch.setattr(
        timeout_module,
        "safe_call_with_timeout",
        lambda fn, **kwargs: fn(kwargs.get("input")),
    )
    monkeypatch.setattr(
        prompt_service_module.prompt_service,
        "render_sync",
        lambda *_args, **_kwargs: SimpleNamespace(text="旧版提示模板"),
    )
    monkeypatch.setattr(
        router_module.LLMRouter,
        "_legal_candidates",
        staticmethod(lambda _domain, _candidates: ["mcp.knowledge.search"]),
    )

    decision = router_module.LLMRouter(timeout=1).route(
        "查询知识", domain="knowledge",
        allowed_candidates=["mcp.knowledge.search"],
    )

    assert decision.route_mode == "llm_selection"
    assert fake_llm.bound.messages[0]["role"] == "system"
    assert MCP_UNTRUSTED_DATA_POLICY in fake_llm.bound.messages[0]["content"]
    assert fake_llm.bound.messages[1]["role"] == "user"
    assert "mcp.knowledge.search" in fake_llm.bound.messages[1]["content"]
