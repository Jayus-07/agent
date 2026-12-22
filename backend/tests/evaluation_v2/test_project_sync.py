"""项目题集同步引擎的编排回归：自动批准、失败转人工、版本发布合并。"""

from types import SimpleNamespace

from backend.evaluation_v2 import project_sync


def _case(case_id: str, doc: str, snippet: str):
    return SimpleNamespace(
        id=case_id,
        question=f"问题 {case_id}",
        expected={
            "should_reject": False,
            "required_docs": [doc],
            "required_facts": [snippet],
            "expected_answer": snippet,
            "relevant_snippets": [snippet],
            "ground_truth_context": [{"sample_id": doc, "source_doc": doc, "text": snippet}],
        },
        metadata={"kb_id": "rag_eval_kb", "dataset_version": "6.0.0"},
    )


def _patch_transaction(monkeypatch):
    """同步引擎用事务读取题集键与既有用例；回归里用替身游标返回空结果，不连数据库。"""
    from contextlib import contextmanager
    from unittest.mock import MagicMock

    cursor = MagicMock()
    cursor.fetchall.return_value = []

    @contextmanager
    def fake_transaction(_tenant_id):
        yield None, cursor

    monkeypatch.setattr(project_sync, "_transaction", fake_transaction)


def test_sync_routes_pass_and_fail_cases_and_publishes_merged_version(monkeypatch):
    _patch_transaction(monkeypatch)
    created = []
    reviews = []
    published = []

    def fake_verify(claims, actor, principal):
        return [dict(claim, verified_by=actor, verified_at="2026-12-12T00:00:00Z",
                     anchor_text_hash="d" * 64) for claim in claims]

    monkeypatch.setattr(
        "backend.app.api.routes.evaluation_subroutes.base.verify_evidence_anchors", fake_verify)
    monkeypatch.setattr(
        "backend.app.api.routes.evaluation_subroutes.base.verify_evidence_anchors", fake_verify)

    def fake_bulk(tenant_id, actor, *, source_kind, payloads, request_id):
        start = len(created)
        rows = [{"candidate_id": f"cand-{start + index}", "revision": 1} for index, _p in enumerate(payloads)]
        created.extend(rows)
        return rows

    monkeypatch.setattr(project_sync, "create_candidates_bulk", fake_bulk)

    def fake_review(tenant_id, actor, candidate_id, *, expected_revision, verdict, rationale, **kwargs):
        reviews.append({"candidate_id": candidate_id, "verdict": verdict, "kwargs": kwargs})
        case_ref = kwargs["evidence"][0]["anchor_id"]
        return {"promoted_case_id": f"case-{case_ref}", "promoted_case_revision": 1}

    monkeypatch.setattr(project_sync, "review_candidate", fake_review)
    monkeypatch.setattr(
        project_sync, "list_dataset_versions",
        lambda tenant_id, dataset_id: [{"version": "1.0.0", "status": "published", "dataset_version_id": "old-ver"}],
    )
    monkeypatch.setattr(
        project_sync, "_latest_version_case_ids",
        lambda tenant_id, dataset_id: [("case-existing", 1)],
    )

    def fake_publish(tenant_id, actor, dataset_id, *, version, case_ids):
        published.append({"dataset_id": dataset_id, "version": version, "case_ids": case_ids})

    monkeypatch.setattr(project_sync, "publish_dataset_version", fake_publish)

    documents = [{
        "doc_id": "doc-1", "file_hash": "a" * 64,
        "version_id": "gen-1", "file_name": "faq_only.md",
    }]
    fulltext = [
        {"doc_id": "doc-1", "chunk_id": "UF-03-02_0", "text": "Q:年假怎么申请? A:请在 OA 系统提交年假申请,经直属上级审批、HR 备案后生效。(编号 FAQ-001)"},
        {"doc_id": "doc-1", "chunk_id": "UF-03-02_1", "text": "Q:年假需要提前多久申请? A:年假一般需提前 2 个工作日申请,紧急情况可事后补办。(编号 FAQ-002)"},
        {"doc_id": "doc-1", "chunk_id": "UF-03-02_2", "text": "Q:病假怎么申请? A:请在 OA 系统提交病假申请,经直属上级审批、HR 备案后生效。(编号 FAQ-005)"},
    ]
    snapshot = {"kb_id": "rag_eval_kb", "documents": documents, "fulltext": fulltext}
    manifest_documents = [
        {"fixture_doc_id": "UF-03-02", "source_file": "fixtures/files/faq_only.md", "sha256": "a" * 64},
        {"fixture_doc_id": "UF-99-99", "source_file": "fixtures/files/missing.md", "sha256": "b" * 64},
    ]
    cases = [
        _case("UFQ-001", "faq_only.md", "请在 OA 系统提交年假申请,经直属上级审批、HR 备案后生效。(编号 FAQ-001)"),
        # 声明文件不在快照 → 失败转人工
        _case("UFQ-099", "missing.md", "不存在的内容"),
    ]

    result = project_sync.sync_project_suite(
        "default", "user:admin",
        module="rag", selection="sync-test",
        snapshot=snapshot,
        daily_dataset_id="11111111-1111-1111-1111-111111111111",
        manual_dataset_id="22222222-2222-2222-2222-222222222222",
        daily_dataset_key="rag-daily", manual_dataset_key="rag-manual",
        cases=cases, fixture_manifest_documents=manifest_documents,
    )

    assert result["total"] == 2
    assert result["auto_approved"] == 1
    assert result["to_manual"] == 1
    assert len(reviews) == 1 and reviews[0]["verdict"] == "approved"
    assert result["published_version"] == "1.0.1"
    # 发布合并既有用例与新批准用例
    assert published[0]["case_ids"] == [("case-existing", 1), ("case-UF-03-02_0", 1)]
    # 转人工候选带失败原因
    assert result["manual"][0]["case"] == "UFQ-099"
    assert "在快照中不存在" in result["manual"][0]["reason"]


def test_sync_fails_closed_when_quote_hits_multiple_anchors(monkeypatch):
    _patch_transaction(monkeypatch)
    monkeypatch.setattr(
        "backend.app.api.routes.evaluation_subroutes.base.verify_evidence_anchors",
        lambda claims, actor, principal: claims)
    monkeypatch.setattr(
        "backend.app.api.routes.evaluation_subroutes.base.verify_evidence_anchors",
        lambda claims, actor, principal: claims)
    monkeypatch.setattr(
        project_sync, "create_candidates_bulk",
        lambda tenant_id, actor, *, source_kind, payloads, request_id: [
            {"candidate_id": "cand-1", "revision": 1}
        ],
    )
    reviewed = []
    monkeypatch.setattr(
        project_sync, "review_candidate",
        lambda tenant_id, actor, candidate_id, **kwargs: reviewed.append(candidate_id),
    )
    monkeypatch.setattr(project_sync, "publish_dataset_version", lambda *a, **k: None)

    documents = [{"doc_id": "doc-1", "file_hash": "c" * 64, "version_id": "gen-1", "file_name": "preamble.md"}]
    fulltext = [
        {"doc_id": "doc-1", "chunk_id": "UF-05-02_0", "text": "版本说明：本制度 V2.3 于 2024-01-01 生效，替代 V2.2。"},
        {"doc_id": "doc-1", "chunk_id": "UF-05-02_1", "text": "版本说明：本制度 V2.3 于 2024-01-01 生效，替代 V2.2。适用范围：全体员工。"},
    ]
    snapshot = {"documents": documents, "fulltext": fulltext}
    manifest = [{"fixture_doc_id": "UF-05-02", "source_file": "x/preamble.md", "sha256": "c" * 64}]

    result = project_sync.sync_project_suite(
        "default", "user:admin",
        module="rag", selection="sync-ambiguous",
        snapshot=snapshot,
        daily_dataset_id="33333333-3333-3333-3333-333333333331",
        manual_dataset_id="33333333-3333-3333-3333-333333333332",
        daily_dataset_key="rag-daily", manual_dataset_key="rag-manual",
        cases=[_case("UFQ-007", "preamble.md", "本制度 V2.3 于 2024-01-01 生效，替代 V2.2。")],
        fixture_manifest_documents=manifest,
    )

    assert result["auto_approved"] == 0 and result["to_manual"] == 1
    assert not reviewed
    assert "2 个锚点" in result["manual"][0]["reason"]
