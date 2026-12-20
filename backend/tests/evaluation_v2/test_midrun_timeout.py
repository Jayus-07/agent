from copy import deepcopy

from celery.exceptions import SoftTimeLimitExceeded
import pytest

from backend.evaluation import (
    corpus_snapshots,
    managed_execution,
    managed_tasks,
    storage,
)
from backend.evaluation.models import EvalResult
from backend.evaluation_v2 import runner, runtime_environment


@pytest.mark.parametrize("timeout_point", ["before_second", "during_second"])
def test_rag_soft_timeout_keeps_only_completed_cases_without_quality_gate(
    monkeypatch, timeout_point,
):
    run_id = "cfa8e533-2a54-474b-9b55-50a5e4c06a27"
    first_id = "b4be08b0-76ae-45ce-a389-8dbe8a1f6f38"
    second_id = "2f92e3c3-93f2-4f54-a4a9-7541c2b8de43"
    refs = [
        {"case_id": case_id, "case_revision": 1, "content_hash": case_id}
        for case_id in (first_id, second_id)
    ]
    definition = {
        "module": "rag",
        "suite_hash": "suite",
        "dataset_hash": "dataset",
        "cases": [
            {**item, "revision_hash": item["content_hash"]} for item in refs
        ],
    }
    row = {
        "run_id": run_id,
        "job_status": "running",
        "suite_version_id": "suite",
        "artifact_uri": "rag-snapshot:isolated",
        "corpus_hash": "a" * 64,
        "kb_id": "kb-1",
        "total_cases": 2,
        "completed_cases": 0,
        "passed_cases": 0,
        "snapshot_json": {
            "suite_hash": "suite",
            "dataset_hash": "dataset",
            "evaluation_mode": "offline",
            "cases": refs,
        },
    }
    started = []
    results = {}
    events = []
    decisions = []

    def get_run(tenant, selected):
        assert (tenant, selected) == ("default", run_id)
        return deepcopy(row)

    def append(tenant, actor, selected, rows):
        assert (tenant, actor, selected) == (
            "default", "user:eval-admin", run_id
        )
        events.append("append")
        results.update({item["case_id"]: item for item in rows})

    def terminate(tenant, actor, selected, **decision):
        assert (tenant, actor, selected) == (
            "default", "user:eval-admin", run_id
        )
        decisions.append(decision)
        if partial := decision.get("partial_results"):
            append(tenant, actor, selected, partial)
        events.append("terminate")
        row.update(
            job_status=decision["status"],
            gate_verdict=decision["verdict"],
            invalid_reason=decision["invalid_reason"],
            completed_cases=len(results),
            passed_cases=sum(
                item["status"] == "pass" for item in results.values()
            ),
        )

    def boundary(case_id=None):
        if case_id == second_id and timeout_point == "before_second":
            raise SoftTimeLimitExceeded("synthetic soft time limit")

    def execute_binding(binding_id, _actor, *, run_id, boundary, **_kwargs):
        assert binding_id == "isolated-binding"
        for case_id in (first_id, second_id):
            boundary(case_id)
            started.append(case_id)
            if case_id == second_id and timeout_point == "during_second":
                raise SoftTimeLimitExceeded("synthetic soft time limit")
            callback_var = managed_tasks.case_result_observer
            callback = callback_var.get()
            if callback:
                sample = EvalResult(
                    case_id=case_id,
                    module="rag",
                    status="pass",
                    expected={},
                    actual={"generated_answer": "测试答案"},
                    metrics={"recall@5": 1},
                )
                callback(run_id, sample, False)

    def missing_report(_run_id):
        raise FileNotFoundError

    monkeypatch.setattr(runner.repository, "get_run", get_run)
    monkeypatch.setattr(runner.repository, "get_run_definition", lambda *_: definition)
    monkeypatch.setattr(runner.repository, "set_run_status", lambda *_a, **_kw: None)
    monkeypatch.setattr(runner.repository, "append_run_results", append)
    monkeypatch.setattr(runner.repository, "terminate_run_with_gate", terminate)
    monkeypatch.setattr(
        runner.repository,
        "complete_run_with_gate",
        lambda *_a, **_kw: events.append("quality"),
    )
    monkeypatch.setattr(
        runtime_environment,
        "assert_runtime_environment",
        lambda *_: None,
    )
    monkeypatch.setattr(runner, "_refresh_model_registry", lambda: None)
    monkeypatch.setattr(runner, "_legacy_dataset", lambda *_: "isolated-binding")
    monkeypatch.setattr(
        corpus_snapshots,
        "load",
        lambda _: {"content_hash": "a" * 64, "kb_id": "kb-1"},
    )
    monkeypatch.setattr(managed_execution, "execute_binding", execute_binding)
    monkeypatch.setattr(storage, "load_report", missing_report)

    with pytest.raises(SoftTimeLimitExceeded):
        runner.execute_run(
            run_id,
            tenant_id="default",
            actor="user:eval-admin",
            boundary=boundary,
        )

    assert started == (
        [first_id] if timeout_point == "before_second" else [first_id, second_id]
    )
    assert len(decisions) == 1
    assert decisions[0]["status"] == "failed"
    assert decisions[0]["invalid_reason"] == "timeout"
    assert decisions[0]["verdict"] == "INVALID"
    assert decisions[0]["reasons"] == [{"code": "timeout"}]
    assert [item["case_id"] for item in decisions[0]["partial_results"]] == [first_id]
    assert list(results) == [first_id]
    assert (row["job_status"], row["completed_cases"], row["passed_cases"]) == (
        "failed", 1, 1
    )
    assert results[first_id]["scores"]["recall@5"] == 1
    assert events == ["append", "terminate"]
    assert "quality" not in events
