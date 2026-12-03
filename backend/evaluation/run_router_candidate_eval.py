"""用真实分层 Router 检查候选召回，不使用评测集中的候选快照。

该脚本测量域分类与域内向量候选召回，不调用 Tool Selector 模型，不代表
最终工具选择成功率，也不验证请求级授权。VectorRouter 启动时可能创建或
重建 pgvector 索引，因此只允许显式指定回环主机上的 ``*_test`` / ``*_eval`` 库。

用法（项目根目录，示例指向任务专属测试库）：
    python backend/evaluation/run_router_candidate_eval.py \
        --allow-index-mutation --limit 10
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

DEFAULT_DATASET = (
    Path(__file__).parent / "datasets" / "tool_selector_eval.json"
)
REPORT_DIR = ROOT / "data" / "eval_reports"


def load_cases(path: Path) -> list[dict[str, Any]]:
    """只读取有明确目标能力的正向样本。"""
    payload = json.loads(path.read_text(encoding="utf-8"))
    cases = payload.get("test_cases")
    if not isinstance(cases, list):
        raise ValueError("评测集必须包含 test_cases 数组")
    return cases


def positive_cases(
    cases: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """过滤 no-match、optional 与缺少目标能力的样本。"""
    selected = []
    skipped: Counter[str] = Counter()
    for case in cases:
        expected = case.get("expected") or {}
        if expected.get("no_match"):
            skipped["no_match"] += 1
        elif expected.get("acceptable_capabilities"):
            skipped["optional"] += 1
        elif expected.get("capability"):
            selected.append(case)
        else:
            skipped["missing_target"] += 1
    return selected, dict(skipped)


def require_isolated_database(
    config: dict[str, Any], *, allow_index_mutation: bool,
) -> str:
    """只放行回环上的测试库，并要求显式同意 Router 可能改写索引。"""
    database = str(config.get("dbname") or "").strip().lower()
    if not database.endswith(("_test", "_eval")):
        raise ValueError(
            "Router 评测只允许 VECTOR_PGDATABASE 以 _test 或 _eval 结尾"
        )
    host = str(config.get("host") or "").strip().lower().strip("[]").rstrip(".")
    if host not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError(
            "Router 评测只允许连接回环主机上的隔离 PostgreSQL"
        )
    if not allow_index_mutation:
        raise ValueError(
            "VectorRouter 可能创建或重建索引；请显式传 --allow-index-mutation"
        )
    return database


def capability_domains() -> dict[str, str]:
    """从静态 manifest 读取正向目标能力所属域。"""
    from backend.orchestration.router.manifest import load_manifest

    return {
        capability.name: capability.domain
        for capability in load_manifest().routed_capabilities
    }


def run_case(
    case: dict[str, Any],
    *,
    router: Any,
    domains: dict[str, str],
    top_k: int,
) -> dict[str, Any]:
    """执行真实 HierarchicalRouter.route，并与标注目标比较。"""
    expected = case.get("expected") or {}
    target = str(expected.get("capability") or "")
    target_domain = domains.get(target, "")
    started = time.perf_counter()
    try:
        decision = router.route(str(case.get("query") or ""))
        if hasattr(decision, "model_dump"):
            decision = decision.model_dump()
        if not isinstance(decision, dict):
            decision = {}
        meta = decision.get("routing_meta") or {}
        candidates = [
            str(name) for name in meta.get("candidate_tools", [])
            if isinstance(name, str) and name
        ]
        target_rank = candidates.index(target) + 1 if target in candidates else None
        action = str(meta.get("domain_action") or "")
        score_type = str(meta.get("score_type") or "")
        fallback_reason = str(meta.get("fallback_reason") or "")
        reliable = (
            action == "tool_route"
            and bool(score_type)
            and not fallback_reason
            and "fallback" not in score_type.lower()
        )
        return {
            "id": case.get("id"),
            "category": case.get("category"),
            "query": case.get("query"),
            "target": target,
            "target_domain": target_domain,
            "routed_domain": str(meta.get("domain") or ""),
            "domain_action": action,
            "domain_source": str(meta.get("domain_source") or ""),
            "score_type": score_type,
            "fallback_reason": fallback_reason,
            "candidate_count": len(candidates),
            "candidate_top_k": candidates[:top_k],
            "target_rank": target_rank,
            "domain_correct": bool(
                target_domain and meta.get("domain") == target_domain
            ),
            "candidate_hit_at_k": bool(
                target_rank is not None and target_rank <= top_k
            ),
            "retrieval_reliable": reliable,
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
        }
    except Exception as exc:  # noqa: BLE001 — 报告类型，不泄漏连接/凭据细节
        return {
            "id": case.get("id"),
            "category": case.get("category"),
            "target": target,
            "target_domain": target_domain,
            "error_type": type(exc).__name__,
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
        }


def _rate(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 4) if denominator else None


def summarize(
    rows: list[dict[str, Any]], *, top_k: int, skipped: dict[str, int],
) -> dict[str, Any]:
    """汇总全量命中率、排除降级路径后的召回率和域分类准确率。"""
    reliable_rows = [row for row in rows if row.get("retrieval_reliable")]
    hits = sum(bool(row.get("candidate_hit_at_k")) for row in rows)
    reliable_hits = sum(
        bool(row.get("candidate_hit_at_k")) for row in reliable_rows
    )
    domain_checks = [row for row in rows if row.get("target")]
    domain_hits = sum(bool(row.get("domain_correct")) for row in domain_checks)
    return {
        "positive_cases": len(rows),
        "skipped_cases": skipped,
        "errors": sum("error_type" in row for row in rows),
        "fallback_or_non_tool_route": len(rows) - len(reliable_rows),
        "candidate_recall_at_k": {
            "k": top_k,
            "hits": hits,
            "total": len(rows),
            "rate": _rate(hits, len(rows)),
        },
        "candidate_recall_at_k_excluding_fallback": {
            "k": top_k,
            "hits": reliable_hits,
            "total": len(reliable_rows),
            "rate": _rate(reliable_hits, len(reliable_rows)),
        },
        "target_domain_accuracy": {
            "correct": domain_hits,
            "total": len(domain_checks),
            "rate": _rate(domain_hits, len(domain_checks)),
        },
        "score_types": dict(Counter(
            str(row.get("score_type") or "none") for row in rows
        )),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--top-k", type=int, default=3)
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--allow-index-mutation",
        action="store_true",
        help="确认只对隔离 *_test / *_eval 向量库运行，允许 Router 对账索引",
    )
    args = parser.parse_args(argv)
    if args.limit < 0 or args.top_k < 1:
        parser.error("--limit 必须非负，--top-k 必须大于 0")

    all_cases = load_cases(args.dataset)
    cases, skipped = positive_cases(all_cases)
    if args.limit:
        skipped["positive_not_run_by_limit"] = max(
            0, len(cases) - args.limit,
        )
        cases = cases[:args.limit]
    if not cases:
        parser.error("评测集没有带 expected.capability 的正向样本")

    from backend.config.database import VECTOR_PG_CONFIG

    database_name = require_isolated_database(
        VECTOR_PG_CONFIG,
        allow_index_mutation=args.allow_index_mutation,
    )
    from backend.orchestration.router.hierarchical import (
        get_hierarchical_router,
    )

    router = get_hierarchical_router()
    domains = capability_domains()
    rows = [
        run_case(case, router=router, domains=domains, top_k=args.top_k)
        for case in cases
    ]
    report = {
        "evaluation": "HierarchicalRouter actual candidate retrieval",
        "dataset": str(args.dataset),
        "dataset_rows": len(all_cases),
        "candidate_snapshots_used": False,
        "tool_selector_model_called": False,
        "authorization_evaluated": False,
        "vector_database": database_name,
        "summary": summarize(rows, top_k=args.top_k, skipped=skipped),
        "results": rows,
    }
    output_path = args.output or REPORT_DIR / (
        f"router_candidates_{time.strftime('%Y%m%d_%H%M%S')}.json"
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8",
    )
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
    print(f"报告: {output_path}")
    return 1 if report["summary"]["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
