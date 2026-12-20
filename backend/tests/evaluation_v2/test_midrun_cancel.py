from copy import deepcopy

from backend.evaluation import corpus_snapshots, managed_execution, managed_tasks, storage
from backend.evaluation.models import EvalResult
from backend.evaluation_v2 import runner, runtime_environment
from backend.orchestration.checkpoint import TaskCancelled


def test_rag_cancel_at_second_case_boundary_keeps_first_result_without_quality_gate(monkeypatch):
    run_id = "a52d012e-59b6-467e-aad2-5a40b8337d17"
    first_id = "d21af908-53ce-4a8e-8eae-5391a7c7416a"
    second_id = "dcc7a832-7628-42cb-87c9-0f586bfa6a5c"
    refs = [{"case_id": case, "case_revision": 1, "content_hash": case}
            for case in [first_id, second_id]]
    definition = {"module": "rag", "suite_hash": "suite", "dataset_hash": "dataset",
                  "cases": [{**item, "revision_hash": item["content_hash"]} for item in refs]}
    row = {
        "run_id": run_id, "job_status": "running", "suite_version_id": "suite",
        "artifact_uri": "rag-snapshot:isolated", "corpus_hash": "a" * 64, "kb_id": "kb-1",
        "total_cases": 2, "completed_cases": 0, "passed_cases": 0,
        "snapshot_json": {"suite_hash": "suite", "dataset_hash": "dataset",
                          "evaluation_mode": "offline", "cases": refs},
    }
    started, results, events = [], {}, []

    def get_run(tenant, selected):
        assert (tenant, selected) == ("default", run_id)
        return deepcopy(row)

    def append(tenant, actor, selected, rows):
        assert (tenant, actor, selected) == ("default", "user:eval-admin", run_id)
        assert row["job_status"] == "running"
        events.append("append")
        results.update({case["case_id"]: case for case in rows})

    def terminate(tenant, actor, selected, **decision):
        assert (tenant, actor, selected) == ("default", "user:eval-admin", run_id)
        assert decision["invalid_reason"] == "cancelled"
        assert decision["verdict"] == "INVALID"
        if partial := decision.get("partial_results"):
            append(tenant, actor, selected, partial)
        events.append("terminate")
        # Test adapter models the V2 transaction's count-from-rows contract.
        row.update(job_status=decision["status"], gate_verdict=decision["verdict"],
                   completed_cases=len(results),
                   passed_cases=sum(case["status"] == "pass" for case in results.values()))

    def boundary(case_id=None):
        if case_id == second_id:
            raise TaskCancelled(run_id)

    def execute_binding(binding_id, _actor, *, run_id, boundary, **_kwargs):
        assert binding_id == "isolated-binding"
        for case in (first_id, second_id):
            boundary(case)
            started.append(case)
            callback_var = getattr(managed_tasks, "case_result_observer", None)
            callback = callback_var.get() if callback_var is not None else None
            if callback:
                sample = EvalResult(case_id=case, module="rag", status="pass", expected={},
                                    actual={"trace_id": "trace-case-1"}, metrics={"recall@5": 1})
                callback(run_id, sample, False)
                # Neither a stale other-run observation nor a case outside the snapshot is eligible.
                callback("another-run", sample.model_copy(update={"metrics": {"recall@5": 0}}), False)
                callback(run_id, sample.model_copy(update={"case_id": "outside-suite"}), False)
                callback(run_id, sample.model_copy(update={"case_id": second_id}), True)

    def missing_report(_run):
        raise FileNotFoundError

    monkeypatch.setattr(runner.repository, "get_run", get_run)
    monkeypatch.setattr(runner.repository, "get_run_definition", lambda *_: definition)
    monkeypatch.setattr(runner.repository, "set_run_status", lambda *_: None)
    monkeypatch.setattr(runner.repository, "append_run_results", append)
    monkeypatch.setattr(runner.repository, "terminate_run_with_gate", terminate)
    monkeypatch.setattr(runner.repository, "complete_run_with_gate", lambda *_a, **_kw: events.append("quality"))
    monkeypatch.setattr(runtime_environment, "assert_runtime_environment", lambda *_: None)
    monkeypatch.setattr(runner, "_refresh_model_registry", lambda: None)
    monkeypatch.setattr(runner, "_legacy_dataset", lambda *_: "isolated-binding")
    monkeypatch.setattr(corpus_snapshots, "load", lambda _: {"content_hash": "a" * 64, "kb_id": "kb-1"})
    monkeypatch.setattr(managed_execution, "execute_binding", execute_binding)
    monkeypatch.setattr(storage, "load_report", missing_report)

    result = runner.execute_run(run_id, tenant_id="default", actor="user:eval-admin", boundary=boundary)
    assert result == {"run_id": run_id, "status": "CANCELLED", "gate_verdict": "INVALID"}
    assert started == [first_id]
    assert events == ["append", "terminate"]
    assert (row["job_status"], row["completed_cases"], row["passed_cases"]) == ("cancelled", 1, 1)
    assert list(results) == [first_id]
    assert results[first_id]["scores"]["recall@5"] == 1
    assert results[first_id]["trace_id"] == "trace-case-1"
    assert not results[first_id]["artifact_uri"]  # No final report exists.


def test_partial_cancel_uses_one_transaction_and_duplicate_does_not_append(monkeypatch):
    from contextlib import contextmanager
    import pytest
    from backend.evaluation_v2.repositories import gates, runs

    class Cursor:
        status = "running"
        fail_gate = True
        decision = None
        row = None

        def execute(self, query, params):
            sql = " ".join(query.split())
            if "FOR UPDATE" in sql:
                self.row = {"job_status": self.status}
            elif "ORDER BY decided_at" in sql:
                self.row = self.decision
            elif sql.startswith("UPDATE"):
                self.status = params[0]
            elif sql.startswith("INSERT"):
                if self.fail_gate:
                    raise RuntimeError("fixture gate write failure")
                self.decision = self.row = {
                    "policy_hash": params[2], "verdict": params[3],
                    "reasons_json": [{"code": "cancelled"}],
                }

        def fetchone(self):
            return self.row

    cur = Cursor()
    tx = []
    writes = []

    @contextmanager
    def transaction(tenant):
        assert tenant == "default"
        tx.append(tenant)
        previous = cur.status, cur.decision, writes.copy()
        try:
            yield None, cur
        except Exception:
            cur.status, cur.decision, writes[:] = previous
            raise

    def append(cursor, tenant, actor, selected, rows):
        assert cursor is cur and cursor.status == "running"
        writes.append((tenant, actor, selected, rows))

    monkeypatch.setattr(gates, "_transaction", transaction)
    monkeypatch.setattr(gates, "_record_audit", lambda *_a, **_kw: None)
    monkeypatch.setattr(runs, "_append_run_results", append)
    payload = [{"case_id": "sample", "status": "pass"}]
    kwargs = dict(status="cancelled", invalid_reason="cancelled", policy_hash="a" * 64,
                  verdict="INVALID", reasons=[{"code": "cancelled"}], partial_results=payload)
    with pytest.raises(RuntimeError, match="fixture gate write failure"):
        gates.terminate_run_with_gate("default", "user", "run", **kwargs)
    assert not writes and cur.status == "running" and cur.decision is None
    cur.fail_gate = False
    for _ in range(2):
        assert gates.terminate_run_with_gate("default", "user", "run", **kwargs)["verdict"] == "INVALID"
    assert tx == ["default", "default", "default"]
    assert writes == [("default", "user", "run", payload)]
    assert cur.status == "cancelled"


def test_invalid_case_snapshot_aborts_partial_termination_before_any_write(monkeypatch):
    from contextlib import contextmanager
    import pytest
    from backend.evaluation_v2.repositories import gates

    statements = []

    class Cursor:
        row = None

        def execute(self, query, _params):
            sql = " ".join(query.split())
            statements.append(sql)
            if "FOR UPDATE" in sql:
                self.row = {"job_status": "running"}
            elif "FOR SHARE" in sql:
                self.row = {"snapshot_json": {"cases": []}}

        def fetchone(self):
            return self.row

    rollback = []

    @contextmanager
    def transaction(_tenant):
        try:
            yield None, Cursor()
        except Exception:
            rollback.append(True)
            raise

    monkeypatch.setattr(gates, "_transaction", transaction)
    with pytest.raises(ValueError):
        gates.terminate_run_with_gate(
            "default", "user", "run", status="cancelled", invalid_reason="cancelled",
            policy_hash="a" * 64, verdict="INVALID", reasons=[{"code": "cancelled"}],
            partial_results=[{"case_id": "d21af908-53ce-4a8e-8eae-5391a7c7416a", "status": "pass"}],
        )
    assert len(statements) == 2
    assert all(sql.startswith("SELECT") for sql in statements)
    assert rollback == [True]

