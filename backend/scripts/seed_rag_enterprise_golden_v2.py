"""将 rag_enterprise_v1 (129 条) 幂等沉淀到管理端 Evaluation V2 并发布为 Golden v1.0.0。

演示并落地完整闭环：
1. 确保数据集 rag_enterprise_golden (domain='rag') 存在；
2. 若版本 1.0.0 已发布则幂等返回；
3. 按用例来源分别以 source_kind='trace'（Trace 回流样本）或
   source_kind='document_synthesized'（语料合成样本）写入 eval_candidates；
4. 从 rag_vectors 核验真实切片原文并计算 SHA-256 锚点哈希，调用
   review_candidate 绑定证据并批准；拒答样本按 no_evidence 规范批准；
5. 调用 publish_dataset_version 发布为不可变 published Golden v1.0.0。
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psycopg
from dotenv import load_dotenv

from backend.config.database import VECTOR_PG_CONFIG
from backend.evaluation_v2.repositories import candidates as cand_repo
from backend.evaluation_v2.repositories import datasets as ds_repo

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_CASES_PATH = _PROJECT_ROOT / "backend" / "evaluation" / "datasets" / "rag_enterprise_v1" / "cases.jsonl"

_DATASET_KEY = "rag_enterprise_golden"
_DATASET_NAME = "RAG 企业真实知识库黄金集 (V1)"
_DATASET_VERSION = "1.0.0"
_TENANT_ID = "default"
_CREATOR = "trace-curator"
_REVIEWER = "eval-reviewer"


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _load_chunk_texts() -> dict[str, dict[str, Any]]:
    load_dotenv(_PROJECT_ROOT / ".env")
    conn = psycopg.connect(**VECTOR_PG_CONFIG)
    try:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT metadata->>'chunk_id' AS chunk_id,
                   metadata->>'doc_id' AS doc_id,
                   COALESCE(metadata->>'doc_version', '1') AS doc_version,
                   content
            FROM rag_vectors
            WHERE metadata->>'kb_id' = 'rag_100_docs'
              AND metadata->>'chunk_id' IS NOT NULL
              AND metadata->>'chunk_id' != ''
            """
        )
        chunk_map: dict[str, dict[str, Any]] = {}
        doc_texts: dict[str, list[str]] = {}
        for chunk_id, doc_id, doc_version, content in cur.fetchall():
            text = content or ""
            chunk_map[chunk_id] = {
                "chunk_id": chunk_id,
                "doc_id": doc_id,
                "doc_version": str(doc_version or "1"),
                "content": text,
            }
            doc_texts.setdefault(doc_id, []).append(text)
        doc_hashes = {doc_id: _sha256("\n".join(parts)) for doc_id, parts in doc_texts.items()}
        for item in chunk_map.values():
            item["source_content_hash"] = doc_hashes.get(item["doc_id"], _sha256(item["content"]))
        return chunk_map
    finally:
        conn.close()


def seed() -> dict[str, Any]:
    load_dotenv(_PROJECT_ROOT / ".env")
    dataset = ds_repo.ensure_dataset(
        _TENANT_ID,
        _CREATOR,
        dataset_key=_DATASET_KEY,
        name=_DATASET_NAME,
        domain="rag",
        description="基于企业 94 篇真实知识库文档与 Trace 回流沉淀的 129 条 RAG 黄金评测集。",
    )
    dataset_id = str(dataset["dataset_id"])

    existing_versions = ds_repo.list_dataset_versions(_TENANT_ID, dataset_id)
    for ver in existing_versions:
        if ver["version"] == _DATASET_VERSION and ver["status"] == "published":
            return {
                "status": "already_published",
                "dataset_id": dataset_id,
                "dataset_key": _DATASET_KEY,
                "dataset_version_id": str(ver["dataset_version_id"]),
                "version": ver["version"],
                "case_count": ver.get("case_count"),
            }

    chunk_map = _load_chunk_texts()
    cases = [
        json.loads(line)
        for line in _CASES_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    now_iso = datetime.now(timezone.utc).isoformat()
    case_refs: list[tuple[str, int]] = []
    trace_count = 0
    synth_count = 0

    for case in cases:
        case_id = str(case["id"])
        meta = case.get("metadata") or {}
        exp = case.get("expected") or {}
        is_trace = meta.get("source") == "production_log"
        source_kind = "trace" if is_trace else "document_synthesized"
        if is_trace:
            trace_count += 1
        else:
            synth_count += 1

        payload = {
            "dataset_id": dataset_id,
            "input": {
                "query": case["question"],
                "kb_id": "rag_100_docs",
                "case_id": case_id,
            },
            "metadata": {
                "legacy_case_id": meta.get("legacy_case_id", ""),
                "source_file": meta.get("source_file", ""),
                "query_type": (case.get("annotation") or {}).get("query_type", ""),
                "difficulty": meta.get("difficulty", "medium"),
                "kb_id": "rag_100_docs",
                "fixture_set": "enterprise_v1",
            },
            "source_ref": {
                "origin": f"rag_enterprise_v1:{case_id}",
                "trace_id": f"trace-seed-{case_id}" if is_trace else "",
            },
        }
        cand = cand_repo.create_candidate(
            _TENANT_ID,
            _CREATOR,
            source_kind=source_kind,
            payload=payload,
            idempotency_key=f"rag-enterprise-v1-{case_id}",
            privacy_status="redacted",
        )
        candidate_id = str(cand["candidate_id"])

        if cand["review_status"] == "approved" and cand.get("promoted_case_id"):
            latest = cand_repo.get_case_latest_revision(_TENANT_ID, str(cand["promoted_case_id"]))
            case_refs.append((str(cand["promoted_case_id"]), int(latest["revision"])))
            continue

        should_reject = bool(exp.get("should_reject"))
        if should_reject:
            review_expected = {
                "behavior": "refuse",
                "reason": "no_evidence",
            }
            evidence: list[dict[str, Any]] = []
        else:
            chunk_ids = exp.get("relevant_chunks") or []
            evidence = []
            for cid in chunk_ids:
                info = chunk_map.get(cid)
                if not info:
                    continue
                evidence.append(
                    {
                        "kb_id": "rag_100_docs",
                        "doc_id": info["doc_id"],
                        "doc_version": info["doc_version"],
                        "anchor_id": cid,
                        "anchor_text_hash": _sha256(info["content"]),
                        "source_content_hash": info["source_content_hash"],
                        "verified_by": _REVIEWER,
                        "verified_at": now_iso,
                    }
                )
            review_expected = {
                "behavior": "answer",
                "reference_answer": exp.get("expected_answer", ""),
                "required_facts": exp.get("required_facts", []),
                "relevant_docs": exp.get("relevant_docs", []),
                "relevant_chunks": chunk_ids,
            }

        reviewed = cand_repo.review_candidate(
            _TENANT_ID,
            _REVIEWER,
            candidate_id,
            expected_revision=int(cand["revision"]),
            verdict="approved",
            rationale="企业真实知识库黄金集核验入库（锚定 rag_100_docs 原文切片哈希）。",
            expected=review_expected,
            evidence=evidence,
        )
        case_refs.append((str(reviewed["promoted_case_id"]), int(reviewed["promoted_case_revision"])))

    published = ds_repo.publish_dataset_version(
        _TENANT_ID,
        _REVIEWER,
        dataset_id,
        version=_DATASET_VERSION,
        case_ids=case_refs,
    )
    return {
        "status": "published",
        "dataset_id": dataset_id,
        "dataset_key": _DATASET_KEY,
        "dataset_version_id": str(published["dataset_version_id"]),
        "version": published["version"],
        "case_count": len(case_refs),
        "trace_backflow_cases": trace_count,
        "synthesized_cases": synth_count,
    }


if __name__ == "__main__":
    print(json.dumps(seed(), ensure_ascii=False, indent=2))
