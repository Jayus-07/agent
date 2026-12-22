"""Tests for frozen evaluation identities and non-inferred history."""

import asyncio
import uuid
from contextlib import contextmanager

import pytest
from fastapi import HTTPException

from backend.app.api.deps import OperatorIdentity
from backend.app.api.identity import Identity
from backend.app.api.routes import evaluation_v2 as api
from backend.evaluation_v2 import repository
from backend.evaluation_v2.targets import evaluation_target_for_module


@pytest.mark.parametrize(
    ("module", "target_type", "kind"),
    [
        ("rag", "capability", "runtime"),
        ("sql", "capability", "contract_check"),
        ("cs", "capability", "contract_check"),
        ("travel", "capability", "simulation"),
        ("travel-provider", "provider", "simulation"),
    ],
)
def test_only_implemented_runner_identity_is_published(module, target_type, kind):
    assert evaluation_target_for_module(module) == {
        "id": module, "type": target_type, "version": f"legacy-{module}-v1",
        "assessment_kind": kind,
    }
    assert evaluation_target_for_module("agent-specific-id") is None


@pytest.mark.parametrize("module", ["planner", "e2e"])
def test_retired_evaluation_modules_have_no_published_target(module):
    assert evaluation_target_for_module(module) is None


@pytest.mark.parametrize("wrong_field", ["evaluation_target_id", "dataset_version_id"])
def test_stale_or_incompatible_form_is_rejected_before_task_submission(monkeypatch, wrong_field):
    dataset_version_id = uuid.uuid4()
    monkeypatch.setattr(api.repository, "get_run_definition", lambda *_args: {
        "module": "travel",
        "dataset_version_id": str(dataset_version_id),
    })

    def unexpected(*_args, **_kwargs):
        pytest.fail("invalid evaluation selection must not enqueue or reuse a run")

    monkeypatch.setattr(api.repository, "get_run_by_request", unexpected)
    wanted = {"evaluation_target_id": "travel", "dataset_version_id": dataset_version_id}
    wanted[wrong_field] = "cs" if wrong_field == "evaluation_target_id" else uuid.uuid4()
    with pytest.raises(HTTPException) as error:
        asyncio.run(api.create_eval_run(
            body=api.EvalRunCreate(suite_version_id=uuid.uuid4(), request_id="test-run-target", **wanted),
            identity=Identity(user_id="1", tenant_id="default"),
            principal=None,
            actor=OperatorIdentity(role="super_admin", actor="user:1"),
        ))
    assert error.value.status_code == 422


def test_scoped_history_filters_before_pagination_and_does_not_fetch_legacy(monkeypatch):
    captured = {}

    class Cursor:
        def execute(self, statement, params):
            captured.update(statement=statement, params=params)

        def fetchall(self):
            return [{
                "run_id": "known",
                "evaluation_target": evaluation_target_for_module("cs"),
            }]

    @contextmanager
    def transaction(tenant_id):
        assert tenant_id == "tenant-a"
        yield None, Cursor()

    def unexpected(**_kwargs):
        pytest.fail("legacy results have no frozen target, they must not be fetched for object history")

    monkeypatch.setattr(repository, "_transaction", transaction)
    monkeypatch.setattr(repository, "_fetch_ledger_runs", unexpected)
    runs = asyncio.run(api.list_runs(
        identity=Identity(user_id="alice", tenant_id="tenant-a"),
        actor=OperatorIdentity(role="admin", actor="user:alice"),
        limit=20, offset=40, include_ledger=True, evaluation_target_id="cs",
    ))
    assert [run["run_id"] for run in runs] == ["known"]
    assert "r.snapshot_json->'evaluation_target'->>'id' = %s" in captured["statement"]
    assert captured["params"] == ("tenant-a", "cs", "cs", 20, 40)


def test_compare_refuses_differing_modes_and_old_unknown_targets(monkeypatch):
    common = {
        "job_status": "completed", "gate_verdict": "PASS",
        "suite_version_id": "suite", "suite_hash": "v1",
    }
    snapshots = {
        "old": {"dataset_hash": "same", "dataset_version_id": "v1", "evaluation_mode": "offline"},
        "new": {
            "dataset_hash": "same", "dataset_version_id": "v1", "evaluation_mode": "semantic",
            "evaluation_target": evaluation_target_for_module("rag"),
        },
    }
    monkeypatch.setattr(repository, "get_run", lambda _tenant, run_id: {
        **common, "run_id": run_id, "snapshot_json": snapshots[run_id],
    })
    monkeypatch.setattr(repository, "list_run_results", lambda *_args, **_kwargs: [])
    report = repository.compare_runs("tenant-a", "old", "new")
    assert not report["comparable"]
    assert "评测方式不一致" in report["reasons"]
    assert any("未冻结评测对象" in reason for reason in report["reasons"])
