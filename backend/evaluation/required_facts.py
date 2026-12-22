"""RAG 答案必需事实覆盖检查。"""
from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any


_FACT_BOUNDARY = re.compile(r"[；;。！？!?]+")


def normalize_fact_text(text: str) -> str:
    """统一空白和常见标点，供确定性的逐字匹配使用。"""
    normalized = text.lower().strip()
    normalized = re.sub(r"\s+", "", normalized)
    normalized = normalized.replace("，", ",").replace("。", ".").replace("：", ":")
    normalized = normalized.replace("（", "(").replace("）", ")")
    normalized = re.sub(
        r"第([一二三四])季度",
        lambda match: {"一": "1", "二": "2", "三": "3", "四": "4"}.get(
            match.group(1), match.group(1),
        ),
        normalized,
    )
    return normalized.replace("亿元", "亿").replace("万元", "万")


def split_required_facts(required_facts: list[str]) -> list[str]:
    """把一条里用句号或分号合写的独立事实拆开。"""
    atoms: list[str] = []
    seen: set[str] = set()
    for fact in required_facts:
        if not isinstance(fact, str):
            continue
        for part in _FACT_BOUNDARY.split(fact):
            atom = part.strip()
            normalized = normalize_fact_text(atom)
            if atom and normalized not in seen:
                atoms.append(atom)
                seen.add(normalized)
    return atoms


def evaluate_required_fact_coverage(
    question: str,
    required_facts: list[str],
    actual_answer: str,
    *,
    judge: Callable[[str, list[str], str], Any] | None = None,
) -> dict[str, Any]:
    """逐条核验答案覆盖；仅主题相似不算事实成立。"""
    from backend.evaluation.judge import judge_required_facts

    facts = split_required_facts(required_facts)
    answer = actual_answer or ""
    answer_normalized = normalize_fact_text(answer)
    covered: set[int] = {
        index for index, fact in enumerate(facts)
        if normalize_fact_text(fact) in answer_normalized
    }
    unresolved = [index for index in range(len(facts)) if index not in covered]
    judgment_metadata: dict[str, Any] = {}

    if unresolved and answer.strip():
        judge_fn = judge if judge is not None else judge_required_facts
        unresolved_facts = [facts[index] for index in unresolved]
        judgment = judge_fn(question, unresolved_facts, answer)
        confidence = getattr(judgment, "confidence", "medium")
        if confidence not in {"high", "medium"}:
            raise RuntimeError("Required fact judge confidence is insufficient")
        decisions = getattr(judgment, "decisions", None)
        if not isinstance(decisions, list) or len(decisions) != len(unresolved):
            raise ValueError("Required fact judge returned an incomplete result")

        decision_by_index: dict[int, bool] = {}
        for decision in decisions:
            index = getattr(decision, "index", None)
            is_covered = getattr(decision, "covered", None)
            if type(index) is not int or type(is_covered) is not bool or index in decision_by_index:
                raise ValueError("Required fact judge returned invalid decisions")
            decision_by_index[index] = is_covered
        if sorted(decision_by_index) != list(range(len(unresolved))):
            raise ValueError("Required fact judge did not decide every unresolved fact")

        covered.update(
            unresolved[position]
            for position, is_covered in decision_by_index.items()
            if is_covered
        )
        judgment_metadata = {
            "confidence": confidence,
            "prompt_version": getattr(judgment, "prompt_version", None),
            "prompt_source": getattr(judgment, "prompt_source", ""),
            "prompt_hash": getattr(judgment, "prompt_hash", ""),
        }

    missing = [fact for index, fact in enumerate(facts) if index not in covered]
    total = len(facts)
    return {
        "status": "verified",
        "coverage": round(len(covered) / total, 4) if total else 1.0,
        "covered_count": len(covered),
        "fact_count": total,
        "missing_facts": missing,
        "method": "literal_and_llm_judge" if judgment_metadata else "literal",
        **judgment_metadata,
    }


def required_facts_gate_passes(check: dict[str, Any] | None) -> bool:
    """所有原子事实已核验覆盖才通过；裁判不可用时由 Runner 记为执行错误。"""
    if not isinstance(check, dict) or check.get("status") != "verified":
        return False
    coverage = check.get("coverage")
    return type(coverage) in (int, float) and coverage == 1.0
