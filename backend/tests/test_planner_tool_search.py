"""Planner 大工具目录按授权 Router Top-K 延迟加载完整 Schema。"""

from backend.agents.planner import planner


def test_schema_candidates_are_authorized_deduplicated_and_top_k():
    visible = tuple(f"cap_{index}" for index in range(25))
    router_candidates = [
        {"name": "cap_24"},
        {"name": "secret.capability"},
        {"name": "cap_23"},
        {"name": "cap_22"},
        {"name": "cap_24"},
    ]

    selected = planner._schema_candidate_names(
        visible, router_candidates, top_k=2,
    )

    assert selected == ("cap_24", "cap_23")


def test_large_catalog_loads_full_schema_only_for_top_k(monkeypatch):
    visible = tuple(f"cap_{index}" for index in range(24))
    schemas = {
        name: {
            "description": f"{name} 的短描述",
            "params": {"query": {"type": "string", "required": True}},
            "示例": {"query": "示例"},
        }
        for name in visible
    }
    monkeypatch.setattr(
        planner.tool_registry, "get_schema", lambda name: schemas.get(name),
    )

    rendered = planner._format_capabilities_schema(
        visible, schema_candidates=("cap_23", "cap_22"),
    )

    assert rendered.count("参数:") == 2
    assert rendered.count("示例:") == 2
    assert "### cap_23" in rendered
    assert "### cap_22" in rendered
    assert "### cap_0" not in rendered
    assert "- cap_0: cap_0 的短描述" in rendered


def test_catalog_at_threshold_keeps_existing_full_schema_behavior():
    visible = tuple(f"cap_{index}" for index in range(20))
    assert planner._schema_candidate_names(
        visible, [], top_k=3,
    ) == visible


def test_deferred_schema_shows_one_bounded_sentence_only():
    description = "用途说明" + "补充信息" * 10 + "。第二句不应提前进入提示词。"

    summary = planner._deferred_schema_summary(description)

    assert len(summary) <= planner._DEFERRED_SCHEMA_SUMMARY_MAX_CHARS
    assert "第二句" not in summary
    assert summary.endswith("…")


def test_context_schema_keeps_plan_tools_and_authorized_router_top_k(monkeypatch):
    from backend import config

    visible = tuple(f"cap_{index}" for index in range(24))
    schemas = {
        name: {
            "description": f"{name} 的短描述",
            "params": {"query": {"type": "string", "required": True}},
        }
        for name in visible
    }
    monkeypatch.setattr(config, "TOOL_SELECTOR_MAX_CANDIDATES", 2)
    monkeypatch.setattr(
        planner.tool_registry, "get_schema", lambda name: schemas.get(name),
    )

    rendered = planner._format_capabilities_schema_for_context(
        visible,
        [
            {"name": "cap_23"},
            {"name": "not_authorized"},
            {"name": "cap_22"},
            {"name": "cap_21"},
        ],
        plan={"nodes": {
            "1": {"capability": "cap_20"},
            "2": {"capability": "cap_19"},
            "3": {"capability": "not_authorized"},
        }},
    )

    assert rendered.count("参数:") == 4
    assert all(f"### cap_{index}" in rendered for index in (19, 20, 22, 23))
    assert "### cap_21" not in rendered
    assert "- cap_0: cap_0 的短描述" in rendered


def test_plan_revision_uses_bounded_schema_and_current_authorized_plan(
    monkeypatch,
):
    from types import SimpleNamespace

    from backend import config
    from backend.orchestration.discovery import plan_revision
    from backend.orchestration.router import manifest

    visible = tuple(f"cap_{index}" for index in range(24))
    schemas = {
        name: {
            "description": f"{name} 的短描述",
            "params": {"query": {"type": "string", "required": True}},
        }
        for name in visible
    }
    monkeypatch.setattr(config, "TOOL_SELECTOR_MAX_CANDIDATES", 2)
    monkeypatch.setattr(
        manifest,
        "effective_manifest",
        lambda: SimpleNamespace(planner_visible_capability_names=visible),
    )
    monkeypatch.setattr(
        planner.tool_registry, "get_schema", lambda name: schemas.get(name),
    )

    rendered = plan_revision._capabilities_schema_text(
        set(visible),
        plan={"nodes": {"1": {"capability": "cap_20"}}},
        route_decision={
            "candidates": [{"name": "cap_23"}, {"name": "cap_22"}],
        },
    )

    assert rendered.count("参数:") == 3
    assert "### cap_20" in rendered
    assert "### cap_22" in rendered
    assert "### cap_23" in rendered
    assert "### cap_0" not in rendered
