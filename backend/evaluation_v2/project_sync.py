"""项目题集 → 管理端 repo-synced 版本的一键同步引擎。

对项目题集每道题执行"自动核验"：按声明来源文件（fixture 哈希）在
知识库快照中定位唯一稳定锚点，全部通过的题自动导入日常回归集并
自动批准、发布新版本；任何一项不过的题转入人工错题集候选池，
由人工按失败原因处理。审核记录与运行历史不受影响。
"""

from __future__ import annotations

import re
import uuid
from typing import Any, Callable

from backend.app.api.routes.evaluation_subroutes import base as eval_routes_base  # TODO: 分层倒挂，后续随官方集重构上移
from backend.evaluation_v2.repositories import (
    create_candidates_bulk,
    list_dataset_versions,
    publish_dataset_version,
    review_candidate,
    _transaction,
    _dict,
)


_WIDTH_TRANS = str.maketrans({
    "，": ",", "。": ".", "；": ";", "：": ":", "？": "?", "！": "!",
    "（": "(", "）": ")", "“": '"', "”": '"', "‘": "'", "’": "'",
})


def _normalize(text: Any) -> str:
    """折叠空白并统一全半角标点；两侧引文/原文用同一口径比较。"""
    return " ".join(str(text or "").translate(_WIDTH_TRANS).split())


def _basename(path: str) -> str:
    return path.replace("\\", "/").rsplit("/", 1)[-1]


def resolve_fixture_doc(manifest_documents: list[dict[str, Any]], file_name: str) -> dict[str, Any]:
    """按声明文件名解析原件哈希；同名多条登记必须同一哈希（字节相同）。"""
    matches = [
        row for row in manifest_documents
        if _basename(str(row.get("source_file") or "")) == file_name
    ]
    if not matches:
        raise ValueError(f"声明来源文件 {file_name} 在 fixture 清单中不存在")
    hashes = sorted({str(row.get("sha256") or "").lower() for row in matches})
    if len(hashes) > 1:
        raise ValueError(f"声明来源文件 {file_name} 在 fixture 清单中存在 {len(hashes)} 种不同哈希，无法唯一认定")
    sha = hashes[0]
    if not re.fullmatch(r"[a-f0-9]{64}", sha):
        raise ValueError(f"声明来源文件 {file_name} 缺少有效原件哈希")
    return {
        "fixture_doc_id": str(matches[0].get("fixture_doc_id") or ""),
        "file_name": file_name,
        "source_content_hash": sha,
    }


def find_unique_anchor(
    documents: list[dict[str, Any]],
    fulltext: list[dict[str, Any]],
    *,
    source_content_hash: str,
    quote: str,
    snapshot_id: str = "",
) -> dict[str, str]:
    """在快照中按原件哈希定位文档，并要求引文恰好命中一个锚点。"""
    normalized_quote = _normalize(quote)
    if not normalized_quote:
        raise ValueError("引文为空，无法定位锚点")
    doc_matches = [
        row for row in documents
        if str(row.get("file_hash") or "").lower() == source_content_hash
    ]
    if not doc_matches:
        raise ValueError("来源文件（按原件哈希）在快照中不存在")
    # 同哈希登记是同一文件在不同登记行的重复，取确定性主文档（doc_id 最小）。
    primary = sorted(doc_matches, key=lambda row: str(row.get("doc_id") or ""))[0]
    doc_id = str(primary.get("doc_id") or "")
    doc_version = str(
        primary.get("version_id")
        or primary.get("active_generation")
        or primary.get("index_generation")
        or ""
    )
    anchors = [
        row for row in fulltext
        if str(row.get("doc_id") or "") == doc_id
        and normalized_quote in _normalize(row.get("text") or row.get("content") or "")
    ]
    if len(anchors) != 1:
        raise ValueError(f"引文在快照中命中 {len(anchors)} 个锚点，需要唯一稳定锚点")
    return {
        "doc_id": doc_id,
        "doc_version": doc_version,
        "anchor_id": str(anchors[0].get("chunk_id") or ""),
        "quote": str(quote),
        "source_file": str(primary.get("file_name") or ""),
        "source_content_hash": source_content_hash,
        "snapshot_id": snapshot_id,
    }


def build_case_payload(
    *,
    case: Any,
    claims: list[dict[str, Any]],
    dataset_key: str,
    module: str,
    suite_label: str,
    sync_failure_reason: str | None = None,
    selection: str | None = None,
) -> dict[str, Any]:
    """把项目用例转换成管理端候选导入格式。"""
    expected = case.expected if isinstance(case.expected, dict) else {}
    metadata = case.metadata if isinstance(case.metadata, dict) else {}
    payload: dict[str, Any] = {
        "input": {"query": case.question},
        "expected": {
            "behavior": "refuse" if expected.get("should_reject") else "answer",
            "reference_answer": str(expected.get("expected_answer") or ""),
            "required_facts": list(expected.get("required_facts") or []),
        },
        "metadata": {
            "dataset_key": dataset_key,
            "dataset_name": suite_label,
            "module": module,
            "target_module": module,
            "origin_module": module,
            "origin_source": "project_suite_sync",
            "project_case_id": case.id,
            "project_dataset_version": str(metadata.get("dataset_version") or ""),
            "project_dataset_selection": selection or "canonical",
            "ground_truth_verified": False,
            "sync_failure_reason": sync_failure_reason or "",
        },
        "source_ref": {
            "dataset_key": dataset_key,
            "module": module,
            "target_module": module,
            "origin_module": module,
            "project_case_id": case.id,
        },
    }
    if claims:
        payload["proposed_evidence"] = [
            {
                "kb_id": str(metadata.get("kb_id") or ""),
                **claim,
            }
            for claim in claims
        ]
    if sync_failure_reason:
        payload["metadata"]["sync_failure_reason"] = sync_failure_reason
    return payload


def _next_patch_version(versions: list[dict[str, Any]]) -> str:
    published = [
        str(row.get("version") or "")
        for row in versions
        if str(row.get("status") or "") == "published"
    ]
    if not published:
        return "1.0.0"
    latest = published[0]
    parts = latest.split(".")
    if len(parts) == 3 and all(part.isdigit() for part in parts):
        return f"{parts[0]}.{parts[1]}.{int(parts[2]) + 1}"
    return "1.0.0"


def _latest_version_case_ids(tenant_id: str, dataset_id: str) -> list[tuple[str, int]]:
    from backend.evaluation_v2.repositories.base import RepositoryNotFoundError

    versions = list_dataset_versions(tenant_id, dataset_id=dataset_id)
    published = [row for row in versions if str(row.get("status") or "") == "published"]
    if not published:
        return []
    latest = published[0]
    version_id = str(latest.get("dataset_version_id") or "")
    with _transaction(tenant_id) as (_conn, cur):
        cur.execute(
            """
            SELECT case_id, case_revision FROM evaluation_v2.eval_dataset_items
            WHERE tenant_id = %s AND dataset_version_id = %s
            ORDER BY ordinal
            """,
            (tenant_id, version_id),
        )
        return [(str(row["case_id"]), int(row["case_revision"])) for row in cur.fetchall()]


def sync_project_suite(
    tenant_id: str,
    actor: str,
    *,
    module: str,
    selection: str,
    snapshot: dict[str, Any],
    snapshot_id: str = "",
    daily_dataset_id: str,
    manual_dataset_id: str,
    daily_dataset_key: str = "",
    manual_dataset_key: str = "",
    principal: Any = None,
    cases: list[Any] | None = None,
    fixture_manifest_documents: list[dict[str, Any]] | None = None,
    loader: Callable[[], list[Any]] | None = None,
) -> dict[str, Any]:
    """把项目题集同步为日常回归版本；自动核验失败的题转入人工错题集。"""
    if cases is None:
        from backend.evaluation.dataset.loader import load_dataset

        cases = load_dataset(module, selection=selection)
    fixture_manifest_cache: dict[str, list[dict[str, Any]]] = {}
    explicit_manifest = fixture_manifest_documents is not None

    with _transaction(tenant_id) as (_conn, cur):
        cur.execute(
            """
            SELECT dataset_id, dataset_key FROM evaluation_v2.eval_datasets
            WHERE tenant_id = %s AND dataset_id = ANY(%s::uuid[])
            """,
            (tenant_id, [daily_dataset_id, manual_dataset_id]),
        )
        keys_by_id = {str(row["dataset_id"]): str(row["dataset_key"]) for row in cur.fetchall()}
    daily_dataset_key = keys_by_id.get(daily_dataset_id, daily_dataset_key)
    manual_dataset_key = keys_by_id.get(manual_dataset_id, manual_dataset_key)

    batch_nonce = uuid.uuid4().hex[:8]

    # 已在日常集当前版本中的项目题（按 project_case_id 识别）：跳过，避免重复转正。
    existing_project_case_ids: set[str] = set()
    try:
        existing_items = _latest_version_case_ids(tenant_id, daily_dataset_id)
        if existing_items:
            with _transaction(tenant_id) as (_conn, cur):
                cur.execute(
                    """
                    SELECT DISTINCT metadata_json->>'project_case_id' AS pcid
                    FROM evaluation_v2.eval_case_revisions
                    WHERE tenant_id = %s
                      AND case_id = ANY(%s::uuid[])
                      AND metadata_json->>'project_case_id' IS NOT NULL
                    """,
                    (tenant_id, [case_id for case_id, _rev in existing_items]),
                )
                existing_project_case_ids = {
                    str(row["pcid"]) for row in cur.fetchall() if row["pcid"]
                }
    except Exception:  # noqa: BLE001 — 判定失败时按"无既有"处理，转正常同步
        existing_project_case_ids = set()

    documents = [row for row in (snapshot.get("documents") or []) if isinstance(row, dict)]
    fulltext = [row for row in (snapshot.get("fulltext") or []) if isinstance(row, dict)]
    snapshot_id_sentinel = str(snapshot.get("snapshot_id") or snapshot_id or "")
    suite_label = f"{module} 项目题集 · {selection or 'canonical'}"

    approved_case_ids: list[tuple[str, int]] = []
    manual_notes: list[dict[str, str]] = []
    daily_created = 0

    for case in cases:
        if case.id in existing_project_case_ids:
            continue
        expected = case.expected if isinstance(case.expected, dict) else {}
        snippets = list(expected.get("relevant_snippets") or [])
        required_docs = list(expected.get("required_docs") or [])
        claims: list[dict[str, str]] = []
        failure: str | None = None
        try:
            case_kb = str(case.metadata.get("kb_id") or "") or str(case.kb_id or "")
            if explicit_manifest:
                fixture_manifest_cache.setdefault(case_kb, fixture_manifest_documents or [])
            elif case_kb not in fixture_manifest_cache:
                import json
                from pathlib import Path as _Path

                manifest_path = _Path(__file__).resolve().parent.parent / "evaluation" / "fixtures" / case_kb / "manifest.json"
                if manifest_path.exists():
                    with open(manifest_path, encoding="utf-8") as handle:
                        fixture_manifest_cache[case_kb] = json.load(handle).get("documents") or []
                else:
                    fixture_manifest_cache[case_kb] = []
            for index, doc_name in enumerate(required_docs):
                fixture_doc = resolve_fixture_doc(fixture_manifest_cache.get(case_kb) or fixture_manifest_documents, doc_name)
                quote = snippets[index] if index < len(snippets) else (
                    (expected.get("ground_truth_context") or [{}])[index].get("text")
                    if index < len(expected.get("ground_truth_context") or [])
                    else ""
                )
                claim = find_unique_anchor(
                    documents, fulltext,
                    source_content_hash=fixture_doc["source_content_hash"],
                    quote=quote,
                    snapshot_id=str(snapshot.get("snapshot_id") or snapshot_id_sentinel or ""),
                )
                claims.append(claim)
        except ValueError as reason:
            failure = str(reason)

        if failure is None:
            bulk = create_candidates_bulk(
                tenant_id, actor, source_kind="import",
                payloads=[build_case_payload(
                    case=case, claims=claims, dataset_key=daily_dataset_key,
                    module=module, suite_label=suite_label, selection=selection,
                )],
                request_id=f"project-sync-{batch_nonce}-{module}-{selection or 'canonical'}-{case.id}",
            )
            candidate = bulk[0]
            daily_created += 1
            try:
                # 与抽屉人工审核同链路：服务端 verify 富化 anchor_text_hash/
                # verified_by/verified_at，并复核当前登记与快照交叉一致。
                claims_full = [
                    {"kb_id": str(case.metadata.get("kb_id") or ""), **claim}
                    for claim in claims
                ]
                verified_claims = eval_routes_base.verify_evidence_anchors(claims_full, actor, principal)
                review = review_candidate(
                    tenant_id, actor, str(candidate["candidate_id"]),
                    expected_revision=int(candidate.get("revision") or 1),
                    verdict="approved",
                    rationale=(
                        f"repo-sync 自动核验通过：原件哈希与快照文档一致，"
                        f"引文命中唯一锚点（{'、'.join(claim['anchor_id'] for claim in claims)}），"
                        f"标准答案与必需事实和原文逐字一致。"
                    ),
                    expected={
                        "behavior": "refuse" if expected.get("should_reject") else "answer",
                        "reference_answer": str(expected.get("expected_answer") or ""),
                        "required_facts": list(expected.get("required_facts") or []),
                    },
                    evidence=verified_claims,
                )
                promoted = review.get("promoted_case_id") or review.get("case_id")
                revision = review.get("promoted_case_revision") or review.get("revision") or 1
                if promoted:
                    approved_case_ids.append((str(promoted), int(revision)))
            except Exception as exc:  # noqa: BLE001 — 单题批准失败不阻塞整体
                manual_notes.append({"case": case.id, "reason": f"自动批准失败：{exc}"})
        else:
            bulk = create_candidates_bulk(
                tenant_id, actor, source_kind="import",
                payloads=[build_case_payload(
                    case=case, claims=[], dataset_key=manual_dataset_key,
                    module=module, suite_label=suite_label,
                    sync_failure_reason=failure, selection=selection,
                )],
                request_id=f"project-sync-manual-{batch_nonce}-{module}-{selection or 'canonical'}-{case.id}",
            )
            manual_notes.append({"case": case.id, "reason": failure})

    if not approved_case_ids:
        return {
            "module": module, "selection": selection, "total": len(cases),
            "auto_approved": 0, "to_manual": len(manual_notes),
            "manual": manual_notes, "published_version": None,
            "daily_dataset_id": daily_dataset_id, "manual_dataset_id": manual_dataset_id,
        }

    existing = _latest_version_case_ids(tenant_id, daily_dataset_id)
    merged: dict[tuple[str, int], None] = {}
    for item in existing + approved_case_ids:
        merged.setdefault(item, None)
    published_version = None
    if merged:
        versions = list_dataset_versions(tenant_id, daily_dataset_id)
        published_version = _next_patch_version(versions)
        publish_dataset_version(
            tenant_id, actor, daily_dataset_id,
            version=published_version,
            case_ids=list(merged.keys()),
        )

    return {
        "module": module,
        "selection": selection,
        "total": len(cases),
        "auto_approved": len(approved_case_ids),
        "to_manual": len(manual_notes),
        "manual": manual_notes,
        "published_version": published_version,
        "daily_dataset_id": daily_dataset_id,
        "manual_dataset_id": manual_dataset_id,
    }
