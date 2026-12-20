from backend.evaluation_v2.repositories import runs


def test_domain_overview_hides_case_pass_rate_when_run_gate_is_invalid(monkeypatch):
    monkeypatch.setattr(runs, "list_runs_unified", lambda *_args, **_kwargs: [{
        "module": "sql",
        "run_id": "run-sql-contract-check",
        "job_status": "completed",
        "gate_verdict": "INVALID",
        "total_cases": 1,
        "passed_cases": 1,
        "finished_at": "2026-12-09T08:47:28Z",
    }])

    result = runs.get_domain_overview("tenant-a")["sql"]

    assert result["status"] == "completed"
    assert result["total_cases"] == 1
    assert result["passed_cases"] == 1
    assert result["pass_rate"] is None
    assert result["gate_verdict"] == "INVALID"
    assert result["completed_cases"] == 0


def test_domain_overview_keeps_pass_rate_for_valid_pass_or_fail_gates(monkeypatch):
    monkeypatch.setattr(runs, "list_runs_unified", lambda *_args, **_kwargs: [
        {
            "module": "sql",
            "run_id": "run-sql-valid",
            "job_status": "completed",
            "gate_verdict": "FAIL",
            "total_cases": 2,
            "passed_cases": 1,
            "finished_at": "2026-12-09T08:47:28Z",
        },
    ])

    result = runs.get_domain_overview("tenant-a")["sql"]

    assert result["pass_rate"] == 0.5
