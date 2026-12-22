"""Planner 仓库题集只读导入源测试；不加载仓库级数据库夹具。"""

import json

import pytest
from fastapi import HTTPException

from backend.app.api.routes import evaluation_datasets
from backend.evaluation_v2.imports import validate_non_rag_upload


def test_planner_project_source_is_version_locked_and_preserves_all_cases():
    catalog = evaluation_datasets._catalog_item("planner")

    source = evaluation_datasets._load_project_dataset_source(
        "planner",
        catalog["dataset_version"],
        catalog["content_hash"],
    )

    cases = [json.loads(line) for line in source["content"].splitlines() if line.strip()]
    assert source["filename"] == "planner-2.0.jsonl"
    assert source["content_hash"] == catalog["content_hash"]
    assert len(cases) == 20
    assert all(case["expected"].get("capabilities") for case in cases)
    preview = validate_non_rag_upload(
        source["filename"],
        source["content"].encode("utf-8"),
        {
            "schema_version": "evaluation-v2/1.0",
            "dataset_key": "planner-project-v2",
            "name": "Planner 项目题集",
            "version": source["version"],
            "module": "planner",
        },
    )
    assert preview["valid"] is True
    assert preview["case_count"] == 20


def test_planner_project_source_rejects_stale_catalog_version_or_hash():
    catalog = evaluation_datasets._catalog_item("planner")

    with pytest.raises(HTTPException) as stale_version:
        evaluation_datasets._load_project_dataset_source(
            "planner", "1.0", catalog["content_hash"],
        )
    assert stale_version.value.status_code == 409

    with pytest.raises(HTTPException) as stale_hash:
        evaluation_datasets._load_project_dataset_source(
            "planner", catalog["dataset_version"], "0" * 64,
        )
    assert stale_hash.value.status_code == 409


def test_planner_project_source_rejects_path_like_dataset_ids():
    with pytest.raises(HTTPException) as invalid_id:
        evaluation_datasets._load_project_dataset_source(
            "..\\secrets", "2.0", "0" * 64,
        )
    assert invalid_id.value.status_code == 422
