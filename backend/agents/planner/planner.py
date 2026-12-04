"""
planner.py — Planner 节点（P2 性能优化：LRU 缓存）

职责:
  - 理解用户问题
  - 拆解任务为子步骤
  - 生成 DAG 执行计划 (nodes + edges)
  - 不调用任何工具

Planner 只输出 capability，不指定具体 tool。
Tool 选择由 Supervisor + ToolRegistry 完成。

缓存策略（P2 perf）:
  - 相同问题 + 相同 capability 集合 → 5min TTL 缓存
  - LRU 淘汰，最多 64 条
  - 不同 kb_id 视为不同请求（不同知识库可能有不同 plan）
"""

import copy
import hashlib
import json
import re

from backend.infra.cache import get_cache
from backend.infra.llm import llm
from backend.orchestration.capability_registry import format_params_schema, tool_registry
from backend.prompts.planner import build_output_example, is_knowledge_question
from backend.security.mcp_prompt_policy import append_mcp_untrusted_data_policy
from backend.shared.logger import logger


def _cache_key(question: str, kb_id: str, product_id: str = "", domain: str = "",
               prompt_version: int | None = None) -> str:
    """缓存键：问题 + KB ID + 产品/域 + capability 集合 + prompt 版本的 hash。

    产品/域必须参与键：可见集按产品授权过滤后，同一问题在不同产品下
    计划不同——共用键会让一个产品命中另一产品的（可能越权的）计划
    （PR #115 Codex P2）。
    """
    caps = tuple(sorted(_planner_visible_capabilities()))
    raw = f"{question}|{kb_id}|{product_id}|{domain}|{caps}|{prompt_version or 0}"
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


_planner_cache = get_cache("planner", ttl=300)

_DEFERRED_SCHEMA_SUMMARY_MAX_CHARS = 28


def _planner_visible_capabilities() -> tuple[str, ...]:
    """Planner 可见能力清单（单一事实源 = capabilities.yaml 派生，M5/E9）。

    routed:false 的内部能力（email.watch 120s 阻塞长轮询等）退出规划面；
    兜底白名单见 manifest.PLANNER_FALLBACK_CAPABILITIES。
    """
    from backend.orchestration.router.manifest import effective_manifest

    return effective_manifest().planner_visible_capability_names


def _authorized_visible_capabilities(product_id: str, domain: str) -> tuple[str, ...]:
    """当前请求的**授权**可见集：manifest 可见集 ∩ product_allows_capability。

    与执行期门（skills/base.py、direct_executor、GovernanceRuntime）同谓词——
    Planner 渲染面不得宽于执行面：travel/cs 专属能力不进 agent 规划面，
    其他租户未授权的 mcp.* 工具不进 prompt（PR #115 Codex P2）。
    """
    from backend.core.product_context import filter_capabilities_for_state

    return filter_capabilities_for_state(
        _planner_visible_capabilities(),
        {"product_id": product_id, "domain": domain},
    )


# =====================================================
# Planner 节点
# =====================================================

def _schema_candidate_names(
    visible: tuple[str, ...],
    router_candidates: list[dict],
    *,
    top_k: int,
    threshold: int = 20,
    pinned_names: tuple[str, ...] = (),
) -> tuple[str, ...]:
    """大目录仅为授权计划工具和 Router Top-K 加载完整 Schema。"""
    if len(visible) <= threshold:
        return tuple(visible)

    allowed = set(visible)
    selected = []
    seen = set()
    for value in pinned_names:
        name = str(value or "")
        if name in allowed and name not in seen:
            selected.append(name)
            seen.add(name)

    router_limit = max(1, int(top_k))
    router_seen = set()
    router_count = 0
    for candidate in router_candidates:
        if not isinstance(candidate, dict):
            continue
        name = str(candidate.get("name") or "")
        if name not in allowed or name in router_seen:
            continue
        router_seen.add(name)
        router_count += 1
        if name not in seen:
            selected.append(name)
            seen.add(name)
        if router_count >= router_limit:
            break
    return tuple(selected)


def _plan_capability_names(plan: dict | None) -> tuple[str, ...]:
    """当前计划中实际使用的工具，供复核/修订提示优先加载 Schema。"""
    nodes = plan.get("nodes") if isinstance(plan, dict) else None
    if not isinstance(nodes, dict):
        return ()
    return tuple(dict.fromkeys(
        str(node.get("capability") or "")
        for node in nodes.values()
        if isinstance(node, dict) and node.get("capability")
    ))


def _deferred_schema_summary(description: str) -> str:
    """给未命中的能力保留一句短摘要，完整描述在命中后再加载。"""
    summary = " ".join(str(description or "").split())
    sentence_end = re.search(r"[。！？.!?]", summary)
    if sentence_end:
        summary = summary[:sentence_end.end()]
    if len(summary) > _DEFERRED_SCHEMA_SUMMARY_MAX_CHARS:
        summary = summary[:_DEFERRED_SCHEMA_SUMMARY_MAX_CHARS - 1].rstrip() + "…"
    return summary


def _format_capabilities_schema(
    visible: tuple[str, ...] | None = None,
    schema_candidates: tuple[str, ...] | None = None,
) -> str:
    """格式化 Planner 可见 capability 的 schema 为 prompt 用。

    注：依赖 tool_registry 保留在 planner.py 而非 prompts/planner.py
    是为了避免循环导入（prompts 不能反向依赖 backend.agent）。
    清单来源是 manifest 派生（多域隔离 M5/E9）：routed:false 内部能力
    不再渲染进 prompt——此前取 tool_registry 全量 17 个，Planner 能选到
    email.watch 这类内部长轮询能力。

    `visible` 传入 `_authorized_visible_capabilities` 的结果（产品授权
    过滤后）——未传时退回 manifest 全量可见集（仅供离线/单测）。
    """
    visible_names = tuple(
        visible if visible is not None else _planner_visible_capabilities()
    )
    candidate_set = (
        set(visible_names) if schema_candidates is None
        else set(schema_candidates) & set(visible_names)
    )
    ordered_names = list(visible_names)
    if schema_candidates is not None:
        ordered_names = [
            name for name in schema_candidates if name in candidate_set
        ] + [name for name in visible_names if name not in candidate_set]

    lines = []
    deferred = []
    for cap_name in ordered_names:
        schema = tool_registry.get_schema(cap_name)
        if not schema:
            continue
        if cap_name not in candidate_set:
            description = _deferred_schema_summary(schema.get("description"))
            deferred.append(f"- {cap_name}: {description}")
            continue
        lines.append(f"### {cap_name}")
        lines.append(f"描述: {schema['description']}")
        lines.append("参数:")
        lines.append(format_params_schema(schema['params']))
        if "示例" in schema:
            lines.append(f"示例: {json.dumps(schema['示例'], ensure_ascii=False)}")
        lines.append("")
    if deferred:
        lines.append("## 其他可用能力（只展示名称和摘要，参数 Schema 按需加载）")
        lines.extend(deferred)
    return "\n".join(lines)


def _format_capabilities_schema_for_context(
    visible: tuple[str, ...],
    router_candidates: list[dict] | None,
    *,
    plan: dict | None = None,
) -> str:
    """复核/修订时复用 Planner 的延迟加载规则。"""
    if not isinstance(router_candidates, list):
        router_candidates = []
    from backend.config import TOOL_SELECTOR_MAX_CANDIDATES

    schema_candidates = _schema_candidate_names(
        visible,
        router_candidates,
        top_k=TOOL_SELECTOR_MAX_CANDIDATES,
        pinned_names=_plan_capability_names(plan),
    )
    return _format_capabilities_schema(
        visible,
        schema_candidates if len(visible) > 20 else None,
    )


def _format_schema_overview() -> str:
    """库表概览：从 schema_config（静态配置单一事实源，G2）派生。

    替代 v1 模板硬编码「15 张表」——schema 演进后 prompt 自动跟（此前
    硬编码与实际 18 表漂移，planner 天天在被喂过期事实）。读的是静态
    dict 不是运行时 DB 连接，不违反「Planner 禁调 DB」（禁的是查询）。
    """
    from backend.sql.data.schema_config import SCHEMA_CONFIG

    tables: dict = SCHEMA_CONFIG.get("tables", {})
    by_schema: dict[str, list[str]] = {}
    for full_name, meta in tables.items():
        schema, _, table = str(full_name).partition(".")
        desc = str((meta or {}).get("description", "")).strip().rstrip("。")
        by_schema.setdefault(schema, []).append(f"{table}({desc})" if desc else table)
    lines = [
        f"业务库共 {len(tables)} 张表、{len(by_schema)} 个 schema，"
        "表名均为 schema.table 形式："
    ]
    for schema in sorted(by_schema):
        lines.append(f"  {schema}: " + "、".join(by_schema[schema]))
    return "\n".join(lines)


def _render_planner_system_prompt(
    *,
    schema_overview: str,
    capabilities_schema: str,
    output_example: str,
    cap_example: str,
) -> str:
    """渲染 Planner 模板，并追加代码固定的工具数据边界。"""
    from backend.prompts.service import prompt_service

    try:
        rendered = prompt_service.render_sync(
            "planner.system",
            schema_overview=schema_overview,
            capabilities_schema=capabilities_schema,
            output_example=output_example,
            # v1 DB 模板仍引用 cap_example；v2 已由 output_example 内嵌。
            # renderer 按模板实际所需取变量，v1/v2 同一调用并存。
            cap_example=cap_example,
        ).text
    except Exception:
        from backend.prompts.planner import PLANNER_SYSTEM

        rendered = PLANNER_SYSTEM.format(
            schema_overview=schema_overview,
            capabilities_schema=capabilities_schema,
            output_example=output_example,
            cap_example=cap_example,
        )
    return append_mcp_untrusted_data_policy(rendered)


def planner_node(state: dict) -> dict:
    """
    输入 state.question，输出 state.plan。

    产出:
        plan = {
            "nodes": {"1": {...}, "2": {...}},
            "edges": {"3": ["1", "2"]}
        }

    2026-08-11: 接收 Router candidates hint（state.route_decision.candidates）
    作为 hint 注入 prompt，让 LLM 倾向使用这些 capability。
    """
    question = state.get("question", "")
    kb_id = state.get("kb_id", "default")
    evaluation_mode = bool(state.get("_evaluation_mode"))

    if not question:
        logger.warning("[Planner] 空问题，返回空 plan")
        result = {"plan": {"nodes": {}, "edges": {}}}
        if evaluation_mode:
            result["_planner_evaluation"] = {
                "status": "success",
                "source": "empty_input",
                "actual_plan": {"nodes": [], "edges": {}},
            }
        return result

    # 可信产品/域（执行门同取值链：request_context 投影 → state 平铺 →
    # internal），决定授权可见集与缓存隔离
    from backend.core.product_context import product_id_from_state
    product_id = product_id_from_state(state)
    domain = str(state.get("domain") or "")
    visible = _authorized_visible_capabilities(product_id, domain)

    # ── 2026-08-11: Router candidates hint ──
    router_decision = state.get("route_decision") or {}
    router_candidates = (
        router_decision.get("candidates", [])
        if isinstance(router_decision, dict) else []
    )
    if not isinstance(router_candidates, list):
        router_candidates = []
    from backend.config import TOOL_SELECTOR_MAX_CANDIDATES

    schema_candidates = _schema_candidate_names(
        visible,
        router_candidates,
        top_k=TOOL_SELECTOR_MAX_CANDIDATES,
    )
    defer_schemas = len(visible) > 20
    if defer_schemas:
        selected_names = set(schema_candidates)
        router_candidates = [
            candidate for candidate in router_candidates
            if isinstance(candidate, dict)
            and candidate.get("name") in selected_names
        ]
    router_hint_text = ""
    if router_candidates:
        caps_text = ", ".join(
            f"{c['name']}({float(c.get('score') or 0):.2f})"
            for c in router_candidates if isinstance(c, dict)
        )
        if caps_text:
            router_hint_text = (
                f"\n\n【Router 建议】以下能力可能相关（仅供参考，可扩展）：{caps_text}"
            )

    # ── P2 性能优化：缓存命中 → 跳过 LLM ──
    from backend.prompts.service import prompt_service
    prompt_version = prompt_service.get_version_for_cache_key("planner.system")
    cached = None
    if not evaluation_mode:
        cached = _planner_cache.get_json(
            _cache_key(question, kb_id, product_id, domain, prompt_version))
    if cached is not None:
        cached_nodes = cached.get("nodes") if isinstance(cached, dict) else None
        cached_raw_nodes = (
            list(cached_nodes.values()) if isinstance(cached_nodes, dict)
            else cached_nodes
        )
        cached_contract = {
            "nodes": cached_raw_nodes,
            "edges": cached.get("edges") if isinstance(cached, dict) else None,
        }
        cached_errors = _validate_plan_contract(
            cached_contract, allowed=set(visible))
        if not isinstance(cached_nodes, dict):
            cached_errors.append("cached nodes must be a normalized object")
        elif any(
            not isinstance(node, dict) or str(step_id) != node.get("step_id")
            for step_id, node in cached_nodes.items()
        ):
            cached_errors.append("cached node keys must match step IDs")
        if isinstance(cached, dict) and set(cached) != {"nodes", "edges"}:
            cached_errors.append("cached plan contains unsupported fields")
        if not cached_errors and cached_raw_nodes:
            logger.info(f"[Planner] 缓存命中 → {len(cached_raw_nodes)} 节点")
            return {"plan": cached}
        logger.warning("[Planner] 缓存计划契约无效，重新请求模型")

    capabilities_schema = _format_capabilities_schema(
        visible,
        schema_candidates if defer_schemas else None,
    )
    if defer_schemas:
        full_schema_count = sum(
            1 for name in schema_candidates if name in set(visible)
        )
        logger.info(
            "[Planner] 按需加载能力 Schema: authorized=%s full=%s chars=%s",
            len(visible), full_schema_count, len(capabilities_schema),
        )
    cap_example = visible[0] if visible else "rag.search"
    schema_overview = _format_schema_overview()
    output_example = build_output_example(cap_example)

    prompt = _render_planner_system_prompt(
        schema_overview=schema_overview,
        capabilities_schema=capabilities_schema,
        output_example=output_example,
        cap_example=cap_example,
    )
    user_msg = f"用户问题: {question}{router_hint_text}\n\n请输出 JSON:"

    logger.info(f"[Planner] 分析问题: {question[:80]}...")

    try:
        from backend.config import PLANNER_LLM_MAX_TOKENS
        resp = llm.invoke([
            ("system", prompt),
            ("human", user_msg),
        ], max_tokens=PLANNER_LLM_MAX_TOKENS)

        if evaluation_mode:
            from backend.infra.llm.proxy import is_degraded_response

            if is_degraded_response(resp):
                metadata = getattr(resp, "additional_kwargs", {}) or {}
                error_type = str(metadata.get("llm_error_type") or "provider_error")
                return {
                    "plan": {"nodes": {}, "edges": {}},
                    "_planner_evaluation": {
                        "status": "error",
                        "source": "provider_degradation",
                        "error_category": "provider",
                        "error_code": error_type,
                    },
                }
        content = resp.content.strip()

        # 提取 JSON（现在直接返回 dict）
        plan = _extract_json(content)

        contract_errors = _validate_plan_contract(plan, allowed=set(visible))
        if contract_errors:
            if evaluation_mode:
                return {
                    "plan": {"nodes": {}, "edges": {}},
                    "_planner_evaluation": {
                        "status": "invalid_output",
                        "source": "model",
                        "error_category": "contract_violation",
                        "errors": contract_errors,
                    },
                }
            logger.warning("[Planner] 模型输出不符合计划契约，使用安全兜底")
            fallback = _with_kb_scope(
                _fallback_plan(question, rag_allowed="rag.search" in visible),
                kb_id,
            )
            return {
                "plan": fallback,
            }

        model_plan_empty = not plan["nodes"]

        # 校验（叠加当前请求授权集：LLM 输出不得保留越权能力）
        plan = _normalize_plan(plan, allowed=set(visible))
        # 评测必须使用策略修正前的模型计划；下方过滤/补全会原地修改节点。
        model_plan = copy.deepcopy(plan)

        # 后置规则过滤器：非知识类问题强制移除冗余 RAG 步骤
        plan = _filter_plan(plan, question)

        # 知识类问题强制补 RAG：如果问题含知识库关键词但 Planner 未创建 RAG 步骤
        plan = _ensure_knowledge_step(plan, question,
                                      rag_allowed="rag.search" in visible)

        node_count = len(plan.get("nodes", {}))
        edge_count = len(plan.get("edges", {}))
        logger.info(f"[Planner] 计划生成(product={product_id}): "
                    f"{node_count} 个节点, {edge_count} 条依赖")

        # 兜底：空计划 → 自动添加 search_knowledge 步骤
        used_fallback = model_plan_empty or not plan.get("nodes")
        if not plan.get("nodes"):
            plan = _with_kb_scope(
                _fallback_plan(question, rag_allowed="rag.search" in visible),
                kb_id,
            )
            logger.info("[Planner] 空计划，使用兜底 RAG 步骤")

        # KB 隔离：为所有 search_knowledge 步骤注入 kb_id
        plan = _with_kb_scope(plan, kb_id)
        runtime_adjusted = plan != model_plan

        # 只缓存通过严格校验且由模型生成非空的完整计划。
        if not evaluation_mode and not used_fallback and plan.get("nodes"):
            _planner_cache.set_json(
                _cache_key(question, kb_id, product_id, domain, prompt_version),
                plan)

        result = {"plan": plan}
        if evaluation_mode:
            result["_planner_evaluation"] = {
                "status": "fallback" if used_fallback else "success",
                "source": (
                    "runtime_policy" if model_plan_empty and plan.get("nodes")
                    else "runtime_fallback" if used_fallback
                    else "model"
                ),
                "error_category": "empty_model_plan" if used_fallback else "",
                "runtime_adjusted": runtime_adjusted,
                "actual_plan": {
                    "nodes": list(model_plan.get("nodes", {}).values()),
                    "edges": model_plan.get("edges", {}),
                },
            }
        return result

    except json.JSONDecodeError as e:
        logger.error("[Planner] JSON 解析失败: %s", type(e).__name__)
        logger.info("[Planner] 使用兜底 RAG 步骤")
        if evaluation_mode:
            return {
                "plan": {"nodes": {}, "edges": {}},
                "_planner_evaluation": {
                    "status": "invalid_output",
                    "source": "model",
                    "error_category": "output_parse",
                    "errors": ["model output is not valid JSON"],
                },
            }
        return {"plan": _with_kb_scope(
            _fallback_plan(question, rag_allowed="rag.search" in visible), kb_id)}
    except Exception as e:
        logger.error(f"[Planner] 规划失败: {e}")
        logger.info("[Planner] 使用兜底 RAG 步骤")
        if evaluation_mode:
            return {
                "plan": {"nodes": {}, "edges": {}},
                "_planner_evaluation": _planner_evaluation_error(e),
            }
        return {"plan": _with_kb_scope(
            _fallback_plan(question, rag_allowed="rag.search" in visible), kb_id)}


# =====================================================
# JSON 提取（P1-14：统一收敛到 backend.shared.json_extractor）
# =====================================================

# 解析/规范化工具已抽离到 plan_utils（断开 critique→planner 循环导入）；
# 保留原模块别名，兼容外部对 planner._extract_json 的 patch
from backend.agents.planner.plan_utils import extract_json as _extract_json
from backend.agents.planner.plan_utils import normalize_plan as _normalize_plan
from backend.agents.planner.plan_utils import validate_plan_contract as _validate_plan_contract


def _planner_evaluation_error(error: Exception) -> dict:
    """把 Live 评测异常归为稳定类别，避免落盘原始异常或敏感内容。"""
    from backend.context_budget.errors import ContextBudgetExceededError
    from backend.infra.llm.budget import RequestBudgetExceeded
    from backend.infra.llm.error_taxonomy import ModelProviderError

    if isinstance(error, ContextBudgetExceededError):
        category, code = "context_budget", error.code
    elif isinstance(error, RequestBudgetExceeded):
        category, code = "budget", error.code
    elif isinstance(error, ModelProviderError):
        category, code = "provider", error.error_type
    elif isinstance(error, TimeoutError):
        category, code = "timeout", "timeout"
    else:
        category, code = "runtime", type(error).__name__
    return {
        "status": "error",
        "source": "runtime",
        "error_category": category,
        "error_code": code,
    }


# =====================================================
# 计划过滤器
# =====================================================

def _filter_plan(plan: dict, question: str) -> dict:
    """
    后置规则过滤器：移除 SQL+ 计划中冗余的 search_knowledge 步骤。

    只过滤"混合计划"（SQL + RAG），不触碰纯知识检索计划（RAG-only）。
    RAG-only 说明 Planner 判断该问题无法用数据库回答，必须走知识库。
    """
    nodes = plan.get("nodes", {})
    edges = plan.get("edges", {})

    has_sql = any(
        n.get("capability") == "sql.query"
        for n in nodes.values()
    )

    # RAG-only 计划（无 SQL）→ 保留
    if not has_sql:
        return plan

    # 问题明确包含知识库关键词 → 保留 RAG
    if is_knowledge_question(question):
        return plan

    # 找出所有 rag.search 步骤
    rag_steps = [
        sid for sid, node in nodes.items()
        if node.get("capability") == "rag.search"
    ]

    if not rag_steps:
        return plan

    # 移除 RAG 步骤
    for sid in rag_steps:
        del nodes[sid]
        logger.info(f"[Planner] 后置过滤: 移除无关 RAG 步骤 step={sid}（问题不含知识库关键词）")

    # 清理 edges 中对已移除步骤的引用
    cleaned_edges = {}
    for target, deps in edges.items():
        if target in rag_steps:
            continue
        cleaned_deps = [d for d in deps if d not in rag_steps]
        if cleaned_deps:
            cleaned_edges[target] = cleaned_deps

    # 如果 report.generate 的依赖全部被移除，移除该 report 步骤的依赖声明
    for sid, node in nodes.items():
        if node.get("capability") == "report.generate":
            remaining_deps = cleaned_edges.get(sid, [])
            if not remaining_deps and sid in edges:
                del cleaned_edges[sid]

    return {"nodes": nodes, "edges": cleaned_edges}


def _ensure_knowledge_step(plan: dict, question: str,
                           rag_allowed: bool = True) -> dict:
    """
    知识类问题强制补 RAG：如果问题明确涉及知识库内容，但 Planner 未生成 RAG 步骤，自动补充。
    解决小模型 Planner 将知识类问题误路由到 SQL 的问题。

    `rag_allowed=False`（rag.search 不在当前产品授权可见集）时不注入——
    同 _fallback_plan，补步骤不得越过产品授权。
    """
    if not rag_allowed or not is_knowledge_question(question):
        return plan

    nodes = plan.get("nodes", {})
    has_rag = any(
        n.get("capability") == "rag.search"
        for n in nodes.values()
    )
    if has_rag:
        return plan

    # 找最大 step_id 数字，插入新步骤
    max_id = 0
    for sid in nodes:
        try:
            max_id = max(max_id, int(sid))
        except ValueError:
            pass

    new_id = str(max_id + 1)
    nodes[new_id] = {
        "step_id": new_id,
        "capability": "rag.search",
        "description": f"检索: {question[:50]}",
        "params": {"question": question},
    }
    logger.info(f"[Planner] 知识类问题强制补 RAG step={new_id}")
    return plan


def _fallback_plan(question: str, rag_allowed: bool = True) -> dict:
    """空计划时的兜底：自动走知识库检索。

    `rag_allowed=False`（rag.search 不在当前产品授权可见集）时退空计划——
    兜底不得注入执行期会被 product 门拒绝的步骤。
    """
    if not rag_allowed:
        return {"nodes": {}, "edges": {}}
    return {
        "nodes": {
            "1": {
                "step_id": "1",
                "capability": "rag.search",
                "description": f"检索: {question[:50]}",
                "params": {"question": question},
            }
        },
        "edges": {},
    }


def _with_kb_scope(plan: dict, kb_id: str) -> dict:
    """确保模型计划和所有运行时兜底都绑定当前知识库。"""
    for node in plan.get("nodes", {}).values():
        if node.get("capability") == "rag.search":
            node.setdefault("params", {})
            node["params"]["kb_id"] = kb_id
    return plan
