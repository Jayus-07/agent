"""MCP Schema 与大结果上下文成本的离线基准。

用法（仓库根目录）::

    python backend/evaluation/run_mcp_context_eval.py
    python backend/evaluation/run_mcp_context_eval.py --model <已登记模型>

Schema 部分复用固定工具选择数据集的候选快照，不调用 Router 或模型；超过
20 项的目录使用当前 Planner 渲染器，并用真实 Schema 形态扩充到压力规模。
输出部分使用合成的 1000 行数据，模拟 MCP 首屏与后续分页，不连接结果数据库。
报告会写明 Token 计数器是否为估算值，不能把估算当成 Provider 实际 usage。
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import sys
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

DATASET = Path(__file__).parent / "datasets" / "tool_selector_eval.json"
REPORT_DIR = ROOT / "data" / "eval_reports"
SCHEMA_SEARCH_THRESHOLD = 20
RESULT_ROWS = 1000
RESULT_PAGE_SIZE = 20


def load_dataset(path: Path = DATASET) -> list[dict]:
    """加载现有固定工具候选集。"""
    data = json.loads(path.read_text(encoding="utf-8"))
    cases = data.get("test_cases")
    if not isinstance(cases, list) or not cases:
        raise ValueError(f"工具候选数据集为空或格式错误: {path}")
    return cases


def _expected_targets(case: dict) -> set[str] | None:
    """返回可接受候选；无匹配用例不参与召回率分母。"""
    expected = case.get("expected") or {}
    if expected.get("no_match"):
        return None
    acceptable = expected.get("acceptable_capabilities")
    if isinstance(acceptable, list) and acceptable:
        return {str(name) for name in acceptable if name}
    capability = expected.get("capability")
    return {str(capability)} if capability else None


def candidate_recall(cases: list[dict], k: int) -> dict:
    """计算固定候选快照的 Recall@K，不声称是在线 Router 召回。"""
    if k < 1:
        raise ValueError("k 必须大于 0")
    eligible = [case for case in cases if _expected_targets(case) is not None]
    hits = sum(
        bool(_expected_targets(case) & {
            str(item.get("name") or "")
            for item in (case.get("candidates") or [])[:k]
            if isinstance(item, dict)
        })
        for case in eligible
    )
    return {
        "k": k,
        "hit_cases": hits,
        "labeled_cases": len(eligible),
        "excluded_no_match_cases": len(cases) - len(eligible),
        "recall": round(hits / len(eligible), 4) if eligible else 0.0,
        "source": "数据集预置 candidates；不是在线 Router/Search 实测",
    }


def _runtime_catalog():
    """读取当前授权目录与 Planner 使用的真实描述/参数 Schema。"""
    from backend.agents.planner import planner

    visible = tuple(planner._planner_visible_capabilities())
    schemas = {
        name: planner.tool_registry.get_schema(name)
        for name in visible
    }
    schemas = {name: schema for name, schema in schemas.items() if schema}
    visible = tuple(name for name in visible if name in schemas)
    if not visible:
        raise RuntimeError("当前 Planner 没有可用于基准的授权 Schema")
    return planner, visible, schemas


def _expanded_catalog(
    visible: tuple[str, ...], schemas: dict[str, dict], target_size: int,
) -> tuple[tuple[str, ...], dict[str, dict]]:
    """复制真实 Schema 形态构成明确标记的扩容压力目录。"""
    if target_size < len(visible):
        raise ValueError(
            f"--catalog-size={target_size} 小于当前目录 {len(visible)} 项"
        )
    names = list(visible)
    expanded = dict(schemas)
    synthetic_index = 1
    sources = [name for name in visible if schemas.get(name)]
    while len(names) < target_size:
        source_name = sources[(synthetic_index - 1) % len(sources)]
        synthetic_name = f"benchmark.synthetic_{synthetic_index:03d}"
        schema = copy.deepcopy(schemas[source_name])
        description = str(schema.get("description") or source_name)
        schema["description"] = f"{description}（基准扩容样本）"
        expanded[synthetic_name] = schema
        names.append(synthetic_name)
        synthetic_index += 1
    return tuple(names), expanded


def _render_catalog(planner, names: tuple[str, ...], schemas: dict[str, dict],
                    schema_candidates: tuple[str, ...] | None) -> str:
    """用实际 Planner 渲染函数生成文本，避免基准另写一套格式规则。"""
    with patch.object(
        planner.tool_registry,
        "get_schema",
        side_effect=lambda name: schemas.get(name),
    ):
        return planner._format_capabilities_schema(names, schema_candidates)


def _token_count(text: str, model: str | None) -> int:
    from backend.context_budget.token_counter import count_tokens

    return count_tokens(text, model=model)


def _measure_schema(
    cases: list[dict], *, top_k: int, catalog_size: int, model: str | None,
) -> dict:
    from backend.context_budget.token_counter import get_counter

    planner, visible, schemas = _runtime_catalog()
    expanded_names, expanded_schemas = _expanded_catalog(
        visible, schemas, catalog_size,
    )
    actual_full_text = _render_catalog(planner, visible, schemas, None)
    actual_full_tokens = _token_count(actual_full_text, model)

    expanded_full_text = _render_catalog(
        planner, expanded_names, expanded_schemas, None,
    )
    expanded_full_tokens = _token_count(expanded_full_text, model)

    actual_effective_total = 0
    expanded_lazy_total = 0
    for case in cases:
        candidates = case.get("candidates") or []
        actual_selected = planner._planner_schema_candidate_names(
            visible, candidates, top_k=top_k,
        )
        actual_deferred = (
            actual_selected if len(visible) > SCHEMA_SEARCH_THRESHOLD else None
        )
        actual_text = _render_catalog(
            planner, visible, schemas, actual_deferred,
        )
        actual_effective_total += _token_count(actual_text, model)

        expanded_selected = planner._planner_schema_candidate_names(
            expanded_names, candidates, top_k=top_k,
        )
        expanded_text = _render_catalog(
            planner, expanded_names, expanded_schemas, expanded_selected,
        )
        expanded_lazy_total += _token_count(expanded_text, model)

    request_count = len(cases)
    actual_full_total = actual_full_tokens * request_count
    expanded_full_total = expanded_full_tokens * request_count
    actual_savings = (
        100.0 * (1 - actual_effective_total / actual_full_total)
        if actual_full_total else 0.0
    )
    expanded_savings = (
        100.0 * (1 - expanded_lazy_total / expanded_full_total)
        if expanded_full_total else 0.0
    )
    counter = get_counter(model=model)
    return {
        "dataset_cases": request_count,
        "top_k": top_k,
        "threshold": SCHEMA_SEARCH_THRESHOLD,
        "current_catalog": {
            "tool_count": len(visible),
            "full_schema_tokens_per_request": actual_full_tokens,
            "effective_schema_tokens_total": actual_effective_total,
            "full_schema_tokens_total": actual_full_total,
            "saving_percent": round(actual_savings, 2),
            "search_active": len(visible) > SCHEMA_SEARCH_THRESHOLD,
        },
        "expanded_stress_catalog": {
            "tool_count": len(expanded_names),
            "synthetic_tool_count": len(expanded_names) - len(visible),
            "full_schema_tokens_per_request": expanded_full_tokens,
            "lazy_schema_tokens_total": expanded_lazy_total,
            "full_schema_tokens_total": expanded_full_total,
            "saving_percent": round(expanded_savings, 2),
            "meets_at_least_85_percent_reference": expanded_savings >= 85.0,
        },
        "candidate_snapshot_recall": [
            candidate_recall(cases, k)
            for k in sorted({1, 2, top_k})
        ],
        "token_counter": {
            "provider": counter.provider,
            "strategy": counter.strategy,
            "estimated": counter.estimated,
            "model_argument": model or "项目默认模型/无模型时走 fallback",
        },
    }


def _sample_output() -> list[dict]:
    """生成固定 1000 行样本，字段长度保持稳定。"""
    return [
        {
            "record_id": f"TICKET-{index:05d}",
            "status": ("open", "pending", "closed")[index % 3],
            "owner": f"team-{index % 12:02d}",
            "updated_at": f"2026-11-{index % 28 + 1:02d}T12:00:00Z",
            "summary": (
                f"Synthetic support record {index:05d}: review customer request, "
                "confirm the approved business context, and document the next "
                "operational action with its current status."
            ),
        }
        for index in range(RESULT_ROWS)
    ]


def _measure_output(model: str | None) -> dict:
    from backend.core.request_context import scoped_tool_identity
    from backend.orchestration import result_refs
    from mcp_servers.output import compact_mcp_output, page_result

    payload = _sample_output()

    def fake_offload(_value, **_kwargs):
        return {
            result_refs.RESULT_REF_KEY: {
                "ref_id": "taskref_mcp_context_benchmark",
                "summary": f"list(共{RESULT_ROWS}项)",
                "row_count": RESULT_ROWS,
            }
        }

    with patch.object(result_refs, "maybe_offload", side_effect=fake_offload):
        with scoped_tool_identity(
            user_id="mcp-context-benchmark", tenant_id="mcp-context-benchmark",
        ):
            first_response = compact_mcp_output(payload)

    page_count = math.ceil(RESULT_ROWS / RESULT_PAGE_SIZE)
    reassembled = []
    for page_number in range(1, page_count + 1):
        page = page_result(
            payload, page=page_number, page_size=RESULT_PAGE_SIZE,
        )
        reassembled.extend(page.get("items") or [])
    complete = reassembled == payload

    full_tokens = _token_count(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")), model,
    )
    first_response_tokens = _token_count(
        json.dumps(first_response, ensure_ascii=False, separators=(",", ":")),
        model,
    )
    saving = 100.0 * (1 - first_response_tokens / full_tokens) if full_tokens else 0.0
    return {
        "fixture": "synthetic 1000-row result",
        "full_result_tokens": full_tokens,
        "initial_mcp_response_tokens": first_response_tokens,
        "initial_response_saving_percent": round(saving, 2),
        "meets_at_least_75_percent_reference": saving >= 75.0,
        "initial_response_item_count": len(
            first_response.get("items") or first_response.get("rows") or []
        ),
        "result_reference_returned": bool(first_response.get("result_ref")),
        "page_count": page_count,
        "reassembled_item_count": len(reassembled),
        "all_items_reassembled_without_truncation": complete,
        "storage": "模拟 maybe_offload；未连接结果数据库",
    }


def run_benchmark(
    *, dataset: Path = DATASET, top_k: int = 3,
    catalog_sizes: tuple[int, ...] = (24, 32, 100),
    model: str | None = None,
) -> dict:
    cases = load_dataset(dataset)
    if not catalog_sizes:
        raise ValueError("至少需要一个扩容目录规模")
    measurements = [
        _measure_schema(
            cases, top_k=top_k, catalog_size=size, model=model,
        )
        for size in sorted(set(catalog_sizes))
    ]
    first_measurement = measurements[0]
    schema = {
        "dataset_cases": first_measurement["dataset_cases"],
        "top_k": first_measurement["top_k"],
        "threshold": first_measurement["threshold"],
        "current_catalog": first_measurement["current_catalog"],
        "expanded_stress_profiles": [
            item["expanded_stress_catalog"] for item in measurements
        ],
        "candidate_snapshot_recall": first_measurement[
            "candidate_snapshot_recall"
        ],
        "token_counter": first_measurement["token_counter"],
    }
    output = _measure_output(model)
    return {
        "dataset": str(dataset),
        "dataset_version": json.loads(dataset.read_text(encoding="utf-8")).get("version"),
        "live_router_or_provider_called": False,
        "schema": schema,
        "output": output,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="MCP 上下文 Token 离线基准")
    parser.add_argument("--dataset", type=Path, default=DATASET)
    parser.add_argument("--top-k", type=int, default=3)
    parser.add_argument("--catalog-sizes", type=str, default="24,32,100",
                        help="逗号分隔的压力目录规模；扩充项会标记为合成")
    parser.add_argument("--model", type=str, default="",
                        help="项目已登记模型；只取本地计数策略，不调用 Provider")
    parser.add_argument("--output", type=Path, default=None,
                        help="报告 JSON 路径；默认写入 data/eval_reports/")
    args = parser.parse_args()
    if args.top_k < 1:
        parser.error("--top-k 必须大于 0")
    try:
        catalog_sizes = tuple(
            int(value.strip()) for value in args.catalog_sizes.split(",")
            if value.strip()
        )
    except ValueError:
        parser.error("--catalog-sizes 需要是逗号分隔的正整数")
    if not catalog_sizes or min(catalog_sizes) < 1:
        parser.error("--catalog-sizes 必须包含正整数")

    report = run_benchmark(
        dataset=args.dataset,
        top_k=args.top_k,
        catalog_sizes=catalog_sizes,
        model=args.model or None,
    )
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    output_path = args.output or REPORT_DIR / (
        f"mcp_context_{time.strftime('%Y%m%d_%H%M%S')}.json"
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"\n报告: {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
