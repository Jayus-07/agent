"""业务题集的版本、格式、固定语料、发布与任务控制边界。"""

from __future__ import annotations

import csv
import io
import json
from copy import deepcopy
from types import SimpleNamespace

import pytest

from backend.evaluation.dataset import imports as assets
from backend.tests.api.test_evaluation_imports import package


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("RAG_DATA_DIR", str(tmp_path))


def imported(payload=None, approve=False):
    validated = assets.validate_upload("cases.json", json.dumps(payload or package()).encode(), {})
    assert validated["valid"], validated["errors"]
    result = assets.create_import(validated, "user:1")
    if approve:
        assets.write_once("reviews", result["import_id"], {"decision": "approved"})
    return result


def test_csv_mapping_schema_and_row_errors():
    payload = package()
    manifest = {
        **payload["manifest"],
        "csv_mapping": {"id": "题号", "question": "问题", "expected": "预期"},
        "case_schema": {"properties": {"question": {"minLength": 5}}},
    }
    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow(["题号", "问题", "预期", "备注"])
    writer.writerow(["P1", "员工请假需要几天", json.dumps(payload["cases"][0]["expected"]), "明确不映射"])
    valid = assets.validate_upload("cases.csv", stream.getvalue().encode(), manifest)
    assert valid["valid"]
    assert valid["cases"][0]["question"] == "员工请假需要几天"
    bad = assets.validate_upload("cases.csv", stream.getvalue().replace("员工请假需要几天", "短").encode(), manifest)
    assert bad["errors"][0]["line"] == 2
    assert "Schema" in bad["errors"][0]["message"]


@pytest.mark.parametrize("schema", [{"$ref": "http://example.com"}, {"pattern": "(a+)+$"}, {"type": "not_a_type"}])
def test_unbounded_or_invalid_schema_rejected(schema):
    payload = package()
    payload["manifest"]["case_schema"] = schema
    assert not assets.validate_upload("cases.json", json.dumps(payload).encode(), {})["valid"]


def test_revision_archive_diff_label_and_split():
    from backend.evaluation.dataset.revisions import diff, revise, tag

    payload = package()
    second = deepcopy(payload["cases"][0])
    second["id"] = "P-002"
    payload["cases"].append(second)
    old = imported(payload, approve=True)
    changed = {**second, "question": "新的请假问题", "splits": ["regression"]}
    new = revise(old["import_id"], "1.1.0", {"P-001": None, "P-002": changed}, "user:1")
    assert new["review"]["decision"] == "pending_review"
    assert len(diff(old["import_id"], new["import_id"])["changes"]) == 2
    assert assets.approved_import(old["import_id"])["cases"][0].get("archived") is False
    with pytest.raises(FileNotFoundError):
        assets.approved_import(new["import_id"])
    assets.write_once("reviews", new["import_id"], {"decision": "approved"})
    tag(old["import_id"], "prod", "user:1")
    with pytest.raises(ValueError, match="标签"):
        tag(new["import_id"], "prod", "user:1")
    bid = "b" * 24
    assets.write_once(
        "bindings",
        bid,
        {"import_id": new["import_id"], "kb_id": "policy_general", "split": "regression", "mode": "answer"},
    )
    cases = assets.normalized_cases(bid)
    assert [c.id for c in cases] == ["P-002"]
    assert cases[0].metadata["generation_eval"] is True


def test_frozen_parent_and_table_do_not_read_current_store(monkeypatch):
    from backend.evaluation.corpus_snapshots import FrozenChunks
    from backend.rag.indexing.chunk_store import get_chunk_store, read_store_override

    record = {
        "fulltext": [
            {"doc_id": "d1", "chunk_id": "p1", "content": "旧父块", "chunk_metadata": json.dumps({"table_id": "t1"})}
        ]
    }
    frozen = FrozenChunks(record)
    token = read_store_override.set(frozen)
    try:
        assert get_chunk_store().get_by_chunk_ids(["p1"])[0]["content"] == "旧父块"
        assert get_chunk_store().get_by_table_ids("d1", ["t1"])[0]["chunk_metadata"]["table_id"] == "t1"
        assert get_chunk_store().get_by_table_ids("other", ["t1"]) == []
    finally:
        read_store_override.reset(token)


@pytest.mark.parametrize(
    "status,fixed,total,expected",
    [
        ("VALID", True, 5, "PASS"),
        ("VALID", False, 5, "FAIL"),
        ("VALID", True, 1, "FAIL"),
        ("INVALID_INFRA", True, 5, "INVALID"),
    ],
)
def test_managed_release_gate(status, fixed, total, expected):
    from backend.evaluation.release_gate import compute_module_release_gate

    report = SimpleNamespace(
        metadata={
            "managed_dataset": True,
            "corpus_snapshot_enforced": fixed,
            "corpus_source_mapping_complete": True,
            "run_validity": {"validity": status},
        },
        results=[SimpleNamespace(status="pass", actual={})] * total,
    )
    assert compute_module_release_gate(report)["verdict"] == expected


def test_assertions_reject_unknown_operation():
    from backend.evaluation.dataset.assertions import check_assertions

    assert (
        check_assertions(
            "三天",
            [
                {"type": "contains", "value": "三"},
                {"type": "not_contains", "value": "五"},
                {"type": "equals", "value": "三天"},
            ],
        )
        == [True] * 3
    )
    with pytest.raises(ValueError):
        check_assertions("三天", [{"type": "python", "value": "print(1)"}])


def test_synthetic_only_accepts_unique_original_quote():
    from backend.evaluation.dataset.synthetic import generated_payload

    sample = SimpleNamespace(
        eval_sample=SimpleNamespace(reference_contexts=["原文"], user_input="问题", reference="答案")
    )
    document = SimpleNamespace(page_content="这是原文", metadata={"doc_id": "d1"})
    payload = generated_payload(package()["manifest"], [sample], [document])
    assert payload["cases"][0]["expected"]["evidence"][0]["doc_id"] == "d1"
    assert imported(payload)["review"]["decision"] == "pending_review"
    with pytest.raises(ValueError, match="唯一映射"):
        generated_payload(
            package()["manifest"],
            [sample],
            [document, SimpleNamespace(page_content="这是原文", metadata={"doc_id": "other"})],
        )


def test_synthetic_rejects_reference_number_missing_from_evidence():
    from backend.evaluation.dataset.synthetic import generated_payload

    sample = SimpleNamespace(
        eval_sample=SimpleNamespace(
            reference_contexts=["年假需提前三个工作日提交申请。"],
            user_input="年假需要提前多久申请？",
            reference="年假需提前五个工作日提交申请。",
        )
    )
    document = SimpleNamespace(
        page_content="公司规定：年假需提前三个工作日提交申请。",
        metadata={"doc_id": "leave-policy"},
    )

    with pytest.raises(ValueError, match="原文未支持的数值"):
        generated_payload(package()["manifest"], [sample], [document])


def test_synthetic_accepts_chinese_number_matching_arabic_evidence():
    from backend.evaluation.dataset.synthetic import generated_payload

    sample = SimpleNamespace(
        eval_sample=SimpleNamespace(
            reference_contexts=["年假需提前3个工作日提交申请。"],
            user_input="年假需要提前多久申请？",
            reference="年假需提前三个工作日提交申请。",
        )
    )
    document = SimpleNamespace(
        page_content="公司规定：年假需提前3个工作日提交申请。",
        metadata={"doc_id": "leave-policy"},
    )

    payload = generated_payload(package()["manifest"], [sample], [document])

    assert payload["cases"][0]["expected"]["reference_answer"] == (
        "年假需提前三个工作日提交申请。"
    )


def test_synthetic_normalizes_arabic_large_unit_before_support_check():
    from backend.evaluation.dataset.synthetic import generated_payload

    sample = SimpleNamespace(
        eval_sample=SimpleNamespace(
            reference_contexts=["该项目预算为25000元。"],
            user_input="项目预算是多少？",
            reference="该项目预算为2.5万元。",
        )
    )
    document = SimpleNamespace(
        page_content="经审批，该项目预算为25000元。",
        metadata={"doc_id": "project-budget"},
    )

    payload = generated_payload(package()["manifest"], [sample], [document])

    assert payload["cases"][0]["expected"]["reference_answer"] == (
        "该项目预算为2.5万元。"
    )


def test_managed_worker_authorization_and_cancel_boundary(monkeypatch):
    from backend.evaluation import managed_tasks
    from backend.models.task import TaskRecord
    from backend.orchestration.checkpoint import TaskCancelled
    from backend.security import task_authorization
    from backend.services import task_service
    from backend.tasks import task_manager

    record = TaskRecord(id="task", user_id="1", graph_name="rag_eval", input={"binding_id": "b" * 24})
    heartbeat = SimpleNamespace(raise_if_lost=lambda: None)
    monkeypatch.setattr(
        task_authorization,
        "resolve_task_authorization",
        lambda *_: SimpleNamespace(principal=SimpleNamespace(roles=("viewer",))),
    )
    with pytest.raises(PermissionError):
        managed_tasks.execute(record, execution_id="lease", heartbeat=heartbeat)
    monkeypatch.setattr(
        task_authorization,
        "resolve_task_authorization",
        lambda *_: SimpleNamespace(principal=SimpleNamespace(roles=("super_admin",))),
    )
    monkeypatch.setattr(task_manager, "is_cancel_requested", lambda *_: True)
    monkeypatch.setattr(task_service, "update_status", lambda *_args, **_kwargs: pytest.fail("取消边界之后不可写进度"))
    with pytest.raises(TaskCancelled):
        managed_tasks.execute(record, execution_id="lease", heartbeat=heartbeat)


def test_eval_workflow_routes_to_dedicated_evaluation_worker():
    from backend.tasks.queue_router import resolve_for_workflow

    assert resolve_for_workflow("rag_eval").workload_class == "evaluation"


def test_snapshot_content_tampering_fails_closed():
    from backend.evaluation.corpus_snapshots import load

    identity = "a" * 24
    assets.write_once("snapshots", identity, {"snapshot_id": identity, "content_hash": "bad"})
    with pytest.raises(ValueError, match="校验失败"):
        load(identity)


def test_frozen_lifecycle_visibility_does_not_mix_current_registry(monkeypatch):
    from backend.rag.retrieval.review_filter import (
        get_review_blocked_doc_ids,
        verify_visible_doc_ids,
        visibility_snapshot,
    )

    token = visibility_snapshot.set(frozenset({"old-active"}))
    try:
        assert get_review_blocked_doc_ids() == frozenset()
        assert verify_visible_doc_ids(["old-active", "new-live-only"]) == {"old-active"}
    finally:
        visibility_snapshot.reset(token)


def test_legacy_source_mapping_cannot_pass_release_gate():
    from backend.evaluation.release_gate import compute_module_release_gate

    report = SimpleNamespace(
        metadata={
            "managed_dataset": True,
            "corpus_snapshot_enforced": True,
            "corpus_source_mapping_complete": False,
            "run_validity": {"validity": "VALID"},
        },
        results=[SimpleNamespace(status="pass", actual={})] * 5,
    )
    gate = compute_module_release_gate(report)
    assert gate["verdict"] == "FAIL"
    assert next(item for item in gate["items"] if item["metric"] == "source_mapping")["passed"] is False


@pytest.mark.parametrize(
    "role,actor", [("viewer", "user:2"), ("admin", "user:3"), ("super_admin", "service:internal-token")]
)
def test_managed_report_rejects_less_privileged_readers(monkeypatch, role, actor):
    import asyncio

    from fastapi import HTTPException

    from backend.app.api.deps import OperatorIdentity
    from backend.app.api.routes import evaluation

    monkeypatch.setattr(evaluation, "load_report", lambda _: (SimpleNamespace(metadata={"managed_dataset": True}), {}))
    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            evaluation.get_eval_run("probe", _tenant="default", _operator=OperatorIdentity(role=role, actor=actor))
        )
    assert exc.value.status_code == 403


def test_idempotent_replay_does_not_redispatch_or_clear_cancel(monkeypatch):
    from backend.evaluation.managed_tasks import submit_payload
    from backend.models.task import TaskRecord
    from backend.services import task_service
    from backend.shared import idempotency
    from backend.tasks import task_manager

    record = TaskRecord(id="same-task", user_id="1", graph_name="rag_eval")
    monkeypatch.setattr(task_service, "ensure_schema", lambda: None)
    monkeypatch.setattr(task_service, "get_task", lambda _: record)
    monkeypatch.setattr(idempotency, "execute_idempotent_in_transaction", lambda *args: {"task_id": record.id, "run_id": record.id})
    monkeypatch.setattr(task_manager, "dispatch_task", lambda *_args, **_kwargs: pytest.fail("重放不得重新派发或清除取消标志"))
    assert submit_payload({"binding_id": "b" * 24}, "user:1", "request_123")["task_id"] == record.id


def test_workers_and_api_share_eval_reports_mount():
    from pathlib import Path

    import yaml

    compose = yaml.safe_load((Path(__file__).resolve().parents[3] / "docker-compose.yml").read_text(encoding="utf-8"))
    expected_source = "${EVAL_RUNS_HOST_DIR:-./data/eval_runs}"
    for name in ("app", "report-worker", "rag-index-worker"):
        mounts = compose["services"][name]["volumes"]
        assert any(
            isinstance(mount, dict)
            and mount.get("source") == expected_source
            and mount.get("target") == "/app/data/eval_runs"
            for mount in mounts
        )


def test_worker_prompt_snapshot_uses_worker_event_loop(monkeypatch):
    import asyncio

    from backend.infra import async_utils
    from backend.prompts.service import prompt_service
    from backend.tasks.celery_app import refresh_worker_prompt_snapshot

    called = []
    async def refresh():
        called.append("refreshed")

    monkeypatch.setattr(prompt_service, "refresh_snapshot", refresh)
    monkeypatch.setattr(async_utils, "run_on_worker_loop", lambda coroutine: asyncio.run(coroutine))
    assert refresh_worker_prompt_snapshot() is True
    assert called == ["refreshed"]


def test_rag_evaluation_worker_has_sufficient_memory_and_ragas_dependency():
    """RAGAS 评测 worker 守卫：依赖齐备 + 资源层内存显式设置。

    2026-10-28 对齐现行资源档位（企业助手任务 10-26 拍板）：共享资源层
    report-worker=512m；4c8g 生产层继承 local 覆盖层，不再单独声明内存
    （旧断言 768m 在两个文件上均已失真，合并桌面评测分支时暴露）。
    """
    from pathlib import Path

    import yaml

    root = Path(__file__).resolve().parents[3]
    local = yaml.safe_load(
        (root / '部署' / 'prod-4c8g' / 'docker-compose.local.yml').read_text(encoding='utf-8'))
    assert local['services']['report-worker']['deploy']['resources']['limits']['memory'] == '512m'
    config = (root / 'pyproject.toml').read_text(encoding='utf-8')
    assert '"langchain-community>=0.3,<0.4.2"' in config
    assert '"rapidfuzz>=3.0,<4"' in config


def test_evaluation_task_distinguishes_automatic_retry_from_terminal_failure():
    from backend.evaluation.managed_tasks import task_view
    from backend.models.task import TaskRecord, TaskStatus

    record = TaskRecord(id='retry-probe', user_id='1', graph_name='rag_eval', status=TaskStatus.FAILED,
                        error_type='provider_error', retry_count=1, max_retries=3)
    assert task_view(record)['status'] == 'RETRYING'
    assert task_view(record)['raw_status'] == 'FAILED'
    record.retry_exhausted = True
    assert task_view(record)['status'] == 'FAILED'
    record.retry_exhausted = False
    record.error_type = 'permission_denied'
    assert task_view(record)['status'] == 'FAILED'


def test_synthesis_uses_visible_snapshot_content_and_keeps_request_budget(monkeypatch, tmp_path):
    # ragas 是可选依赖（pyproject extras），CI 的 free contract 环境不安装。
    pytest.importorskip("ragas")
    import asyncio
    from contextlib import contextmanager, nullcontext
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    import ragas.testset
    from ragas.testset.synthesizers.generate import calculate_split_values

    from backend.evaluation import corpus_snapshots, managed_execution, ragas_bridge
    from backend.evaluation.dataset import synthetic
    from backend.evaluation_v2 import repository
    from backend.infra import async_utils
    from backend.infra.llm import budget, registry_store
    from backend.observability.tracer import trace_collector
    from backend.rag.indexing import doc_registry
    from backend.services import task_service

    monkeypatch.setenv('RAG_DATA_DIR', str(tmp_path))
    rows = {
        'documents': [
            '隐藏原文' * 100,
            '可见原文甲' * 100,
            '重复甲' * 200,
            '重复甲' * 200,
            '可见原文乙' * 100,
        ],
        'metadatas': [
            {'doc_id': 'hidden', 'chunk_index': 0},
            {'doc_id': 'doc-a', 'chunk_index': 1},
            {'doc_id': 'doc-a', 'chunk_index': 0},
            {'doc_id': 'doc-a', 'chunk_index': 2},
            {'doc_id': 'doc-b', 'chunk_index': 0},
        ],
    }
    monkeypatch.setattr(corpus_snapshots, 'load', lambda _: {'kb_id': 'kb', 'snapshot_id': 'a' * 24, 'visible_ids': ['doc-a', 'doc-b']})
    monkeypatch.setattr(corpus_snapshots, 'pipeline', lambda _: SimpleNamespace(vectordb=SimpleNamespace(get=lambda: rows)))
    monkeypatch.setattr(managed_execution, 'validate_kb', lambda _: {})
    class Registry:
        def list_by_kb(self, kb_id):
            assert kb_id == 'kb'
            return [
                {'doc_id': 'doc-a', 'version_id': 'version-a', 'status': 'active'},
                {'doc_id': 'doc-b', 'version_id': 'version-b', 'status': 'active'},
            ]
    monkeypatch.setattr(doc_registry, 'DocumentRegistry', lambda: Registry())
    stored_v2 = []
    monkeypatch.setattr(repository, 'ensure_dataset', lambda *_args, **_kwargs: {'dataset_id': 'v2-dataset'})
    # 生成结果必须汇入一个已存在的 RAG 题集：用替身游标提供目标题集行
    target_dataset_id = '11111111-1111-4111-8111-111111111111'
    target_cursor = MagicMock()
    target_cursor.fetchone.return_value = {
        'dataset_id': target_dataset_id, 'dataset_key': 'rag-daily',
        'name': '日常 RAG 核心评测集', 'domain': 'rag',
    }

    @contextmanager
    def target_transaction(_tenant_id):
        yield None, target_cursor

    monkeypatch.setattr(repository, '_transaction', target_transaction)
    def store_candidates(_tenant, _actor, *, source_kind, payloads, request_id):
        stored_v2.extend(payloads)
        assert source_kind == 'document_synthesized'
        assert request_id == 'task-probe'
        return [{'candidate_id': str(index)} for index, _ in enumerate(payloads)]
    monkeypatch.setattr(repository, 'create_candidates_bulk', store_candidates)
    async def refresh():
        pass
    monkeypatch.setattr(registry_store, 'refresh_registry', refresh)
    monkeypatch.setattr(async_utils, 'run_on_worker_loop', lambda coroutine: asyncio.run(coroutine))
    monkeypatch.setattr(ragas_bridge, '_init_configured_llm', lambda: SimpleNamespace(set_run_config=lambda _: None))
    monkeypatch.setattr(ragas_bridge, '_init_embeddings', lambda: object())
    budget_ids, calls, boundaries, finishes = [], [], [], []
    trace_ids = []
    trace_record = SimpleNamespace(id='abcdef123456', tags={})
    monkeypatch.setattr(
        task_service, 'set_trace_id',
        lambda task_id, trace_id: trace_ids.append((task_id, trace_id)),
    )
    def scope(identity, **kwargs):
        budget_ids.append((identity, kwargs))
        return nullcontext()
    monkeypatch.setattr(budget, 'scoped_request_budget', scope)
    monkeypatch.setattr(trace_collector, 'start', lambda **_: trace_record)
    monkeypatch.setattr(trace_collector, 'start_span', lambda *args, **kwargs: object())
    monkeypatch.setattr(trace_collector, 'end_span', lambda *args, **kwargs: None)
    monkeypatch.setattr(trace_collector, 'finish', lambda *args, **kwargs: finishes.append(kwargs))
    class Generator:
        def __init__(self, *, llm, embedding_model, persona_list, llm_context):
            assert llm is not None and embedding_model is not None
            assert len(persona_list) == 1 and '简体中文' in llm_context

        def generate_with_chunks(
            self, documents, *, testset_size, query_distribution, run_config, raise_exceptions,
        ):
            assert len(documents) == 3
            assert [document.metadata['doc_id'] for document in documents] == [
                'doc-a', 'doc-b', 'doc-a',
            ]
            assert all(len(document.page_content) <= synthetic.MAX_RAGAS_DOCUMENT_CHARS for document in documents)
            assert testset_size == 5 and raise_exceptions is True
            assert run_config.max_workers == 1
            assert all('简体中文' in synthesizer.generate_query_reference_prompt.instruction for synthesizer, _ in query_distribution)
            assert all(not synthesizer.generate_query_reference_prompt.examples for synthesizer, _ in query_distribution)
            splits, _ = calculate_split_values(
                [probability for _synthesizer, probability in query_distribution],
                testset_size,
            )
            counts = {
                synthesizer.name: amount
                for (synthesizer, _probability), amount in zip(query_distribution, splits, strict=True)
            }
            assert counts == {
                'single_hop_specific_query_synthesizer': 3,
                'multi_hop_abstract_query_synthesizer': 1,
                'multi_hop_specific_query_synthesizer': 1,
            }
            calls.extend(document.page_content for document in documents)
            samples = []
            for (synthesizer, _probability), amount in zip(query_distribution, splits, strict=True):
                assert "原文没有明确数量时，直接列出要求，不要自行概括数量" in (
                    synthesizer.generate_query_reference_prompt.instruction
                )
                for _ in range(amount):
                    contexts = [documents[0].page_content]
                    if synthesizer.name.startswith('multi_hop_'):
                        contexts = [
                            f'<1-hop>\n\n{documents[0].page_content}',
                            f'<2-hop>\n\n{documents[1].page_content}',
                        ]
                    samples.append(SimpleNamespace(
                        synthesizer_name=synthesizer.name,
                        eval_sample=SimpleNamespace(
                            user_input=f'业务问题{len(samples) + 1}',
                            reference='可信答案',
                            reference_contexts=contexts,
                        ),
                    ))
            return SimpleNamespace(samples=samples)

    monkeypatch.setattr(ragas.testset, 'TestsetGenerator', Generator)
    request = {'snapshot_id': 'a' * 24, 'task_id': 'task-probe', 'tenant_id': 'default', 'actor': 'user:1', 'count': 5,
               'query_counts': {'single_hop_specific': 3, 'multi_hop_abstract': 1, 'multi_hop_specific': 1},
               'manifest': {'dataset_key': 'synthetic_probe', 'name': '候选题', 'version': '1.0.0'},
               'target_dataset_id': target_dataset_id}
    result = synthetic.generate(request, boundary=boundaries.append)
    assert result['review'] == 'pending_review' and result['case_count'] == 5
    assert result['target_dataset_id'] == target_dataset_id
    assert result['target_dataset_key'] == 'rag-daily'
    assert result['v2_candidate_count'] == 5 and len(stored_v2) == 5
    assert 'expected' not in stored_v2[0] and stored_v2[0]['observed_answer'] == ''
    assert {item['metadata']['query_type'] for item in stored_v2} == {
        'single_hop_specific', 'multi_hop_abstract', 'multi_hop_specific',
    }
    assert {item['metadata']['generation_method'] for item in stored_v2} == {'ragas_mixed'}
    assert {tuple(sorted(item['metadata']['dataset_query_counts'].items())) for item in stored_v2} == {
        (('multi_hop_abstract', 1), ('multi_hop_specific', 1), ('single_hop_specific', 3)),
    }
    assert stored_v2[0]['proposed_evidence'][0]['doc_version'] in {'version-a', 'version-b'}
    assert all(
        not evidence['quote'].startswith('<')
        for item in stored_v2
        for evidence in item['proposed_evidence']
    )
    assert budget_ids == [('eval-synthesis:task-probe', {
        'user_id': '1',
        'tenant_id': 'default',
        'max_retries': synthetic.RAGAS_REQUEST_RETRY_LIMIT,
        'max_fallbacks': synthetic.RAGAS_REQUEST_FALLBACK_LIMIT,
    })]
    assert len(calls) == 3 and all('隐藏' not in text for text in calls)
    assert trace_ids == [('task-probe', 'abcdef123456')]
    assert trace_record.tags['task_id'] == 'task-probe'
    assert any('重复甲' in text for text in calls)
    assert calls[0].startswith('重复甲')
    assert sum(text.startswith('重复甲') for text in calls) == 1
    assert calls[1].startswith('可见原文乙')
    assert len(boundaries) == 3 and len(finishes) == 1
    with pytest.raises(ValueError, match='1–5'):
        synthetic.generate({**request, 'count': 6}, boundary=boundaries.append)


def test_ragas_source_documents_respect_context_budget_cap():
    from backend.evaluation.dataset import synthetic

    visible_ids = [f"doc-{index}" for index in range(8)]
    rows = {
        "documents": ["采购申请必须留存审批记录。" * 60 for _ in visible_ids],
        "metadatas": [
            {"doc_id": doc_id, "chunk_index": 0}
            for doc_id in visible_ids
        ],
    }

    documents = synthetic._build_ragas_source_documents(rows, visible_ids)

    assert len(documents) == synthetic.MAX_RAGAS_SOURCE_DOCUMENTS == 4
    assert [item.metadata["doc_id"] for item in documents] == visible_ids[:4]
    assert all(
        len(item.page_content) <= synthetic.MAX_RAGAS_DOCUMENT_CHARS
        for item in documents
    )


def test_ragas_source_chunks_split_into_bounded_exact_spans():
    from backend.evaluation.dataset import synthetic

    source = '制度条款。\n' * 1_000
    chunks = synthetic._split_ragas_source_chunk(source)

    assert len(chunks) >= 3
    assert all(
        synthetic.MIN_RAGAS_DOCUMENT_CHARS <= len(chunk) <= synthetic.MAX_RAGAS_DOCUMENT_CHARS
        for chunk in chunks
    )
    assert ''.join(chunks) == source


def test_ragas_synthesis_request_checks_type_counts_and_presets():
    from pydantic import ValidationError

    from backend.app.api.routes.evaluation_imports import SynthesisRequest
    from backend.evaluation.dataset.synthetic import default_query_counts

    assert default_query_counts(5) == {
        'single_hop_specific': 3,
        'multi_hop_abstract': 1,
        'multi_hop_specific': 1,
    }
    assert default_query_counts(1) == {
        'single_hop_specific': 0,
        'multi_hop_abstract': 1,
        'multi_hop_specific': 0,
    }
    request = {
        'snapshot_id': 'a' * 24,
        'manifest': package()['manifest'],
        'count': 5,
        'query_counts': {
            'single_hop_specific': 3,
            'multi_hop_abstract': 1,
            'multi_hop_specific': 1,
        },
        'request_id': 'request-probe',
        'target_dataset_id': '11111111-1111-4111-8111-111111111111',
    }
    assert SynthesisRequest.model_validate(request).query_counts == request['query_counts']
    with pytest.raises(ValidationError, match='target_dataset_id'):
        SynthesisRequest.model_validate({
            key: value for key, value in request.items() if key != 'target_dataset_id'
        })
    defaulted_request = SynthesisRequest.model_validate({
        'snapshot_id': 'a' * 24,
        'manifest': package()['manifest'],
        'count': 1,
        'request_id': 'default-probe',
        'target_dataset_id': '11111111-1111-4111-8111-111111111111',
    })
    assert defaulted_request.query_counts == default_query_counts(1)
    assert defaulted_request.dataset_query_counts == default_query_counts(1)
    with pytest.raises(ValidationError, match='各题型数量之和'):
        SynthesisRequest.model_validate({**request, 'query_counts': {'single_hop_specific': 4}})
    with pytest.raises(ValidationError, match='三种题型'):
        SynthesisRequest.model_validate({**request, 'query_counts': {'unknown': 5}})
    with pytest.raises(ValidationError, match='至少计划一种多跳'):
        SynthesisRequest.model_validate({**request, 'query_counts': {'single_hop_specific': 5}})
    single_hop_batch = SynthesisRequest.model_validate({
        **request,
        'query_counts': {'single_hop_specific': 5},
        'dataset_query_counts': {
            'single_hop_specific': 10,
            'multi_hop_abstract': 5,
            'multi_hop_specific': 5,
        },
    })
    assert single_hop_batch.query_counts == {'single_hop_specific': 5}
    with pytest.raises(ValidationError, match='不能超过 20 题'):
        SynthesisRequest.model_validate({
            **request,
            'dataset_query_counts': {
                'single_hop_specific': 10,
                'multi_hop_abstract': 5,
                'multi_hop_specific': 6,
            },
        })


def test_generated_payload_fails_closed_when_ragas_misses_requested_type():
    from types import SimpleNamespace

    from backend.evaluation.dataset.synthetic import generated_payload

    sample = SimpleNamespace(
        synthesizer_name='single_hop_specific_query_synthesizer',
        eval_sample=SimpleNamespace(
            user_input='如何申请？',
            reference='提交申请。',
            reference_contexts=['提交申请。'],
        ),
    )
    document = SimpleNamespace(page_content='提交申请。', metadata={'doc_id': 'doc-1'})
    with pytest.raises(ValueError, match='实际生成题型与请求配额不一致'):
        generated_payload(
            {'dataset_key': 'synthetic_probe', 'version': '1.0.0'},
            [sample],
            [document],
            expected_query_counts={
                'single_hop_specific': 0,
                'multi_hop_abstract': 1,
                'multi_hop_specific': 0,
            },
        )


def test_managed_ragas_multihop_case_requires_two_distinct_evidence_quotes():
    payload = package()
    payload['cases'][0]['query_type'] = 'multi_hop_specific'
    payload['cases'][0]['expected']['evidence'] = [{'doc_id': 'doc-1', 'quote': '第一段证据'}]
    bad = assets.validate_upload('cases.json', json.dumps(payload).encode(), {})
    assert not bad['valid']
    assert any('两段不同证据' in item['message'] for item in bad['errors'])

    payload['cases'][0]['expected']['evidence'].append({'doc_id': 'doc-2', 'quote': '第二段证据'})
    valid = assets.validate_upload('cases.json', json.dumps(payload).encode(), {})
    assert valid['valid']


@pytest.mark.parametrize(
    'query_type',
    [
        'single_hop',
        'multi_hop',
        'ambiguous',
        'version_conflict',
        'adversarial',
        'table',
        'procedural',
    ],
)
def test_managed_import_accepts_curated_rag_question_types(query_type):
    payload = package()
    payload['cases'][0]['query_type'] = query_type
    if query_type == 'multi_hop':
        payload['cases'][0]['expected']['evidence'].append(
            {'doc_id': 'doc-2', 'quote': '另一段支持答案的证据'}
        )

    valid = assets.validate_upload('cases.json', json.dumps(payload).encode(), {})

    assert valid['valid'], valid['errors']


@pytest.mark.parametrize('query_type', ['no_evidence', 'permission_denied'])
def test_managed_refusal_types_cannot_be_uploaded_as_answer_cases(query_type):
    payload = package()
    payload['cases'][0]['query_type'] = query_type

    invalid = assets.validate_upload('cases.json', json.dumps(payload).encode(), {})

    assert not invalid['valid']
    assert any('拒答原因、无答案或权限题型' in item['message'] for item in invalid['errors'])


@pytest.mark.parametrize('dispatch_type', ['initial', 'resume', 'recovery', 'admin_retry'])
def test_dispatch_preserves_cancel_and_pause_flags(monkeypatch, dispatch_type):
    from types import SimpleNamespace

    from backend.models.task import TaskRecord
    from backend.services import task_service
    from backend.tasks import agent_tasks, task_manager

    record = TaskRecord(id='control-probe', user_id='1', graph_name='rag_eval')
    monkeypatch.setattr(task_manager, 'clear_flags', lambda _: pytest.fail('派发不得清除已经送达的控制意图'))
    sent = []
    monkeypatch.setattr(agent_tasks.execute_agent_task, 'apply_async', lambda **kwargs: sent.append(kwargs) or SimpleNamespace(id='celery-probe'))
    monkeypatch.setattr(task_service, 'mark_queued', lambda *args, **kwargs: None)
    assert task_manager.enqueue_task(record, dispatch_type=dispatch_type) == 'celery-probe'
    assert sent == [{'args': ['control-probe'], 'queue': 'evaluation'}]


# ── 批次 6d：load_suite_config veto_rules 透传 ───────────────


def _write_suite(tmp_path, module: str, selection: str, payload: dict):
    suite_dir = tmp_path / module / 'suites'
    suite_dir.mkdir(parents=True, exist_ok=True)
    (suite_dir / f'{selection}.json').write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')


def test_suite_config_passes_through_veto_rules(tmp_path, monkeypatch):
    """suite JSON 声明的 veto_rules 原样透传；治理字段并存。"""
    from backend.evaluation.dataset import loader

    monkeypatch.setattr(loader, 'DATASET_DIR', tmp_path)
    _write_suite(tmp_path, 'sql', 'with_veto', {
        'name': 'with_veto', 'min_samples': 8,
        'veto_rules': ['safety_reject_violation'],
    })
    config = loader.load_suite_config('sql', 'with_veto')
    assert config['veto_rules'] == ['safety_reject_violation']
    assert config['min_samples'] == 8
    assert config['content_hash']


def test_suite_config_absent_veto_rules_is_none(tmp_path, monkeypatch):
    """未声明 veto_rules → None（runner 走默认启用），向后兼容。"""
    from backend.evaluation.dataset import loader

    monkeypatch.setattr(loader, 'DATASET_DIR', tmp_path)
    _write_suite(tmp_path, 'rag', 'legacy', {'name': 'legacy', 'min_samples': 8})
    config = loader.load_suite_config('rag', 'legacy')
    assert config['veto_rules'] is None


def test_suite_config_empty_veto_rules_preserved(tmp_path, monkeypatch):
    """veto_rules=[] 显式关闭 → 保留空列表（区别于未声明 None）。"""
    from backend.evaluation.dataset import loader

    monkeypatch.setattr(loader, 'DATASET_DIR', tmp_path)
    _write_suite(tmp_path, 'sql', 'no_veto', {'name': 'no_veto', 'veto_rules': []})
    config = loader.load_suite_config('sql', 'no_veto')
    assert config['veto_rules'] == []


def test_suite_config_missing_file_returns_empty(tmp_path, monkeypatch):
    """suite 不存在 → 空 dict（调用方走全局缺省，原有契约不变）。"""
    from backend.evaluation.dataset import loader

    monkeypatch.setattr(loader, 'DATASET_DIR', tmp_path)
    assert loader.load_suite_config('sql', 'nonexistent') == {}
