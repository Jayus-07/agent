"""
skills/base.py — BaseSkill 抽象类

每个 Skill 表示一种或多种业务 Capability。
Skill 通过 Tool 完成具体工作，不感知 Planner/调度逻辑。

子类只需声明:
  - capabilities: list[str]  — 注册的 Capability（如 ["sql.query"]）
  - _tool_fn                 — 关联的 LangChain Tool
"""

import asyncio
import time
from abc import ABC, abstractmethod
from typing import Any, ClassVar

from backend.shared.logger import logger
from backend.shared.error_protocol import ErrorCode, error_envelope_from_exception
from backend.skills.validation import (
    ValidationFailure,
    validate_invocation,
    validate_output,
    validate_semantics,
)
from backend.core.tool_runtime.models import ToolStatus  # noqa: F401（_STATUS_TO_ERROR_TYPE 用）

DEFAULT_TIMEOUT = 60
DEFAULT_MAX_RETRIES = 2
RETRY_BACKOFF_BASE = 1.5  # 旧执行循环退避（TOOL_RUNTIME_ENABLED=false 回滚时仍生效）

# ── 错误分类：类型 → 判定子串（lower 匹配，先命中先定类型）。
# 决定两件事：可否重试（UNRETRYABLE_ERROR_TYPES 之外均可重试）、
# sr["error_type"] 的留痕取值。取代旧版纯布尔匹配的 UNRETRYABLE_PATTERNS。
_ERROR_TYPE_PATTERNS: list[tuple[str, tuple[str, ...]]] = [
    ("timeout", ("超时", "timed out", "timeout")),
    ("permission", ("权限不足", "permission denied", "unauthorized", "forbidden")),
    # invalid_param 必须先于 not_found："column not found" 含子串 "not found"，
    # 但它是 Schema/参数问题而非表不存在
    ("invalid_param", ("column not found", "invalid parameter",
                       "参数校验失败", "缺少必填参数")),
    ("syntax", ("syntax error",)),
    ("not_found", ("no such table", "table does not exist", "not found")),
]

# 命中即不可重试的错误类型；unknown/timeout 之外的其他类型可重试
UNRETRYABLE_ERROR_TYPES = ("permission", "not_found", "syntax", "invalid_param")


def classify_error(error: Any) -> str:
    """错误 → 结构化类型（timeout/permission/not_found/syntax/invalid_param/unknown）。

    Tool 层返回的错误大多是 str（异常 str、带标记的降级消息），在 Skill
    边界统一分类一次，重试决策与 trace 留痕共用同一份语义，避免各 Skill
    自行维护一套字符串匹配（SQLSkill 的 status 判定除外——那是结构化的）。
    """
    s = str(error).lower()
    for etype, patterns in _ERROR_TYPE_PATTERNS:
        if any(p in s for p in patterns):
            return etype
    return "unknown"


def _is_retryable(error: str) -> bool:
    return classify_error(error) not in UNRETRYABLE_ERROR_TYPES


# params_schema 声明的 type → 运行时类型检查。
# "integer" 是 JSON Schema 风格别名（web_search 已在用，此前会被静默跳过）
PARAM_TYPE_CHECKS = {
    "string": str,
    "int": int,
    "integer": int,
    "object": dict,
    "boolean": bool,
    "number": (int, float),
}


def validate_params(
    params_schema: dict,
    params: dict,
    *,
    allow_auto: bool = False,
) -> str | None:
    """按 params_schema 运行时校验入参，返回错误消息（None=通过）。

    模块级纯函数：BaseSkill._validate_params 与 tool_selector（function
    calling 填参校验）共用同一份校验语义，避免两处漂移。规则：
      - 只校验显式声明的参数，未声明的键不拦（交由 Tool 签名兜底）
      - 旧式字符串声明视为 string 可选，跳过
      - auto=True 的参数由运行时自动注入（如 business.analyze 的
        sql_result 走 previous_outputs），不参与校验
    """
    if not isinstance(params, dict):
        return f"参数根类型应为 object，实际为 {type(params).__name__}"

    # 参数校验的唯一实现位于 Governance Runtime。这里保留历史函数名，
    # 让 Skill 与 FC 共用同一份 JSON Schema 语义。
    from backend.core.tool_governance.schema_validator import (
        SchemaValidationError,
        legacy_params_to_schema,
        validate_json_schema,
    )

    # FC/LLM 路径默认不允许提供 auto 参数；BaseSkill._validate_params 会
    # 以 allow_auto=True 调用，因为那些字段已由运行时 previous_outputs 注入。
    auto_names = {
        name for name, spec in params_schema.items()
        if isinstance(spec, dict) and spec.get("auto")
    }
    if auto_names.intersection(params) and not allow_auto:
        return f"系统注入参数不可由模型提供: {sorted(auto_names.intersection(params))}"
    try:
        validate_json_schema(
            params,
            legacy_params_to_schema(params_schema, include_auto=allow_auto),
        )
    except SchemaValidationError as exc:
        return str(exc)
    return None


def _with_llm_attribution(func):
    """Skill 执行栈内绑定 skill 归因（M5 / 台账 D5）。

    Skill→Tool→LLM 深栈内的模型调用（RAG 生成、SQL 生成等）经
    ``llm_usage.skill_id`` 列记账；作用域结束恢复上层绑定。软失败：
    归因绑定异常不影响 Skill 执行本身。
    """
    import functools

    @functools.wraps(func)
    async def wrapper(self, *args, **kwargs):
        from backend.observability.llm_context import llm_attribution_scope

        with llm_attribution_scope(skill_id=self.name):
            try:
                from backend.orchestration.router.router_trace import (
                    record_runtime_attribution,
                )
                record_runtime_attribution(skill_id=self.name)
            except Exception:
                logger.debug("Skill Runtime Trace 归因写入失败", exc_info=True)
            return await func(self, *args, **kwargs)

    return wrapper


_contract_hash_cache: dict[str, str] | None = None


def _tool_contract_hash(tool_name: str) -> str:
    """Tool 名 → 契约 hash（治理 #5：Tool 版本随 trace span 可追溯）。

    数据源 tool_contracts.lock.json（构建期随镜像），进程内缓存一次；
    lock 缺失/未命中返回空串——观测软失败，绝不影响执行。
    """
    global _contract_hash_cache
    if _contract_hash_cache is None:
        try:
            import json
            from pathlib import Path

            lock_path = Path(__file__).resolve().parents[1] / "tool_contracts.lock.json"
            data = json.loads(lock_path.read_text(encoding="utf-8"))
            _contract_hash_cache = {
                name: entry.get("content_hash", "")
                for name, entry in data.get("tools", {}).items()
            }
        except Exception:
            _contract_hash_cache = {}
    return _contract_hash_cache.get(tool_name, "")


def _record_skill_failure(skill_name: str, tool_status, error_code: str = "") -> None:
    """skill_failure_total 埋点（M2 / 台账 D2：该指标此前定义了但零埋点）。

    error_type 用统一七分类（M3），与 Tool 指标同口径；软失败不影响主路径。
    """
    try:
        from backend.observability import metrics as m
        from backend.observability.error_taxonomy import unify_tool_status

        m.skill_failure_total.labels(
            skill=skill_name,
            error_type=unify_tool_status(tool_status),
        ).inc()
    except Exception:  # pragma: no cover — 指标软失败
        pass


class BaseSkill(ABC):
    """Skill 抽象基类。每个 Skill 封装一组 Capability。

    子类只声明 ``name`` 与执行行为；Capability 的 description、参数、示例
    由 ``capabilities.yaml`` 在 Skill Registry 启动期绑定。保留下列属性是
    为旧调用方兼容，禁止在 Skill 子类作者维护：
      - capabilities / description / params_schema / examples
      - _tool_fn: property → LangChain Tool
      - default_timeout / default_max_retries — 类级执行参数（可选覆盖）
      - output_type / output_types — 输出契约（可选，见下）

    Capability 是 Planner 与 Skill 之间唯一的契约。

    输出契约: execute() 在 Tool 返回边界按声明归一化，保证下游
    （final_answer、done 事件 sources、记忆落库）拿到的类型稳定。
      - output_type:   ClassVar[str]，默认 "text"（str）；
                       "structured" 表示 dict（如 SQLResult.model_dump()）
      - output_types:  ClassVar[dict]，按 capability 覆盖，优先于 output_type
    重写 execute() 的子类（如 SQLSkill）自行保证输出类型，不走本归一化。
    """

    name: str = ""
    capabilities: ClassVar[list[str]] = []
    description: str = ""
    params_schema: ClassVar[dict] = {}
    examples: ClassVar[list[dict]] = []
    output_type: ClassVar[str] = "text"
    output_types: ClassVar[dict] = {}
    capability_metadata: ClassVar[dict[str, dict]] = {}
    # 类级默认：execute 未显式传参时生效。子类可按能力需要覆盖。
    default_timeout: ClassVar[float] = DEFAULT_TIMEOUT
    default_max_retries: ClassVar[int] = DEFAULT_MAX_RETRIES

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        # 内部兼容类（_CompatSkill）跳过校验
        if cls.__name__.startswith("_"):
            return
        if not getattr(cls, "name", ""):
            raise TypeError(f"{cls.__name__} 必须声明 name（manifest skill 绑定需要）")

    @property
    @abstractmethod
    def _tool_fn(self) -> Any:
        """返回关联的 LangChain Tool 可调用对象"""
        ...

    def _select_tool(self, capability: str, params: dict) -> tuple[Any, dict]:
        """返回本次调用使用的 (tool_fn, invoke_params)。

        默认用 _tool_fn 原样传参；一个 Skill 对应多个 Tool 时覆盖此钩子，
        按 capability/params 分发，并应把
        params 过滤到目标 Tool 的签名内——LangChain invoke 遇到未知参数
        会直接抛错。
        """
        return self._tool_fn, params

    def _normalize_invocation_params(
        self, state: dict, capability: str, params: dict,
    ) -> dict:
        """在通用参数校验前允许 Skill 按请求上下文补全参数。"""
        return params

    # 历史名保留（子类/测试可能引用）：指向模块级 PARAM_TYPE_CHECKS
    _PARAM_TYPE_CHECKS = PARAM_TYPE_CHECKS

    def _validate_params(self, params: dict, capability: str = "") -> str | None:
        """按 params_schema 运行时校验入参，返回错误消息（None=通过）。

        校验语义收敛在模块级 validate_params()（tool_selector 的 FC
        填参校验共用同一份），失败属 invalid_param（不可重试）——与其
        让 Tool 深处报晦涩错误再空转重试，不如在 Skill 边界给模型可读
        的失败原因。
        """
        metadata = self.capability_metadata.get(capability, {})
        schema = metadata.get("params_schema", self.params_schema)
        if not schema:
            return None
        # Skill 边界接收的 auto 字段来自 previous_outputs/运行时上下文，
        # 因此允许它们参与最终 Schema 校验；模型选择器仍走默认拒绝。
        from backend.core.tool_governance.schema_validator import (
            SchemaValidationError,
            legacy_params_to_schema,
            validate_json_schema,
        )

        try:
            validate_json_schema(
                params,
                legacy_params_to_schema(schema, include_auto=True),
            )
            return None
        except SchemaValidationError as exc:
            return str(exc)

    def _normalize_output(self, capability: str, output: Any) -> Any:
        """输出契约边界：按 capability 声明的类型归一化 Tool 返回值。

        text（默认）: 保证返回 str——dict/list 序列化为 JSON 字符串。
          背景: sql.query 曾把 SQLResult dict 原样透传进 final_answer，
          下游所有按字符串处理的地方（done 事件 sources、emit_delta、
          记忆落库写 VARCHAR）全部崩溃，且日志中 2026-09-07 已有同类报错。
        structured: 保证返回 dict——str 尝试 json.loads，失败保持原样并告警；
          命中统一封套（shared/tool_envelope.py）时经 unwrap_envelope 解包：
          成功 → 裸业务 data dict，失败 → 保留封套 dict 交 validate_semantics
          判失败（STOP G M4：封套不允许透出 skill 边界流到 Reporter）。
        """
        import json

        from backend.shared.tool_envelope import unwrap_envelope

        declared = self.output_types.get(capability, self.output_type)
        type_name = type(output).__name__
        if declared == "structured":
            if isinstance(output, dict):
                is_envelope, payload = unwrap_envelope(output)
                return payload if is_envelope else output
            if isinstance(output, str):
                try:
                    parsed = json.loads(output)
                except (ValueError, TypeError):
                    parsed = None
                if isinstance(parsed, dict):
                    logger.warning(
                        f"[{self.name}] capability={capability} 声明 structured "
                        f"但 Tool 返回 str，已从 JSON 解析"
                    )
                    is_envelope, payload = unwrap_envelope(parsed)
                    return payload if is_envelope else parsed
            logger.warning(
                f"[{self.name}] capability={capability} 声明 structured "
                f"但 Tool 返回 {type_name}，保持原样"
            )
            return output

        # 默认 text
        if isinstance(output, str):
            return output
        logger.warning(
            f"[{self.name}] capability={capability} 声明 text 输出但 Tool "
            f"返回 {type_name}，已序列化为字符串"
        )
        if isinstance(output, (dict, list)):
            return json.dumps(output, ensure_ascii=False, default=str)
        return str(output)

    @_with_llm_attribution
    async def execute(
        self,
        state: dict,
        step_capability: str = "",
        max_retries: int | None = None,
        timeout: float | None = None,
    ) -> dict:
        """执行当前 Capability：从 state 提取 step → 调用 Tool → 写回结果。

        每次 Tool 调用都会创建 Span（type=tool_call），重试记录为 span.events。
        timeout/max_retries 缺省时取类级 default_timeout / default_max_retries。
        返回: {"step_results": {...}}
        """
        from backend.observability.alerts import make_alert, log_degradation
        from backend.observability.tracer import trace_collector

        # 原始实参（None=未显式指定）：治理层用它按"显式实参 > 注册表策略 >
        # 类级默认"的优先级解析；legacy 循环仍用补齐默认值后的形态
        raw_timeout = timeout
        raw_max_retries = max_retries

        timeout = self.default_timeout if timeout is None else timeout
        max_retries = self.default_max_retries if max_retries is None else max_retries

        step_id = state.get("current_step_id")
        if not step_id:
            logger.error(f"[{self.name}] current_step_id 为空")
            return {}

        plan = state.get("plan", {})
        step_info = plan.get("nodes", {}).get(step_id)
        if not step_info:
            logger.error(f"[{self.name}] 找不到 step: {step_id}")
            return {}

        step_results = dict(state.get("step_results", {}))

        sr = step_results.get(step_id, {})
        sr["step_id"] = step_id
        sr["capability"] = step_capability or step_info.get("capability", "unknown")
        sr["description"] = step_info.get("description", "")
        sr["retries"] = 0

        params = dict(step_info.get("params", {}))
        params.pop("_previous_outputs", None)
        capability = sr["capability"]
        # Schema 映射（决策 #25）：{{step_id.field.path}} 参数模板按字段
        # 路径取值；None/缺失/权限失败显式转为步骤 invalid_param，不静默空串。
        try:
            params = _resolve_param_refs_or_fail(state, params)
        except (LookupError, PermissionError) as exc:
            error_protocol = error_envelope_from_exception(
                exc, source="skill").to_dict()
            sr.update(status="failed", output=None,
                      error=f"参数模板取值失败: {exc}",
                      error_type="invalid_param",
                      error_code="param_template_unresolved",
                      error_protocol=error_protocol,
                      started_at=time.time(), finished_at=time.time())
            step_results[step_id] = dict(sr)
            logger.warning(f"[{self.name}] step={step_id} 参数模板取值失败: {exc}")
            return {"step_results": {step_id: step_results[step_id]}}
        params = self._normalize_invocation_params(state, capability, params)

        # 产品范围在 Skill/兼容 Tool 共同执行点复核，不能只依赖候选过滤。
        request_context = state.get("request_context")
        product_id = (
            request_context.get("product_id")
            if isinstance(request_context, dict)
            else getattr(request_context, "product_id", None)
        ) or state.get("product_id") or "internal"
        from backend.core.product_context import product_allows_capability
        if not product_allows_capability(
            product_id,
            capability,
            (str(state.get("domain") or ""),) if state.get("domain") else (),
        ):
            sr.update(
                status="failed", output=None,
                error="当前产品入口不可执行该能力",
                error_type="product_capability_denied",
                error_code="product_capability_denied",
                started_at=time.time(), finished_at=time.time(),
            )
            step_results[step_id] = dict(sr)
            return {"step_results": {step_id: step_results[step_id]}}

        # ── 四层前置校验：参数 + 权限失败不可进入 Tool ──
        try:
            validate_invocation(
                sr["capability"], params,
                lambda candidate_params: self._validate_params(
                    candidate_params, capability,
                ),
            )
        except ValidationFailure as exc:
            reason = (exc.envelope.details or {}).get("reason", "")
            error = (
                f"参数校验失败: {reason}"
                if exc.layer == "parameter" and reason
                else exc.envelope.message
            )
            error_protocol = error_envelope_from_exception(
                exc, source="skill"
            ).to_dict()
            sr.update(status="failed", output=None, error=error,
                      error_type=error_protocol["code"].lower(), retries=0,
                      error_protocol=error_protocol,
                      started_at=time.time(), finished_at=time.time())
            step_results[step_id] = dict(sr)
            logger.warning(f"[{self.name}] step={step_id} {error}")
            # 只返回自有步骤（2026-09-15 整改）：并行 Send 时各分支不再
            # 携带他人的 running 过期快照；全局累积由 AgentState
            # ._merge_step_results 按键合并完成。
            return {"step_results": {step_id: step_results[step_id]}}

        # ── Tracing: 创建 tool_call span ──
        cap = sr["capability"]
        # 先选 Tool 再开 span：span input 需要带真实 Tool 契约名（tool_fn.name
        # = lock 键），错误下钻（/admin/tools/errors、traces has_tool 过滤）
        # 按它定位——此前 span 只有 skill:capability，与 Tool 契约对不上。
        tool_fn, invoke_params = self._select_tool(sr["capability"], params)
        tool_name = getattr(tool_fn, "name", "")
        # P1-5: 真实嵌套 — 优先挂到已存在的执行方 span（中间件节点），
        # 旧实现固定指向上游尚未合成的 "skill-{step_id}"，被 tracer 回退到
        # root 导致整棵树扁平。
        parent_id = f"skill-{step_id}"
        active_trace = trace_collector.current()
        if active_trace is not None:
            existing = {s.span_id for s in active_trace.spans}
            for cand in (f"skill-{step_id}", f"{self.name}:{step_id}",
                         "skill_executor", "workflow_executor"):
                if cand in existing:
                    parent_id = cand
                    break
        tool_span = trace_collector.start_span(
            f"tool-{step_id}", parent_id=parent_id,
            name=f"{self.name}:{cap}" if self.name else cap,
            type="tool_call",
            input={"params": params, "capability": cap, "tool": tool_name},
        )

        # Tool 契约版本随 span（治理 #5：Tool 版本可追溯；hash 来自
        # tool_contracts.lock.json 进程内缓存，未命中=空）
        contract_md = {"contract_hash": _tool_contract_hash(tool_name)}

        # ── 执行：统一治理层（默认）或旧执行循环（紧急回滚开关）──
        if _tool_runtime_enabled():
            await self._execute_governed(
                state, sr, step_results, tool_fn, invoke_params, params,
                raw_timeout, raw_max_retries, tool_span, contract_md=contract_md,
            )
        else:
            await self._execute_legacy_loop(
                state, sr, step_results, tool_fn, invoke_params, params,
                timeout, max_retries, tool_span,
            )
        return {"step_results": {step_id: step_results[step_id]}}

    # ================================================================
    # 统一治理执行（core/tool_runtime）：Deadline / Timeout / Retry /
    # CircuitBreaker / Bulkhead / ErrorMapper / Metrics
    # ================================================================
    async def _execute_governed(
        self, state: dict, sr: dict, step_results: dict,
        tool_fn: Any, invoke_params: dict, params: dict,
        timeout: float | None, max_retries: int | None,
        tool_span: str, contract_md: dict | None = None,
    ) -> None:
        from dataclasses import replace as dc_replace

        from backend.observability.alerts import make_alert, log_degradation
        from backend.observability.tracer import trace_collector as _tc
        from backend.core.tool_runtime.executor import safe_tool_executor
        from backend.core.tool_runtime.models import ToolCriticality, ToolStatus
        from backend.core.tool_runtime.policy import get_policy, is_registered
        from backend.core.tool_runtime.deadline import RequestDeadline

        trace_collector = _tc

        cap = sr["capability"]
        reg = get_policy(cap)
        registered = is_registered(cap)

        # 参数优先级：显式实参 > 注册表策略（仅注册 tool）> 类级默认（未注册 tool 保持旧行为）
        eff_timeout_s = timeout
        if eff_timeout_s is None:
            eff_timeout_s = (reg.timeout_ms / 1000) if registered else self.default_timeout
        eff_retries = max_retries
        if eff_retries is None:
            eff_retries = reg.retries if registered else self.default_max_retries
        pol = dc_replace(reg, timeout_ms=eff_timeout_s * 1000, retries=eff_retries)

        deadline = _deadline_from_state(state)

        def _on_event(event: str, info: dict) -> None:
            """executor 治理事件 → trace span events（timeout/fail 标 warn）。"""
            level = "warn" if ("fail" in event or "timeout" in event or "insufficient" in event) else "info"
            trace_collector.add_event(tool_span, event, level, event, info)

        # 统一进入 Tool Governance Runtime，再由其调用 SafeToolExecutor。
        # auto 参数从模型参数中剥离，只有 previous_outputs/运行时注入可以
        # 重新合并；候选和 intent_fit 也只从上游选择快照读取。
        from backend.core.tool_governance.guard import ToolCallRequest, governance_runtime
        from backend.core.tool_governance.registry import get_tool_spec
        from backend.core.request_context import get_tool_confirmation_id

        governance_spec = get_tool_spec(cap)
        auto_names = set(governance_spec.auto_params) if governance_spec else set()
        llm_params = {key: value for key, value in params.items() if key not in auto_names}
        injected_params = {key: value for key, value in params.items() if key in auto_names}
        selection = state.get("_tool_selection") or {}
        selected_candidates = tuple(selection.get("candidates") or ())
        request = ToolCallRequest(
            capability=cap,
            arguments=llm_params,
            candidate_capabilities=selected_candidates,
            domain=str(state.get("domain") or ""),
            intent_fit=str(state.get("tool_intent_fit") or "match"),
            selection_reason=str(selection.get("selection_reason") or ""),
            runtime_injected=injected_params,
            confirmation_id=str(
                state.get("tool_confirmation_id")
                or get_tool_confirmation_id()
                or ""
            ),
            idempotency_key=str(params.get("idempotency_key") or ""),
        )
        if governance_spec is None:
            # 仅兼容没有 manifest 能力的内部 _CompatSkill；正式能力不
            # 允许以此路径注册或执行。
            result = await safe_tool_executor.run(
                tool_key=cap,
                call=lambda: asyncio.to_thread(tool_fn.invoke, invoke_params),
                policy=pol,
                deadline=deadline,
                domain=self.name or cap.split(".", 1)[0],
                on_event=_on_event,
                tool_name=getattr(tool_fn, "name", ""),
                trace_span=tool_span,
                trace_capability=cap,
                trace_agent=self.name,
                trace_params=params,
            )
        else:
            result = await governance_runtime.execute(
                request,
                lambda: asyncio.to_thread(tool_fn.invoke, invoke_params),
                normalize_output=False,
                policy=pol,
                deadline=deadline,
                domain=self.name or cap.split(".", 1)[0],
                on_event=_on_event,
                tool_name=getattr(tool_fn, "name", ""),
                trace_span=tool_span,
                trace_agent=self.name,
            )

        # ── ToolResult → step_results 契约字段（下游零改动）+ 治理扩展字段 ──
        sr["retries"] = result.retry_count
        sr["latency_ms"] = result.latency_ms
        sr["tool_status"] = result.status.value
        sr["criticality"] = pol.criticality.value
        sr["operation_type"] = pol.operation_type.value
        sr["error_code"] = result.error_code
        sr["fallback_used"] = result.fallback_used
        sr["degraded"] = result.status is ToolStatus.DEGRADED

        # ── 成功/降级成功分支：DEGRADED 属 ok（models.py：部分能力降级后
        # 仍给出可用结果），携带的数据必须放行而非当失败丢弃；degraded
        # 标记已在上方随 sr["degraded"] 写入，下游据此区分纯成功与降级成功。
        if result.status in (ToolStatus.SUCCESS, ToolStatus.DEGRADED):
            output = self._normalize_output(cap, result.data)
            declared_type = self.output_types.get(cap, self.output_type)
            try:
                validate_output(cap, output, declared_type)
                validate_semantics(cap, params, output)
            except ValidationFailure as e:
                # 后置校验失败是确定性错误，不重试（与旧循环同语义）
                _record_skill_failure(self.name, ToolStatus.INVALID_REQUEST)
                # 审批待办是「尚未执行」不是「执行失败」：保留审批提示文本进
                # step 输出，direct 链路 _coerce_final_answer 把它作为
                # final_answer 透出（此前 output=None 被 reporter 兜底追问
                # 文案吞掉，用户看不到「等待审批」与审批单号，2026-10-02）
                pending_approval = (
                    e.envelope.code == ErrorCode.PERMISSION_DENIED)
                sr.update(status="failed",
                          output=output if pending_approval else None,
                          error=f"输出校验失败: {e.layer}",
                          error_type="permission" if pending_approval else "invalid_param",
                          finished_at=time.time())
                if getattr(e, "semantic_code", ""):
                    sr["error_code"] = e.semantic_code
                step_results[sr["step_id"]] = dict(sr)
                # 后置校验失败要带上原始原因与健康度分级标记（2026-10-08 #11）：
                # 只有 "validation:semantic" 层名时管理端无法分诊「未配置」与
                # 真故障；reason 在 ValidationFailure.envelope.details。
                _fail_reason = ""
                try:
                    _fail_reason = str(
                        (getattr(e.envelope, "details", None) or {}).get("reason") or "")
                except Exception:  # noqa: BLE001 — 观测增强不改变失败路径
                    _fail_reason = ""
                from backend.observability.error_taxonomy import is_not_configured_text

                trace_collector.end_span(tool_span, status="error",
                    metrics={"error": f"validation:{e.layer}",
                             "error_detail": _fail_reason[:200],
                             "not_configured": is_not_configured_text(_fail_reason),
                             "retries": result.retry_count,
                             **(contract_md or {})})
                logger.warning(f"[{self.name}] step={sr['step_id']} 输出校验失败: {e.layer}")
                return
            sr.update(status="success", output=output, error=None, error_type=None,
                      finished_at=time.time())
            # 决策 #25 任务级受控结果引用（默认开启，见 _maybe_offload_step_output）：
            # 必须先于 L1 预算——L1 会把超限输出裁成预览并丢弃全量，引用
            # 要在此之前把完整 payload 落库存档；引用对象很小，L1 直通。
            output = _maybe_offload_step_output(state, cap, sr["step_id"], output)
            # L1 上下文预算（2026-09-22）：工具结果写入 step_results 前统一
            # Guard——超 TOOL_INLINE_MAX_TOKENS 降级为预览（含 18 个 Markdown
            # 老 Tool，它们也走本基类）。校验在 Guard 之前：Guard 产出的预览
            # 结构不再参与 output 契约校验。
            output = _apply_tool_result_budget(output, cap, sr["step_id"])
            if isinstance(output, dict) and output.get("context_compacted"):
                sr["context_compacted"] = True
                sr["original_output_tokens"] = output.get("original_tokens")
            sr["output"] = output
            step_results[sr["step_id"]] = dict(sr)
            elapsed = result.latency_ms / 1000
            if result.status is ToolStatus.DEGRADED:
                logger.info(
                    f"[{self.name}] step={sr['step_id']} 降级成功 "
                    f"(fallback={result.fallback_used}, 耗时 {elapsed:.2f}s)"
                )
            else:
                logger.info(f"[{self.name}] step={sr['step_id']} 成功 (耗时 {elapsed:.2f}s)")
            trace_collector.end_span(tool_span,
                output={"result": output},
                metrics={"elapsed_s": round(elapsed, 2), "retries": result.retry_count,
                         **(contract_md or {})})
            return

        # ── 失败/降级分支：按 criticality 决定 workflow 走向（§8/§15/§16）──
        user_msg = result.user_friendly_message()
        pending_confirmation = (
            result.error_code == "confirmation_required"
            and isinstance(result.data, dict)
            and result.data.get("confirmation_required") is True
        )
        if pending_confirmation:
            user_msg = result.error_message or "该操作尚未执行，需要当前用户确认"
        sr["needs_verification"] = bool(
            result.fallback_used == "check_operation_status")

        if pol.criticality is ToolCriticality.OPTIONAL:
            # optional：直接跳过，一个可选 Tool 失败不能导致整个 Workflow error
            sr.update(status="skipped", output=None,
                      error=f"{user_msg}（非关键步骤已跳过）",
                      error_type=_status_to_error_type(result.status, result.error_code or ""),
                      finished_at=time.time())
            step_results[sr["step_id"]] = dict(sr)
            trace_collector.end_span(tool_span, status="skipped",
                metrics={"error": result.error_code or "", "retries": result.retry_count,
                         "fallback": result.fallback_used or "", **(contract_md or {})})
            logger.warning(
                f"[{self.name}] step={sr['step_id']} optional 失败已跳过: {result.error_code}")
            return

        # required / important：步骤失败，Reporter 给明确说明；
        # important 额外把业务结果标记为 degraded（root trace 不再整体 error）
        error_protocol = error_envelope_from_exception(
            result.original_exception or RuntimeError(user_msg),
            source="skill",
        ).to_dict()
        sr.update(status="failed",
                  output=result.data if pending_confirmation else None,
                  error=user_msg,
                  error_type=(
                      "approval_required" if pending_confirmation
                      else _status_to_error_type(result.status, result.error_code or "")
                  ),
                  error_protocol=error_protocol, finished_at=time.time())
        if pending_confirmation:
            sr["lifecycle"] = "pending_confirmation"
        _record_skill_failure(self.name, result.status, result.error_code or "")
        step_results[sr["step_id"]] = dict(sr)

        trace_collector.end_span(tool_span, status="error",
            metrics={"error": result.error_message or user_msg,
                     "error_code": result.error_code or "",
                     "retries": result.retry_count,
                     "fallback": result.fallback_used or "", **(contract_md or {})})

        code = ("WORKER_TIMEOUT" if result.status is ToolStatus.TIMEOUT
                else "WORKER_RETRY_EXHAUST")
        alert = make_alert(code, {"step_id": sr["step_id"],
                                  "error": result.error_message or user_msg,
                                  "criticality": pol.criticality.value})
        log_degradation(alert)
        logger.error(f"[{self.name}] step={sr['step_id']} 最终失败 "
                     f"({pol.criticality.value}): {result.error_code} {user_msg}")

        # 业务结果标注：required → failed；important → degraded
        _mark_business_outcome(trace_collector, pol.criticality, cap,
                               result.error_code or "")

    # ================================================================
    # 旧执行循环（TOOL_RUNTIME_ENABLED=false 时回滚用，行为与历史版本一致）
    # ================================================================
    async def _execute_legacy_loop(
        self, state: dict, sr: dict, step_results: dict,
        tool_fn: Any, invoke_params: dict, params: dict,
        timeout: float, max_retries: int,
        tool_span: str,
    ) -> None:
        from backend.observability.alerts import make_alert, log_degradation
        from backend.observability.tracer import trace_collector as _tc

        trace_collector = _tc
        step_id = sr["step_id"]
        last_error = None
        for attempt in range(max_retries + 1):
            sr["status"] = "running"
            sr["started_at"] = time.time()
            sr["retries"] = attempt
            step_results[step_id] = dict(sr)

            try:
                logger.info(
                    f"[{self.name}] step={step_id} cap={sr['capability']} "
                    f"(第{attempt+1}/{max_retries+1}次，timeout={timeout}s)"
                )

                output = await asyncio.wait_for(
                    asyncio.to_thread(tool_fn.invoke, invoke_params),
                    timeout=timeout,
                )
                output = self._normalize_output(sr["capability"], output)
                declared_type = self.output_types.get(
                    sr["capability"], self.output_type
                )
                validate_output(sr["capability"], output, declared_type)
                validate_semantics(sr["capability"], params, output)

                sr["status"] = "success"
                sr["output"] = output
                sr["error"] = None
                sr["error_type"] = None
                sr["finished_at"] = time.time()
                # 决策 #25 受控结果引用（先于 L1，理由见治理路径同位注释）
                output = _maybe_offload_step_output(
                    state, sr["capability"], step_id, output)
                # L1 上下文预算：与治理路径同语义（校验后、落 step_results 前）
                output = _apply_tool_result_budget(output, sr["capability"], step_id)
                if isinstance(output, dict) and output.get("context_compacted"):
                    sr["context_compacted"] = True
                    sr["original_output_tokens"] = output.get("original_tokens")
                sr["output"] = output
                step_results[step_id] = dict(sr)

                elapsed = sr["finished_at"] - sr.get("started_at", sr["finished_at"])
                logger.info(f"[{self.name}] step={step_id} 成功 (耗时 {elapsed:.2f}s)")

                trace_collector.end_span(tool_span,
                    output={"result": output},
                    metrics={"elapsed_s": round(elapsed, 2), "retries": attempt})
                return

            except ValidationFailure as e:
                # 后置校验失败是确定性错误，不重试 Tool，避免重复副作用。
                last_error = e
                logger.warning(
                    f"[{self.name}] step={step_id} 校验失败: {e.layer}"
                )
                break

            except asyncio.TimeoutError:
                last_error = asyncio.TimeoutError(f"步骤执行超时（{timeout}s）")
                logger.warning(f"[{self.name}] step={step_id} 超时")
                trace_collector.add_event(tool_span, f"retry_{attempt+1}", "warn",
                    f"超时重试 ({timeout}s)", {"attempt": attempt + 1})

            except Exception as e:
                last_error = e
                logger.warning(f"[{self.name}] step={step_id} 失败: {e}")
                trace_collector.add_event(
                    tool_span, f"retry_{attempt+1}", "warn",
                    f"执行失败: {str(last_error)[:80]}",
                    {"attempt": attempt + 1},
                )

            if not _is_retryable(str(last_error)):
                break

            if attempt < max_retries:
                delay = RETRY_BACKOFF_BASE ** (attempt + 1)
                await asyncio.sleep(delay)

        if sr.get("status") == "running":
            error_protocol = error_envelope_from_exception(
                last_error or RuntimeError("skill execution failed"),
                source="skill",
            ).to_dict()
            sr["status"] = "failed"
            sr["error"] = error_protocol["message"]
            sr["error_type"] = (
                last_error.envelope.code.value.lower()
                if isinstance(last_error, ValidationFailure)
                else classify_error(last_error)
            )
            sr["error_protocol"] = error_protocol
            sr["finished_at"] = time.time()
            step_results[step_id] = dict(sr)

            trace_collector.end_span(tool_span, status="error",
                metrics={"error": str(last_error), "retries": max_retries})

            code = ("WORKER_TIMEOUT" if sr["error_type"] == "timeout"
                    else "WORKER_RETRY_EXHAUST")
            alert = make_alert(code, {"step_id": step_id, "error": str(last_error)})
            log_degradation(alert)
            logger.error(f"[{self.name}] step={step_id} 最终失败: {last_error}")


def _apply_tool_result_budget(output: Any, capability: str, step_id: str) -> Any:
    """L1 工具结果预算 Guard 的接线点（软失败：Guard 异常不拖垮 Skill 执行）。"""
    try:
        from backend.context_budget.tool_guard import guard_tool_result
        return guard_tool_result(output, capability=capability, step_id=step_id)
    except Exception:
        logger.debug("tool result budget guard 失败，原样放行", exc_info=True)
        return output


def _result_ref_identity(state: dict) -> dict:
    """从 state 提取结果引用登记所需身份（委托 result_refs.identity_from_state）。"""
    from backend.orchestration.result_refs import identity_from_state
    return identity_from_state(state)


def _maybe_offload_step_output(state: dict, capability: str, step_id: str,
                               output: Any) -> Any:
    """决策 #25 接线点：大结果 → ai.task_result_refs，返回引用对象（或原样）。

    **默认开启**（阈值 8192 字节，env RESULT_REF_THRESHOLD_BYTES=0 可禁用，
    0 = 永不 offload 保证部署零行为变化）。必须在 L1 预算 Guard 之前调用：
    L1 会把超限输出裁成预览并丢弃全量，引用必须在此之前把完整 payload
    落库存档；offload 后的引用对象远小于阈值，L1 直通不受影响。
    offload 任何失败（DB 不可用等）软降级回内联，不阻断 Skill 执行。
    """
    try:
        from backend.orchestration.result_refs import maybe_offload
        identity = _result_ref_identity(state)
        return maybe_offload(
            output,
            step_id=step_id,
            capability=capability,
            **identity,
        )
    except Exception:  # noqa: BLE001 — offload 失败回退内联（引用是增强不是依赖）
        logger.warning(
            f"[{capability}] step={step_id} 结果引用落库失败，回退内联输出",
            exc_info=True,
        )
        return output


def _resolve_param_refs_or_fail(state: dict, params: dict) -> dict:
    """Schema 映射接线点：{{step_id.field.path}} 参数模板 → 字段级取值。

    取值 None/缺失/租户校验失败 → LookupError/PermissionError 由调用方
    显式转为该步骤 invalid_param 失败（不静默空串）。无模板的 params
    零改动（默认行为兼容）。
    """
    from backend.core.request_context import get_tool_tenant_id, get_tool_user_id

    identity = _result_ref_identity(state)
    from backend.orchestration.result_refs import resolve_param_templates
    return resolve_param_templates(
        params,
        state.get("previous_outputs") or {},
        tenant_id=identity["tenant_id"],
        user_id=identity["user_id"] or get_tool_user_id(),
    )


def _tool_runtime_enabled() -> bool:
    """治理层开关（紧急回滚用）。软失败：配置缺失时按开启处理。"""
    try:
        from backend.config.settings import TOOL_RUNTIME_ENABLED
        return bool(TOOL_RUNTIME_ENABLED)
    except Exception:
        return True


def _deadline_from_state(state: dict | None):
    """从图状态取请求 Deadline；无（后台任务/测试假 state）返回 None = 不做预算约束。"""
    try:
        if not state:
            return None
        rc = state.get("request_context")
        if rc is None:
            return None
        if isinstance(rc, dict):
            from backend.core.tool_runtime.deadline import RequestDeadline
            return RequestDeadline.from_dict(rc.get("deadline"))
        return getattr(rc, "deadline", None)
    except Exception:
        return None


_STATUS_TO_ERROR_TYPE = {
    ToolStatus.TIMEOUT: "timeout",
    ToolStatus.UNAUTHORIZED: "permission",
    ToolStatus.INVALID_REQUEST: "invalid_param",
    ToolStatus.UNAVAILABLE: "network",
    ToolStatus.RATE_LIMITED: "network",
    ToolStatus.FAILED: "unknown",
}


def _status_to_error_type(status: "ToolStatus", error_code: str = "") -> str:
    """ToolStatus(+error_code) → 旧版 sr["error_type"] 词表
    （timeout/permission/not_found/invalid_param/network/unknown），
    与 classify_error 的留痕语义保持兼容。"""
    code = (error_code or "").lower()
    if code in ("not_found", "timeout"):
        return code
    return _STATUS_TO_ERROR_TYPE.get(status, "unknown")


def _mark_business_outcome(trace_collector, criticality, capability: str,
                           error_code: str) -> None:
    """把 criticality 语义写进 trace metadata（§16：business_outcome 三态）。

    required → failed；important → degraded（不覆盖已有的 failed）。
    Reporter 正常给出降级回答时 root trace 显示 degraded 而非 error。
    """
    try:
        from backend.core.tool_runtime.models import ToolCriticality
        from backend.core.tool_runtime.metrics import record_request_degraded

        trace = trace_collector.current()
        if trace is None:
            return
        meta = trace.metadata
        if criticality is ToolCriticality.REQUIRED:
            meta["business_outcome"] = "failed"
        else:
            if meta.get("business_outcome") != "failed":
                meta["business_outcome"] = "degraded"
            record_request_degraded(capability.split(".", 1)[0] or "workflow")
        reasons = meta.setdefault("degraded_reasons", [])
        entry = {"tool": capability, "error_code": error_code}
        if entry not in reasons:
            reasons.append(entry)
        meta["degraded"] = True
    except Exception:
        logger.debug("business_outcome 标注失败", exc_info=True)


# 向后兼容
async def execute_with_retry(state: dict, tool_fn, max_retries=DEFAULT_MAX_RETRIES, timeout=DEFAULT_TIMEOUT) -> dict:
    skill = _CompatSkill(tool_fn)
    return await skill.execute(state, max_retries=max_retries, timeout=timeout)


class _CompatSkill(BaseSkill):
    name = "_compat"
    capabilities = []

    def __init__(self, tool_fn):
        self._tool = tool_fn

    @property
    def _tool_fn(self):
        return self._tool
