"""旅游域评测与交互优化回归测试。"""
from __future__ import annotations

from datetime import date

from backend.travel.models.brief import TravelBrief
from backend.travel.models.itinerary import Itinerary
from backend.travel.reporter import _render_itinerary
from backend.travel.services.clarification_service import (
    build_clarification_plan,
    render_template,
)


def test_clarification_template_includes_known_destination():
    """已知目的地进入天数/出发日期追问时，渲染文稿应回显已确认目的地。"""
    plan = build_clarification_plan(
        TravelBrief(destination="北京", days=2),
        "我想去北京玩2天",
    )
    assert plan is not None
    assert plan.ask_slots == ["start_date"]
    text = render_template(plan)
    assert text.startswith("为了把行程排准，还需要确认：")
    assert "北京" in text


def test_reporter_filters_avoid_terms_from_knowledge_refs():
    """用户明确避开的景点，不应再作为知识库参考摘录出现在行程报告末尾。"""
    brief = TravelBrief(
        destination="厦门",
        days=2,
        start_date=date(2026, 12, 5),
        avoid=["鼓浪屿"],
    )
    itinerary = Itinerary(brief=brief, days=[], status="ready")
    state = {
        "knowledge_refs": [
            "中山路始建于1925年，连接了万石山和鼓浪屿两个重要景区",
            "南普陀寺紧邻厦门大学，香火鼎盛且免费领香",
        ],
    }
    rendered = _render_itinerary(state, itinerary)
    assert "## 知识库参考" in rendered
    assert "南普陀寺" in rendered
    assert "鼓浪屿" not in rendered


def test_travel_runner_offline_isolation_and_restore(monkeypatch):
    """离线评测模式应临时切为 seed 且关闭外网开关，跑完必须精确恢复配置。"""
    from backend.config import map as map_config
    from backend.config import travel as travel_config
    from backend.evaluation.models import EvalResult, TestCase
    from backend.evaluation.runners import travel as travel_runner

    monkeypatch.setattr(travel_config, "TRAVEL_POI_SOURCE", "live")
    monkeypatch.setattr(travel_config, "TRAVEL_LLM_REPORTER_ENABLED", True)
    monkeypatch.setattr(map_config, "TENCENT_LBS_ENABLED", True)
    monkeypatch.setattr(map_config, "AMAP_ENABLED", True)

    observed: dict = {}

    def _fake_run_case(case: TestCase) -> EvalResult:
        observed["poi_source"] = travel_config.TRAVEL_POI_SOURCE
        observed["llm_reporter"] = travel_config.TRAVEL_LLM_REPORTER_ENABLED
        observed["lbs_enabled"] = map_config.TENCENT_LBS_ENABLED
        observed["amap_enabled"] = map_config.AMAP_ENABLED
        return EvalResult(case_id=case.id, module="travel", status="pass", expected={}, actual={})

    monkeypatch.setattr(travel_runner, "_run_case", _fake_run_case)
    case = TestCase(id="T-OFF-1", question="福州1天", module="travel", expected={})
    res = travel_runner._run_travel([case], live=False)

    assert len(res) == 1 and res[0].status == "pass"
    assert observed == {
        "poi_source": "seed",
        "llm_reporter": False,
        "lbs_enabled": False,
        "amap_enabled": False,
    }
    # 恢复验证
    assert travel_config.TRAVEL_POI_SOURCE == "live"
    assert travel_config.TRAVEL_LLM_REPORTER_ENABLED is True
    assert map_config.TENCENT_LBS_ENABLED is True
    assert map_config.AMAP_ENABLED is True
