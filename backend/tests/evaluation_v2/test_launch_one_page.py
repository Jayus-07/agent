# -*- coding: utf-8 -*-
"""一页发起（EVAL-008/009 后端定向回归）。

覆盖：对象合法性、非 RAG 拒绝在线方式、RAG 必须知识库（既有链路）、
默认方案绑定/复用、幂等复用不新建运行、super_admin 角色门槛不变。
全部为模拟级测试：仓储事务用假游标，运行链路 monkeypatch，不连数据库。
"""
import asyncio
import json
import uuid
from contextlib import contextmanager

import pytest
from fastapi import HTTPException

from backend.app.api.deps import OperatorIdentity
from backend.app.api.identity import Identity
from backend.app.api.routes.evaluation_v2 import (
    LaunchCreate,
    launch_eval_run,
    repository,
)


def _sql_definition():
    evaluator_version_id = str(uuid.uuid4())
    case_id = str(uuid.uuid4())
    return {
        "module": "sql",
        "suite_hash": "suite-hash",
        "dataset_hash": "dataset-hash",
        "dataset_version_id": str(uuid.uuid4()),
        "dataset_version": "1.0.0",
        "minimum_valid_samples": 1,
        "cases": [{
            "case_id": case_id,
            "case_revision": 1,
            "revision_hash": "case-hash",
            "metadata_json": {},
        }],
        "evaluator_versions": [{
            "evaluator_version_id": evaluator_version_id,
            "binding": "answer_quality",
        }],
        "evaluator_definitions": [{
            "evaluator_version_id": evaluator_version_id,
            "evaluator_key": "eval_center_answer_quality",
            "version": "1.0.0",
            "evaluator_kind": "deterministic",
            "rubric_hash": "a" * 64,
            "binding": "answer_quality",
            "config_json": {},
        }],
    }


def _launch_body(**overrides):
    payload = {
        "module": "sql",
        "dataset_version_id": str(uuid.uuid4()),
        "request_id": "launch-eval-001",
    }
    payload.update(overrides)
    return LaunchCreate(**payload)


def _patch_happy_run_path(monkeypatch, definition, captured):
    import backend.app.api.routes.evaluation_v2 as routes
    from backend.evaluation import managed_tasks

    monkeypatch.setattr(routes.repository, "get_run_definition", lambda *_: definition)
    monkeypatch.setattr(routes.repository, "get_run_by_request", lambda *_: None)
    monkeypatch.setattr(
        routes.repository, "create_run",
        lambda *_args, **kwargs: captured.update(kwargs) or {"run_id": kwargs["run_id"]},
    )
    monkeypatch.setattr(
        routes.repository, "get_run",
        lambda _tenant, run_id: {"run_id": run_id, "job_status": "queued"},
    )
    monkeypatch.setattr(
        managed_tasks, "submit_v2_run",
        lambda run_id, _actor: {"run_id": run_id, "status": "PENDING"},
    )


def test_launch_sql_offline_binds_default_suite_and_keeps_contract_semantics(monkeypatch):
    """SQL 一页发起：自动绑定默认方案，走既有校验，契约语义不被冒充成质量评测。"""
    import backend.app.api.routes.evaluation_v2 as routes

    dataset_version_id = str(uuid.uuid4())
    suite_version_id = str(uuid.uuid4())
    ensure_calls = []
    captured = {}

    def fake_ensure(tenant_id, actor, *, module, dataset_version_id):
        ensure_calls.append({"tenant_id": tenant_id, "module": module, "dataset_version_id": dataset_version_id})
        return {
            "suite_version_id": suite_version_id,
            "suite_id": str(uuid.uuid4()),
            "version": "1.2.0",
            "dataset_version_id": dataset_version_id,
            "reused": False,
            "case_count": 15,
        }

    monkeypatch.setattr(routes.repository, "ensure_default_suite_version", fake_ensure)
    _patch_happy_run_path(monkeypatch, _sql_definition(), captured)

    result = asyncio.run(launch_eval_run(
        body=_launch_body(
            dataset_version_id=dataset_version_id,
            request_id="launch-eval-001",
            note="验收离线规则",
        ),
        identity=Identity(user_id="1", tenant_id="default"),
        principal=None,
        actor=OperatorIdentity(role="super_admin", actor="user:1"),
    ))

    assert ensure_calls == [{
        "tenant_id": "default", "module": "sql", "dataset_version_id": dataset_version_id,
    }]
    assert result["reused"] is False
    assert captured["snapshot_json"]["source"] == "eval-center-launch"
    assert captured["snapshot_json"]["note"] == "验收离线规则"
    assert captured["snapshot_json"]["module"] == "sql"
    assert captured["snapshot_json"]["evaluation_mode"] == "offline"
    assert captured["snapshot_json"]["execution_semantics"] == "contract_only"


def test_launch_rejects_sensitive_note(monkeypatch):
    """发起原因命中脱敏规则：422 拒绝，不落入任何快照。"""
    import backend.app.api.routes.evaluation_v2 as routes

    def forbidden_ensure(*_args, **_kwargs):
        raise AssertionError("敏感发起原因不应触发方案绑定")

    monkeypatch.setattr(routes.repository, "ensure_default_suite_version", forbidden_ensure)

    with pytest.raises(HTTPException) as captured_exc:
        asyncio.run(launch_eval_run(
            body=_launch_body(request_id="launch-eval-007", note="token sk-abcdefghijklmnopqrst in note"),
            identity=Identity(user_id="1", tenant_id="default"),
            principal=None,
            actor=OperatorIdentity(role="super_admin", actor="user:1"),
        ))

    assert captured_exc.value.status_code == 422
    assert "敏感" in str(captured_exc.value.detail)


def test_launch_non_rag_rejects_online_mode_without_binding(monkeypatch):
    """非 RAG 对象不支持在线方式：显式 422，且不触发方案绑定。"""
    import backend.app.api.routes.evaluation_v2 as routes

    def forbidden_ensure(*_args, **_kwargs):
        raise AssertionError("在线方式被拒绝前不应触发默认方案绑定")

    monkeypatch.setattr(routes.repository, "ensure_default_suite_version", forbidden_ensure)

    with pytest.raises(HTTPException) as captured_exc:
        asyncio.run(launch_eval_run(
            body=_launch_body(evaluation_mode="ragas", request_id="launch-eval-002"),
            identity=Identity(user_id="1", tenant_id="default"),
            principal=None,
            actor=OperatorIdentity(role="super_admin", actor="user:1"),
        ))

    assert captured_exc.value.status_code == 422
    assert "离线" in str(captured_exc.value.detail)


def test_launch_rejects_unregistered_module(monkeypatch):
    """未登记的评测对象合法性在前置校验拒绝，不进入方案绑定。"""
    import backend.app.api.routes.evaluation_v2 as routes

    def forbidden_ensure(*_args, **_kwargs):
        raise AssertionError("未登记对象不应触发默认方案绑定")

    monkeypatch.setattr(routes.repository, "ensure_default_suite_version", forbidden_ensure)

    with pytest.raises(HTTPException) as captured_exc:
        asyncio.run(launch_eval_run(
            body=_launch_body(module="travel2", request_id="launch-eval-003"),
            identity=Identity(user_id="1", tenant_id="default"),
            principal=None,
            actor=OperatorIdentity(role="super_admin", actor="user:1"),
        ))

    assert captured_exc.value.status_code == 422


def test_launch_rag_requires_kb_through_existing_validation(monkeypatch):
    """RAG 一页发起缺知识库：复用既有发起链路的 422 校验，不放松。"""
    import backend.app.api.routes.evaluation_v2 as routes

    rag_definition = _sql_definition()
    rag_definition["module"] = "rag"

    def fake_ensure(*_args, **_kwargs):
        return {
            "suite_version_id": str(uuid.uuid4()),
            "suite_id": str(uuid.uuid4()),
            "version": "1.0.1",
            "dataset_version_id": str(uuid.uuid4()),
            "reused": False,
            "case_count": 8,
        }

    monkeypatch.setattr(routes.repository, "ensure_default_suite_version", fake_ensure)
    monkeypatch.setattr(routes.repository, "get_run_definition", lambda *_: rag_definition)
    monkeypatch.setattr(routes.repository, "get_run_by_request", lambda *_: None)

    with pytest.raises(HTTPException) as captured_exc:
        asyncio.run(launch_eval_run(
            body=_launch_body(module="rag", request_id="launch-eval-004"),
            identity=Identity(user_id="1", tenant_id="default"),
            principal=None,
            actor=OperatorIdentity(role="super_admin", actor="user:1"),
        ))

    assert captured_exc.value.status_code == 422
    assert "知识库" in str(captured_exc.value.detail)


def test_launch_requires_super_admin(monkeypatch):
    """发起权限与既有链路一致：非 super_admin 403，且不绑定方案。"""
    import backend.app.api.routes.evaluation_v2 as routes

    def forbidden_ensure(*_args, **_kwargs):
        raise AssertionError("无权用户不应触发默认方案绑定")

    monkeypatch.setattr(routes.repository, "ensure_default_suite_version", forbidden_ensure)

    with pytest.raises(HTTPException) as captured_exc:
        asyncio.run(launch_eval_run(
            body=_launch_body(request_id="launch-eval-005"),
            identity=Identity(user_id="2", tenant_id="default"),
            principal=None,
            actor=OperatorIdentity(role="admin", actor="user:2"),
        ))

    assert captured_exc.value.status_code == 403


def test_launch_reuses_existing_run_for_same_request_id(monkeypatch):
    """同 request_id 重复提交：复用既有运行，不新建第二条记录（EVAL-009）。"""
    import backend.app.api.routes.evaluation_v2 as routes
    from backend.evaluation import managed_tasks

    definition = _sql_definition()
    suite_version_id = str(uuid.uuid4())
    existing_run_id = str(uuid.uuid4())
    request_fingerprint = repository.content_hash({
        "suite_version_id": suite_version_id,
        "kb_id": None,
        "subject_user_id": None,
        "prompt_versions": {},
    })
    existing = {
        "run_id": existing_run_id,
        "snapshot_json": {"request_fingerprint": request_fingerprint},
    }

    def fake_ensure(*_args, **_kwargs):
        return {
            "suite_version_id": suite_version_id,
            "suite_id": str(uuid.uuid4()),
            "version": "1.0.1",
            "dataset_version_id": str(uuid.uuid4()),
            "reused": True,
            "case_count": 15,
        }

    monkeypatch.setattr(routes.repository, "ensure_default_suite_version", fake_ensure)
    monkeypatch.setattr(routes.repository, "get_run_definition", lambda *_: definition)
    monkeypatch.setattr(routes.repository, "get_run_by_request", lambda *_: existing)

    def forbidden_create(*_args, **_kwargs):
        raise AssertionError("幂等命中时不应创建第二个运行")

    monkeypatch.setattr(routes.repository, "create_run", forbidden_create)
    submitted = {}
    monkeypatch.setattr(
        managed_tasks, "submit_v2_run",
        lambda run_id, _actor: submitted.update({"run_id": run_id}) or {"run_id": run_id, "status": "PENDING"},
    )
    monkeypatch.setattr(
        routes.repository, "get_run",
        lambda _tenant, run_id: {"run_id": run_id, "job_status": "queued"},
    )

    result = asyncio.run(launch_eval_run(
        body=_launch_body(request_id="launch-eval-006"),
        identity=Identity(user_id="1", tenant_id="default"),
        principal=None,
        actor=OperatorIdentity(role="super_admin", actor="user:1"),
    ))

    assert result["reused"] is True
    assert submitted["run_id"] == existing_run_id


class _EnsureScenario:
    """ensure_default_suite_version 的假事务场景：MagicMock 游标按序回放取值。"""

    @staticmethod
    def patch(monkeypatch, fetchone_sequence, fetchall_sequence):
        from unittest.mock import MagicMock

        cursor = MagicMock()
        cursor.fetchone.side_effect = list(fetchone_sequence)
        cursor.fetchall.side_effect = [list(rows) for rows in fetchall_sequence]

        import backend.evaluation_v2.repository as repo_mod

        @contextmanager
        def transaction(_tenant_id):
            yield None, cursor

        monkeypatch.setattr(repo_mod, "_transaction", transaction)
        return cursor


def _suite_version_insert_params(cursor):
    """按参数签名定位默认方案版本的写入参数（7 元组，含门禁策略与摘要）。"""
    for call_args in cursor.execute.call_args_list:
        params = call_args.args[1] if len(call_args.args) > 1 else None
        if isinstance(params, tuple) and len(params) == 7 and params[5] == '{"min_pass_rate":0.95}':
            return params
    raise AssertionError("未定位到默认方案版本的写入参数")


def test_ensure_default_suite_version_reuses_existing_published_suite(monkeypatch):
    """已有兼容已发布方案：直接复用，不创建新方案版本。"""
    suite_version_id = str(uuid.uuid4())
    _EnsureScenario.patch(
        monkeypatch,
        fetchone_sequence=[{"case_count": 15, "domain": "sql", "dataset_version": "1.0.0"}],
        fetchall_sequence=[[
            {
                "suite_version_id": suite_version_id,
                "suite_version": "2.0.0",
                "suite_id": str(uuid.uuid4()),
                "suite_name": "既有正式方案",
                "minimum_valid_samples": 5,
            },
        ]],
    )

    result = repository.ensure_default_suite_version(
        "tenant-a", "user:1",
        module="sql", dataset_version_id=str(uuid.uuid4()),
    )

    assert result["reused"] is True
    assert result["suite_version_id"] == suite_version_id


def test_ensure_default_suite_version_creates_and_publishes_default(monkeypatch):
    """无兼容方案：创建平台默认评分器/方案版本并发布；题集业务域必须与对象一致。"""
    evaluator_version_id = str(uuid.uuid4())
    suite_version_id = str(uuid.uuid4())
    cursor = _EnsureScenario.patch(
        monkeypatch,
        fetchone_sequence=[
            {"case_count": 15, "domain": "sql", "dataset_version": "1.0.0"},
            None,  # 无已发布确定性评分器
            {"evaluator_version_id": evaluator_version_id},
            None,  # 无同名默认方案行
            {"suite_id": str(uuid.uuid4())},
            {"version_count": 1},
            {"content_hash": "b" * 64},
            {"suite_version_id": suite_version_id},
            {"version": "1.2.0"},
        ],
        fetchall_sequence=[[]],  # 无可复用方案
    )

    result = repository.ensure_default_suite_version(
        "tenant-a", "user:1",
        module="sql", dataset_version_id=str(uuid.uuid4()),
    )

    assert result["reused"] is False
    assert result["version"] == "1.2.0"
    assert result["case_count"] == 15
    insert_params = _suite_version_insert_params(cursor)
    assert json.loads(insert_params[4]) == [
        {"evaluator_version_id": evaluator_version_id, "binding": "answer_quality"},
    ]
    assert json.loads(insert_params[5]) == {"min_pass_rate": 0.95}
    # 域不匹配直接拒绝，只做题集读取，未写任何方案资产
    mismatch = _EnsureScenario.patch(
        monkeypatch,
        fetchone_sequence=[{"case_count": 15, "domain": "rag", "dataset_version": "1.0.0"}],
        fetchall_sequence=[[]],
    )
    with pytest.raises(ValueError, match="业务域"):
        repository.ensure_default_suite_version(
            "tenant-a", "user:1",
            module="sql", dataset_version_id=str(uuid.uuid4()),
        )
    assert mismatch.execute.call_count == 1


def test_ensure_default_suite_version_rejects_unpublished_dataset(monkeypatch):
    """未发布题集版本：找不到即按不存在处理，不自动发布用户数据。"""
    from backend.evaluation_v2.repositories.base import RepositoryNotFoundError

    cursor = _EnsureScenario.patch(
        monkeypatch,
        fetchone_sequence=[None],
        fetchall_sequence=[[]],
    )

    with pytest.raises(RepositoryNotFoundError):
        repository.ensure_default_suite_version(
            "tenant-a", "user:1",
            module="sql", dataset_version_id=str(uuid.uuid4()),
        )
    assert cursor.execute.call_count == 1


def test_list_launch_dataset_versions_reports_compatible_suite_flag(monkeypatch):
    """launch-options 携带方案复用标记：提交前可判断是否新增方案资产。"""
    version_id = str(uuid.uuid4())
    cursor = _EnsureScenario.patch(
        monkeypatch,
        fetchone_sequence=[],
        fetchall_sequence=[[
            {
                "dataset_id": str(uuid.uuid4()),
                "dataset_key": "sql_canonical_synth",
                "name": "SQL 合成题集",
                "domain": "sql",
                "dataset_version_id": version_id,
                "version": "1.0.3",
                "published_at": None,
                "case_count": 15,
                "has_compatible_suite": True,
            },
        ]],
    )

    items = repository.list_launch_dataset_versions("tenant-a", "sql")

    assert cursor.execute.call_count == 1
    assert items[0]["dataset_version_id"] == version_id
    assert items[0]["has_compatible_suite"] is True
    assert items[0]["case_count"] == 15
