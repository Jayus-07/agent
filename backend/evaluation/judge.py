"""LLM-as-Judge 评分器 — 用 LLM 对端到端答案进行 4 维质量评分。

可移植性：此文件不硬编码任何特定 LLM 实现。默认走 eval_gen 角色的
治理化调用链（bind_llm_for_role，B1-B 起不消耗 main 生产模型配额）。
异常时返回 total=0.0（明确失败），而非 3.0（会误判为通过）。
"""

from pydantic import BaseModel, Field, model_validator


def _record_judge_tokens(resp) -> None:
    """judge 链路 token 计量对齐：计入 evaluator 侧统计（失败不影响评分）。

    judge 走 backend.infra.llm 项目 LLM（独立于 generation.py 的 SUT 生成链路），
    此前其 token 用量未进任何统计（token_summary.evaluator.judge 恒为 0）。
    """
    try:
        usage = getattr(resp, "usage_metadata", None) or {}
        if not usage:
            usage = (getattr(resp, "response_metadata", None) or {}).get("token_usage") or {}
        if usage:
            from backend.evaluation.generation import add_evaluator_tokens

            add_evaluator_tokens(
                int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0),
                int(usage.get("output_tokens") or usage.get("completion_tokens") or 0),
            )
    except Exception:
        pass


def _get_llm_response(prompt: str) -> str:
    """获取 LLM 回复：eval_gen 角色治理链（B1-B，2026-10-12）。

    此前走 ``get_llm()`` 裸实例（main 生产模型，绕过预算预占/限流/用量
    入账，第四阶段审计 P0-2）：judge 评分既消耗生产主模型配额又不进
    llm_usage。改走 ``bind_llm_for_role("eval_gen")``——_BoundLLMProxy
    治理链生效（发起前预算预占、真实用量结算入 llm_usage，role=eval_gen
    归属）；eval_gen 未绑定模型时抛 RuntimeError，由 ``judge_answer``
    既有 catch-all 转 total=0.0 明确失败（行为契约不变）。
    """
    try:
        from backend.infra.llm.proxy import bind_llm_for_role
        llm = bind_llm_for_role("eval_gen")
        resp = llm.invoke(prompt)
        _record_judge_tokens(resp)
        return resp.content if hasattr(resp, "content") else str(resp)
    except ImportError:
        raise RuntimeError(
            "LLM not available. Ensure backend.infra.llm.get_llm() is importable."
        )


class JudgeResult(BaseModel):
    """LLM 裁判的评分结果。"""
    scores: dict[str, int] = Field(description="4维评分: completeness/faithfulness/conciseness/citation_quality")
    total: float = Field(ge=0.0, le=5.0, description="加权综合分 (0.0=评估失败)")
    reasoning: str = Field(description="评分理由")
    confidence: str = Field(default="medium", description="裁判置信度: low/medium/high")

    @model_validator(mode="after")
    def validate_scores_range(self):
        """校验每个评分维度必须在 1-5 范围内。"""
        for key, value in self.scores.items():
            if not (1 <= value <= 5):
                raise ValueError(f"Score out of range [1,5]: {key}={value}")
        return self


class RequiredFactDecision(BaseModel):
    """一条必需事实是否被答案表达。"""

    index: int = Field(ge=0)
    covered: bool


class RequiredFactsJudgment(BaseModel):
    """必需事实核验结果及所用 Prompt 版本。"""

    decisions: list[RequiredFactDecision]
    confidence: str = "medium"
    prompt_version: int | None = None
    prompt_source: str = ""
    prompt_hash: str = ""


# JUDGE_SYSTEM_PROMPT 是文档/参考常量，定义 4 维评分标准和加权公式。
# 注意：此常量不直接发送给 LLM。由于 ChatOllama 不支持 system 消息角色，
# 评分维度以 inline 方式嵌入在 build_judge_prompt() 的 user prompt 中。
# 保留此常量便于维护者理解评分框架，修改评分维度时需同步更新 build_judge_prompt()。
JUDGE_SYSTEM_PROMPT = """你是一个严格但公正的评估裁判。你的任务是评估 AI 助手对用户问题的回答质量。

请从以下 4 个维度评分（每个维度 1-5 分）：

1. **完整性** (completeness): 是否回答了问题的所有部分？遗漏了关键信息吗？
2. **忠实性** (faithfulness): 所有数字、事实是否能追溯到数据源？有没有编造或幻觉？
3. **简洁性** (conciseness): 有没有冗余、重复或无关内容？表述是否精炼？
4. **引用质量** (citation_quality): 引用标注是否准确、充分？文档来源是否正确？

评分标准：
- 5: 优秀，无明显缺陷
- 4: 良好，有微小瑕疵
- 3: 及格，有可改进的空间
- 2: 较差，有明显错误或遗漏
- 1: 很差，基本不可用

综合分 = 完整性×0.35 + 忠实性×0.30 + 简洁性×0.15 + 引用质量×0.20

请输出以下格式的 JSON：
{
  "scores": {"completeness": 4, "faithfulness": 5, "conciseness": 3, "citation_quality": 4},
  "total": 4.15,
  "reasoning": "各维度评分说明...",
  "confidence": "medium"
}
"""


def build_judge_prompt(question: str, rubric: dict[str, str], actual_answer: str) -> str:
    """构造裁判 prompt。rubric 包含各维度的具体要求。"""
    from backend.prompts.service import prompt_service
    rubric_lines = "\n".join(f"- {k}: {v}" for k, v in rubric.items())
    r = prompt_service.render_sync(
        "evaluation.judge.user",
        question=question,
        rubric_lines=rubric_lines,
        actual_answer=actual_answer,
    )
    return r.text


def judge_required_facts(
    question: str,
    required_facts: list[str],
    actual_answer: str,
) -> RequiredFactsJudgment:
    """逐条判断回答是否表达必需事实；异常必须向上抛出，不能默认覆盖。"""
    import json
    import re

    if not required_facts:
        return RequiredFactsJudgment(decisions=[], confidence="high")

    from backend.prompts.service import prompt_service

    input_json = json.dumps(
        {
            "question": question,
            "required_facts": required_facts,
            "model_answer": actual_answer,
        },
        ensure_ascii=False,
    )
    rendered = prompt_service.render_sync(
        "evaluation.rag.required_facts",
        input_json=input_json,
    )
    content = _get_llm_response(rendered.text).strip()
    if content.startswith("```"):
        content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.IGNORECASE)

    data = json.loads(content)
    raw_decisions = data.get("decisions") if isinstance(data, dict) else None
    if not isinstance(raw_decisions, list):
        raise ValueError("Required fact judge returned no decisions")

    decisions: list[RequiredFactDecision] = []
    for item in raw_decisions:
        if not isinstance(item, dict):
            raise ValueError("Required fact judge returned an invalid decision")
        index = item.get("index")
        covered = item.get("covered")
        if type(index) is not int or type(covered) is not bool:
            raise ValueError("Required fact judge returned invalid decision fields")
        decisions.append(RequiredFactDecision(index=index, covered=covered))

    if sorted(decision.index for decision in decisions) != list(range(len(required_facts))):
        raise ValueError("Required fact judge did not decide every fact exactly once")

    return RequiredFactsJudgment(
        decisions=decisions,
        confidence=str(data.get("confidence", "medium")),
        prompt_version=rendered.version,
        prompt_source=rendered.source,
        prompt_hash=rendered.template_hash,
    )


def judge_answer(
    question: str,
    expected_rubric: dict[str, str],
    actual_answer: str,
) -> JudgeResult:
    """调用 LLM 对答案进行 4 维评分。

    Args:
        question: 用户原始问题
        expected_rubric: 评估标准, 如 {"completeness": "必须包含X和Y", ...}
        actual_answer: AI 的实际回答文本

    Returns:
        JudgeResult: 包含各维度分数、综合分、理由和置信度
    """
    try:
        import json

        prompt = build_judge_prompt(question, expected_rubric, actual_answer)
        content = _get_llm_response(prompt)

        # 尝试从 LLM 输出中提取 JSON
        content = content.strip()
        if content.startswith("```"):
            # 去掉 markdown 代码块包裹
            lines = content.split("\n")
            content = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])

        data = json.loads(content)

        # 校验分数范围（C4-3/JUDGE-05）：出界钳位到 [1,5] 并在 reasoning
        # 留痕；NaN/字符串等非法值按该维度缺失处理（钳到下界 1 并标注），
        # 不再让单维异常把整次评分打成败（0 分冒充评估失败同样污染聚合）。
        raw_scores = data.get("scores", {})
        clean_scores: dict[str, int] = {}
        clamped: list[str] = []
        for key, score in raw_scores.items():
            try:
                value = float(score)
            except (TypeError, ValueError):
                clamped.append(f"{key}=invalid({score!r})")
                clean_scores[key] = 1
                continue
            if value != value:  # NaN
                clamped.append(f"{key}=nan")
                clean_scores[key] = 1
                continue
            clamped_value = int(round(min(5.0, max(1.0, value))))
            if clamped_value != score or value < 1 or value > 5:
                clamped.append(f"{key}={score}→{clamped_value}")
            clean_scores[key] = clamped_value

        total_raw = data.get("total", 0)
        try:
            total_value = float(total_raw)
            total_value = min(5.0, max(0.0, 0.0 if total_value != total_value else total_value))
        except (TypeError, ValueError):
            total_value = 0.0

        reasoning = str(data.get("reasoning", ""))
        if clamped:
            reasoning = (
                f"[score_clamped: {', '.join(clamped)}] " + reasoning
            )

        return JudgeResult(
            scores=clean_scores,
            total=round(total_value, 2),
            reasoning=reasoning,
            confidence=data.get("confidence", "medium"),
        )
    except Exception as e:
        # LLM 调用失败时返回明确失败分数（0.0），而非 3.0（会误判为通过）
        return JudgeResult(
            scores={"completeness": 1, "faithfulness": 1, "conciseness": 1, "citation_quality": 1},
            total=0.0,
            reasoning=f"Judge evaluation failed: {e}",
            confidence="low",
        )
