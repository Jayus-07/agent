"""RAG 必需事实覆盖回归：完整、同义表达和明确遗漏。"""
from types import SimpleNamespace

import pytest

from backend.evaluation.judge import RequiredFactDecision, RequiredFactsJudgment
from backend.evaluation.required_facts import (
    evaluate_required_fact_coverage,
    required_facts_gate_passes,
)


def _judgment(*covered: bool) -> RequiredFactsJudgment:
    return RequiredFactsJudgment(
        decisions=[
            RequiredFactDecision(index=index, covered=value)
            for index, value in enumerate(covered)
        ],
        confidence="high",
        prompt_version=3,
        prompt_hash="test-prompt-hash",
    )


def test_complete_required_fact_is_covered_by_exact_wording():
    fact = "第三方服务商有自己的转款方式和收款频率，应向服务商确认"
    result = evaluate_required_fact_coverage(
        "如何确认第三方支付的收款时间？",
        [fact],
        "第三方服务商有自己的转款方式和收款频率，应向服务商确认。",
        judge=lambda *_: pytest.fail("逐字命中时不应调用模型裁判"),
    )

    assert result["coverage"] == 1.0
    assert result["missing_facts"] == []


def test_synonymous_complete_answer_uses_meaning_judgment_not_fixed_phrases():
    fact = "第三方服务商有自己的转款方式和收款频率，应向服务商确认"
    answer = "其他支付服务商各自决定结算节奏，商家要直接询问服务商到账周期。"
    received: list[tuple[str, list[str], str]] = []

    def judge(question: str, facts: list[str], actual_answer: str):
        received.append((question, facts, actual_answer))
        return _judgment(True)

    result = evaluate_required_fact_coverage(
        "如何确认第三方支付的收款时间？",
        [fact],
        answer,
        judge=judge,
    )

    assert result["coverage"] == 1.0
    assert result["missing_facts"] == []
    assert received == [("如何确认第三方支付的收款时间？", [fact], answer)]
    assert result["method"] == "literal_and_llm_judge"


def test_missing_second_clause_fails_even_when_first_clause_is_present():
    composite_fact = (
        "第三方支付网关付款的交易款项信息不会显示在 Shopify 后台；"
        "第三方服务商有自己的转款方式和收款频率，应向服务商确认"
    )
    missing_clause = "第三方服务商有自己的转款方式和收款频率，应向服务商确认"
    result = evaluate_required_fact_coverage(
        "商家分别如何收到 Shopify Payments 和第三方支付网关的款项？",
        [composite_fact],
        "第三方支付网关付款的交易款项信息不会显示在 Shopify 后台。",
        judge=lambda question, facts, answer: _judgment(False),
    )

    assert result["coverage"] == 0.5
    assert result["missing_facts"] == [missing_clause]
    other_quality_checks_pass = 0.5954 >= 0.5 and 0.8571 >= 0.8
    assert other_quality_checks_pass
    assert not (other_quality_checks_pass and required_facts_gate_passes(result))


def test_required_fact_judge_records_prompt_version_and_rejects_incomplete_decisions(monkeypatch):
    from backend.evaluation import judge as judge_module
    from backend.prompts.service import prompt_service

    captured: dict[str, str] = {}

    def render_sync(key: str, **variables: str):
        captured["key"] = key
        captured["input_json"] = variables["input_json"]
        return SimpleNamespace(
            text="评测 Prompt",
            version=3,
            source="snapshot",
            template_hash="sha256-test",
        )

    monkeypatch.setattr(prompt_service, "render_sync", render_sync)
    monkeypatch.setattr(
        judge_module,
        "_get_llm_response",
        lambda _prompt: '{"decisions":[{"index":0,"covered":true}],"confidence":"high"}',
    )

    result = judge_module.judge_required_facts("question", ["fact"], "answer")

    assert result.decisions == [RequiredFactDecision(index=0, covered=True)]
    assert result.prompt_version == 3
    assert result.prompt_source == "snapshot"
    assert result.prompt_hash == "sha256-test"
    assert captured["key"] == "evaluation.rag.required_facts"
    assert '"model_answer": "answer"' in captured["input_json"]

    monkeypatch.setattr(
        judge_module,
        "_get_llm_response",
        lambda _prompt: '{"decisions":[],"confidence":"high"}',
    )
    with pytest.raises(ValueError, match="every fact exactly once"):
        judge_module.judge_required_facts("question", ["fact"], "answer")
