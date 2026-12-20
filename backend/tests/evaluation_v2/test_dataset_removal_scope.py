"""数据集移除功能的级联范围与守卫回归。

游标为 MagicMock，不定义任何 execute 方法；
语句正确性由生产代码评审保障，测试断言参数、返回值与审计明细。
"""

from contextlib import contextmanager
from unittest.mock import MagicMock

from backend.evaluation_v2 import repository
from backend.evaluation_v2.repositories import datasets as datasets_repo
from backend.evaluation_v2.repositories.base import RepositoryNotFoundError


def _install(monkeypatch, cursor):
    @contextmanager
    def transaction(_tenant_id):
        yield None, cursor

    monkeypatch.setattr(repository, "_transaction", transaction)


def test_dataset_removal_cascades_related_rows(monkeypatch):
    audit_calls = []
    monkeypatch.setattr(
        datasets_repo, "_record_audit",
        lambda cur, tenant, actor, action, ttype, tid, **kw: audit_calls.append((action, kw.get("details"))),
    )
    cursor = MagicMock()
    cursor.fetchone.side_effect = [
        {"dataset_id": "ds-1", "dataset_key": "rag-draft", "name": "草稿集", "domain": "rag"},
        None,  # 方案剩余版本检查：无 → 方案一并移除
        {"item_ref": False, "candidate_ref": False, "golden_ref": False},  # case-orphan 无引用 → 删
        {"item_ref": True, "candidate_ref": False, "golden_ref": False},  # case-shared 仍被引用 → 保留
    ]
    cursor.fetchall.side_effect = [
        [{"dataset_version_id": "ver-1"}, {"dataset_version_id": "ver-2"}],
        [{"suite_version_id": "sv-1", "suite_id": "suite-1", "run_pinned": False}],
        [{"case_id": "case-orphan"}, {"case_id": "case-shared"}],
    ]
    cursor.rowcount = 0
    _install(monkeypatch, cursor)
    result = repository.delete_dataset("tenant-a", "user:admin", dataset_id="ds-1")

    assert result["mode"] == "deleted"
    assert result["deleted"] == {
        "suites": 1, "suite_versions": 1, "candidates": 0, "cases": 1,
    }
    assert audit_calls and audit_calls[0][0] == "dataset.deleted"
    details = audit_calls[0][1]
    assert details["dataset_key"] == "rag-draft"
    assert details["suite_versions"] == 1 and details["suites"] == 1
    # 删除用例的调用只带孤儿用例，不带共享用例
    delete_calls = [call for call in cursor.execute.call_args_list
                    if "eval_cases" in str(call.args[0]) and call.args[0].lstrip().startswith("DELETE")]
    assert delete_calls, "应当存在移除用例的调用"
    assert all("case-shared" not in str(call.args[1]) for call in delete_calls)
    assert any("case-orphan" in str(call.args[1]) for call in delete_calls)


def test_dataset_removal_soft_deletes_when_runs_pin_suite_versions(monkeypatch):
    """方案版本被历史运行引用时：停用隐藏，不清版本/方案，运行外键不破坏。"""
    audit_calls = []
    monkeypatch.setattr(
        datasets_repo, "_record_audit",
        lambda cur, tenant, actor, action, ttype, tid, **kw: audit_calls.append((action, kw.get("details"))),
    )
    cursor = MagicMock()
    cursor.fetchone.side_effect = [
        {"dataset_id": "ds-3", "dataset_key": "rag-pinned", "name": "有运行的集", "domain": "rag"},
    ]
    cursor.fetchall.side_effect = [
        [{"dataset_version_id": "ver-p"}],
        [{"suite_version_id": "sv-p", "suite_id": "suite-p", "run_pinned": True}],
    ]
    cursor.rowcount = 1
    _install(monkeypatch, cursor)
    result = repository.delete_dataset("tenant-a", "user:admin", dataset_id="ds-3")

    assert result["mode"] == "soft_deleted"
    assert "历史运行引用" in result["reason"]
    assert audit_calls[0][0] == "dataset.deleted_soft"
    statements = [call.args[0] for call in cursor.execute.call_args_list]
    assert any("SET status = 'archived'" in s and "eval_datasets" in s for s in statements)
    assert any("SET status = 'archived'" in s and "eval_suites" in s for s in statements)
    # 不发生任何物理删除（版本/方案/数据集行都保留）
    assert not any(s.lstrip().startswith("DELETE") and "eval_candidates" not in s for s in statements)


def test_dataset_removal_keeps_shared_case_and_reports_missing(monkeypatch):
    monkeypatch.setattr(datasets_repo, "_record_audit", lambda *args, **kwargs: None)
    cursor = MagicMock()
    cursor.fetchone.side_effect = [None]  # 数据集不存在
    _install(monkeypatch, cursor)
    try:
        repository.delete_dataset("tenant-a", "user:admin", dataset_id="missing")
        raise AssertionError("应当抛出 NotFound")
    except RepositoryNotFoundError:
        pass

    cursor2 = MagicMock()
    cursor2.fetchone.side_effect = [
        {"dataset_id": "ds-2", "dataset_key": "rag-keep", "name": "保留集", "domain": "rag"},
        {"item_ref": True, "candidate_ref": False, "golden_ref": False},  # 唯一用例仍被引用 → 保留
    ]
    cursor2.fetchall.side_effect = [
        [{"dataset_version_id": "ver-9"}],
        [],  # 无方案绑定
        [{"case_id": "case-shared"}],
    ]
    cursor2.rowcount = 0
    _install(monkeypatch, cursor2)
    result = repository.delete_dataset("tenant-a", "user:admin", dataset_id="ds-2")
    assert result["deleted"]["cases"] == 0
    case_deletes = [call for call in cursor2.execute.call_args_list
                    if "eval_cases" in str(call.args[0]) and call.args[0].lstrip().startswith("DELETE")]
    assert not case_deletes
