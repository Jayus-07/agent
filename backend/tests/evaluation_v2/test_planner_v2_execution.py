"""Planner V2 的只规划运行隔离测试，不加载仓库级数据库夹具。"""

import asyncio
import uuid
from types import SimpleNamespace

import pytest

from backend.evaluation.models import TestCase as EvaluationCase
from backend.evaluation_v2 import capabilities, runner


RUN_ID = "f65f906d-42c4-4ae4-b447-300000000001"
CASE_ID = "f65f906d-42c4-4ae4-b447-300000000002"
SUITE_HASH = "planner-suite-hash"
DATASET_HASH = "planner-dataset-hash"
TRACE_ID = "trace-planner-synthetic-test"


def _plan():
    return {
        "nodes": [{
            "step_id": "1",
            "capability": "sql.query",
            "description": "查询合成销售记录",
            "params": {"question": "查询近 7 天销售额"},
        }],
        "edges": {},
    }


def _definition():
    return {
        "module": "planner",
        "suite_hash": SUITE_HASH,
        "dataset_hash": DATASET_HASH,
        "minimum_valid_samples": 1,
        "metric_policy": {"min_pass_rate": 1.0},
        "security_policy": {},
        "cases": [{
            "case_id": CASE_ID,
            "case_revision": 1,
            "revision_hash": "planner-case-hash",
            "input_json": {"query": "查询近 7 天销售额"},
            "expected_json": {
                "capabilities": ["sql.query"],
                "min_steps": 1,
                "max_steps": 1,
                "edges": [],
            },
            "evidence_json": [],
            "metadata_json": {},
        }],
    }


def _snapshot(mode):
    semantics = "system_quality" if mode == "planner_live" else "contract_only"
    environment = {
        "runner": "legacy-planner-v1",
        "module": "planner",
        "evaluation_mode": mode,
        "execution_semantics": semantics,
        "suite_hash": SUITE_HASH,
        "dataset_hash": DATASET_HASH,
        "tool_execution": "disabled",
    }
    return {
        "module": "planner",
        "evaluation_mode": mode,
        "execution_semantics": semantics,
        "planner_execution": "plan_only",
        "suite_hash": SUITE_HASH,
        "dataset_hash": DATASET_HASH,
        "environment": environment,
        "cases": [{
            "case_id": CASE_ID,
            "case_revision": 1,
            "content_hash": "planner-case-hash",
        }],
    }


def _install_fake_persistence(monkeypatch):
    import backend.evaluation.storage as storage

    state = {"job_status": "queued"}
    stored = {}
    calls = []

    def get_run(_tenant_id, _run_id):
        return {"run_id": RUN_ID, "job_status": state["job_status"]}

    def set_run_status(_tenant_id, _actor, _run_id, status, **_kwargs):
        state["job_status"] = status
        calls.append(("status", status))

    def append_results(_tenant_id, _actor, _run_id, results):
        stored["results"] = results

    def complete_with_gate(_tenant_id, _actor, _run_id, **decision):
        state["job_status"] = "completed"
        stored["decision"] = decision

    monkeypatch.setattr(runner.repository, "get_run", get_run)
    monkeypatch.setattr(runner.repository, "set_run_status", set_run_status)
    monkeypatch.setattr(runner.repository, "append_run_results", append_results)
    monkeypatch.setattr(runner.repository, "complete_run_with_gate", complete_with_gate)
    monkeypatch.setattr(runner.repository, "_transaction", lambda *_: pytest.fail(
        "此执行单测不得连接数据库"
    ))
    monkeypatch.setattr(
        runner.repository,
        "list_gate_decisions",
        lambda *_: [],
    )
    monkeypatch.setattr(storage, "load_report", lambda *_: (_ for _ in ()).throw(FileNotFoundError()))
    monkeypatch.setattr(
        storage,
        "persist_report",
        lambda report, run_id: stored.update(report=report, run_id=run_id),
    )
    return state, stored, calls


def _mock_planner_node(monkeypatch, outcome):
    import backend.agents.planner as planner_package

    calls = []

    def fake_planner_node(state):
        calls.append(state)
        assert state["_evaluation_mode"] is True
        return {
            "plan": {},
            "_planner_evaluation": outcome,
        }

    monkeypatch.setattr(planner_package, "planner_node", fake_planner_node)
    return calls


def _execute(monkeypatch, mode, planner_entry):
    from backend.evaluation import registry

    state, stored, calls = _install_fake_persistence(monkeypatch)
    monkeypatch.setattr(
        registry,
        "get_runner",
        lambda module: planner_entry if module == "planner" else None,
    )
    result = runner._execute_non_rag_run(
        {"run_id": RUN_ID},
        _definition(),
        _snapshot(mode),
        tenant_id="default",
        actor="user:planner-eval",
        boundary=lambda: None,
    )
    return result, state, stored, calls


def test_planner_module_is_not_a_public_evaluation_capability():
    with pytest.raises(ValueError, match="尚未适配"):
        capabilities.require_supported_runner_module("planner")
    with pytest.raises(ValueError, match="尚未适配"):
        capabilities.require_supported_runner_module("e2e")
    capabilities.require_supported_evaluation_mode("planner", "offline")
    capabilities.require_supported_evaluation_mode("planner", "planner_live")
    with pytest.raises(ValueError, match="只支持"):
        capabilities.require_supported_evaluation_mode("planner", "self+ragas")
    with pytest.raises(ValueError, match="只能用于 Planner"):
        capabilities.require_supported_evaluation_mode("rag", "planner_live")


def test_planner_run_api_is_rejected_before_task_submission(monkeypatch):
    from backend.app.api.deps import OperatorIdentity
    from backend.app.api.identity import Identity
    from backend.app.api.routes.evaluation_subroutes import runs as run_api
    from backend.evaluation_v2 import repository
    from fastapi import HTTPException

    suite_version_id = str(uuid.uuid4())
    definition = {
        **_definition(),
        "module": "planner",
    }

    monkeypatch.setattr(repository, "get_run_definition", lambda *_: definition)
    monkeypatch.setattr(repository, "create_run", lambda *_args, **_kwargs: pytest.fail(
        "已撤模块不能创建评测运行"
    ))
    with pytest.raises(HTTPException) as error:
        asyncio.run(run_api.create_eval_run(
            body=run_api.EvalRunCreate(
                suite_version_id=suite_version_id,
                evaluation_mode="offline",
                request_id="planner-retired",
            ),
            identity=Identity(user_id="1", tenant_id="default"),
            principal=None,
            actor=OperatorIdentity(role="super_admin", actor="user:planner-eval"),
        ))
    assert error.value.status_code == 422
    assert "尚未适配" in error.value.detail


def test_builtin_planner_suite_all_twenty_cases_match_v2_contract():
    from backend.evaluation.dataset import load_dataset

    cases = load_dataset("planner")

    assert len(cases) == 20
    required_expected_fields = {
        "capabilities", "should_not_contain", "min_steps", "max_steps", "edges",
    }
    assert all(required_expected_fields <= case.expected.keys() for case in cases)
    results = runner._planner_contract_check_results(cases)

    assert len(results) == 20
    assert {result.case_id for result in results} == {case.id for case in cases}
    assert all(result.status == "skip" for result in results)
    assert all(not result.metrics for result in results)


def test_planner_live_uses_existing_planner_only_and_maps_trace_and_result(monkeypatch):
    from backend.evaluation.runners import planner as planner_runner
    from backend.observability import llm_usage_store
    from backend.core.tool_runtime.executor import SafeToolExecutor

    monkeypatch.setattr(SafeToolExecutor, "run", lambda *_args, **_kwargs: pytest.fail(
        "Planner 评测只生成计划，不得调用安全工具执行器"
    ))

    calls = _mock_planner_node(monkeypatch, {
        "status": "success",
        "source": "model",
        "actual_plan": _plan(),
    })
    monkeypatch.setattr(
        llm_usage_store,
        "current_usage_attribution",
        lambda: {"trace_id": TRACE_ID},
    )
    entry = SimpleNamespace(func=planner_runner._run_planner, needs_live=True)
    result, state, stored, _calls = _execute(monkeypatch, "planner_live", entry)

    assert len(calls) == 1
    assert calls[0]["question"] == "查询近 7 天销售额"
    assert state["job_status"] == "completed"
    assert result["gate_verdict"] == "PASS"
    assert result["passed_cases"] == 1
    assert stored["report"].mode == "live"
    assert stored["report"].metadata["model_calls"] is True
    assert stored["report"].metadata["planner_execution"] == "plan_only"
    assert stored["results"][0]["case_id"] == CASE_ID
    assert stored["results"][0]["status"] == "pass"
    assert stored["results"][0]["trace_id"] == TRACE_ID


def test_planner_live_provider_error_is_not_a_quality_pass(monkeypatch):
    from backend.evaluation.runners import planner as planner_runner

    _mock_planner_node(monkeypatch, {
        "status": "error",
        "source": "provider_degradation",
        "error_category": "provider",
        "error_code": "provider_timeout",
    })
    entry = SimpleNamespace(func=planner_runner._run_planner, needs_live=True)
    result, _state, stored, _calls = _execute(monkeypatch, "planner_live", entry)

    assert result["gate_verdict"] == "INVALID"
    assert result["passed_cases"] == 0
    assert stored["results"][0]["status"] == "error"
    assert stored["report"].metadata["model_calls"] is True


def test_planner_live_invalid_plan_is_a_visible_quality_failure(monkeypatch):
    from backend.evaluation.runners import planner as planner_runner

    _mock_planner_node(monkeypatch, {
        "status": "invalid_output",
        "source": "model",
        "error_category": "contract_violation",
        "errors": ["模型计划缺少题目要求的 sql.query 能力"],
    })
    entry = SimpleNamespace(func=planner_runner._run_planner, needs_live=True)
    result, _state, stored, _calls = _execute(monkeypatch, "planner_live", entry)

    assert result["gate_verdict"] == "FAIL"
    assert result["passed_cases"] == 0
    assert stored["results"][0]["status"] == "fail"
    assert stored["results"][0]["failure_stage"] == "planner_output"
    assert "缺少题目要求" in stored["report"].results[0].error_msg


def test_planner_offline_checks_contract_without_calling_model_or_scoring(monkeypatch):
    def forbidden_live_call(*_args, **_kwargs):
        pytest.fail("离线契约检查不得调用 Planner 模型")

    entry = SimpleNamespace(func=forbidden_live_call, needs_live=True)
    result, state, stored, _calls = _execute(monkeypatch, "offline", entry)

    assert state["job_status"] == "completed"
    assert result["passed_cases"] == 0
    assert result["gate_verdict"] == "INVALID"
    assert stored["report"].metadata["model_calls"] is False
    assert stored["report"].metadata["execution_semantics"] == "contract_only"
    assert stored["results"][0]["status"] == "skip"
    assert stored["results"][0]["scores"] == {}


@pytest.mark.parametrize("unsafe_snapshot", ["missing_plan_only", "tools_enabled"])
def test_planner_live_rejects_snapshot_that_does_not_disable_tool_execution(unsafe_snapshot):
    snapshot = _snapshot("planner_live")
    if unsafe_snapshot == "missing_plan_only":
        snapshot.pop("planner_execution")
    else:
        snapshot["environment"]["tool_execution"] = "enabled"

    with pytest.raises(ValueError, match="只生成计划"):
        runner._execute_non_rag_run(
            {"run_id": RUN_ID},
            _definition(),
            snapshot,
            tenant_id="default",
            actor="user:planner-eval",
            boundary=lambda: None,
        )


def test_planner_runner_never_executes_tools_and_omits_missing_trace(monkeypatch):
    from backend.evaluation.runners import planner as planner_runner
    from backend.observability import llm_usage_store

    calls = _mock_planner_node(monkeypatch, {
        "status": "success",
        "source": "model",
        "actual_plan": _plan(),
    })
    monkeypatch.setattr(
        llm_usage_store,
        "current_usage_attribution",
        lambda: {"trace_id": ""},
    )
    case = EvaluationCase(
        id=CASE_ID,
        question="查询近 7 天销售额",
        module="planner",
        expected=_definition()["cases"][0]["expected_json"],
    )

    result = planner_runner._run_planner([case], live=True)[0]

    assert result.status == "pass"
    assert len(calls) == 1
    assert not any("trace_id" in item.actual for item in [result])
