import asyncio
from contextlib import contextmanager
import hashlib
from types import SimpleNamespace
import uuid

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from backend.app.api.deps import OperatorIdentity
from backend.app.api.identity import Identity
from backend.app.api.routes.evaluation_subroutes.datasets import (
    _validate_imported_source_binding,
)


SNAPSHOT_ID = "a" * 24
KB_ID = "rag_eval_kb"
DOC_ID = "doc-faq-1"
DOC_VERSION = "generation-6"
SOURCE_FILE = "faq_only.md"
SOURCE_HASH = "b" * 64
CHUNK_ID = "chunk-faq-1"
CHUNK_CONTENT = "Q: 年假怎么申请？ A: 请在 OA 系统提交年假申请，经直属上级审批、HR 备案后生效。"
QUOTE = "请在 OA 系统提交年假申请，经直属上级审批、HR 备案后生效。"


def _binding_inputs():
    payload = {
        "input": {"query": "年假怎么申请？"},
        "metadata": {
            "tags": [
                f"source_kb:{KB_ID}",
                f"source_file_sha256:{SOURCE_HASH}",
            ],
        },
        "proposed_facts": [{
            "behavior": "answer",
            "required_facts": [QUOTE],
        }],
        "proposed_evidence": [{
            "doc_id": DOC_ID,
            "source_file": SOURCE_FILE,
            "quote": QUOTE,
        }],
    }
    claim = {
        "kb_id": KB_ID,
        "doc_id": DOC_ID,
        "doc_version": DOC_VERSION,
        "anchor_id": CHUNK_ID,
        "quote": QUOTE,
        "snapshot_id": SNAPSHOT_ID,
        "source_file": SOURCE_FILE,
        "source_content_hash": SOURCE_HASH,
    }
    anchor_hash = hashlib.sha256(CHUNK_CONTENT.encode("utf-8")).hexdigest()
    verified = [{
        **claim,
        "anchor_text_hash": anchor_hash,
        "source_content_hash": SOURCE_HASH,
    }]
    snapshot = {
        "snapshot_id": SNAPSHOT_ID,
        "tenant_id": "tenant-a",
        "kb_id": KB_ID,
        "documents": [{
            "doc_id": DOC_ID,
            "version_id": DOC_VERSION,
            "file_name": SOURCE_FILE,
            "file_hash": SOURCE_HASH,
        }],
        "fulltext": [{
            "doc_id": DOC_ID,
            "chunk_id": CHUNK_ID,
            "content": CHUNK_CONTENT,
        }],
    }
    return payload, [claim], verified, snapshot


def test_imported_candidate_accepts_exact_unique_snapshot_source(monkeypatch):
    from backend.evaluation import corpus_snapshots

    payload, claims, verified, snapshot = _binding_inputs()
    monkeypatch.setattr(corpus_snapshots, "load", lambda snapshot_id: snapshot)

    assert _validate_imported_source_binding(
        payload, claims, verified, source_kind="import",
    ) is None


def test_candidate_review_context_returns_persisted_source_kind(monkeypatch):
    from backend.evaluation_v2.repositories import candidates

    class Cursor:
        query = ""

        def execute(self, query, _params):
            self.query = query

        def fetchone(self):
            return {"source_kind": "import", "payload_json": {"input": {"query": "Q"}}}

    cursor = Cursor()

    @contextmanager
    def fake_transaction(_tenant_id):
        yield None, cursor

    monkeypatch.setattr(candidates, "_transaction", fake_transaction)
    monkeypatch.setattr(candidates, "_candidate_domain", lambda *_args: "rag")

    result = candidates.get_candidate_review_context(
        "tenant-a", "62000000-0000-4000-8000-000000000001",
    )

    assert "source_kind" in cursor.query
    assert result["source_kind"] == "import"
    assert result["domain"] == "rag"


@pytest.mark.parametrize("missing_tag", ["source_kb", "source_file_sha256"])
def test_imported_candidate_rejects_missing_source_provenance(missing_tag):
    payload, claims, verified, _snapshot = _binding_inputs()
    payload["metadata"]["tags"] = [
        tag for tag in payload["metadata"]["tags"]
        if not tag.startswith(f"{missing_tag}:")
    ]

    with pytest.raises(ValueError, match="来源知识库或文件哈希"):
        _validate_imported_source_binding(
            payload, claims, verified, source_kind="import",
        )


@pytest.mark.parametrize("conflict", ["kb", "hash", "version", "anchor"])
def test_imported_candidate_rejects_conflicting_snapshot_binding(monkeypatch, conflict):
    from backend.evaluation import corpus_snapshots

    payload, claims, verified, snapshot = _binding_inputs()
    if conflict == "kb":
        claims[0]["kb_id"] = "another_kb"
    elif conflict == "hash":
        claims[0]["source_content_hash"] = "c" * 64
    elif conflict == "version":
        claims[0]["doc_version"] = "generation-old"
    else:
        claims[0]["anchor_id"] = "different-chunk"
    monkeypatch.setattr(corpus_snapshots, "load", lambda snapshot_id: snapshot)

    with pytest.raises(ValueError):
        _validate_imported_source_binding(
            payload, claims, verified, source_kind="import",
        )


def test_imported_candidate_rejects_duplicate_source_chunks(monkeypatch):
    from backend.evaluation import corpus_snapshots

    payload, claims, verified, snapshot = _binding_inputs()
    snapshot["fulltext"].append({
        "doc_id": DOC_ID,
        "chunk_id": "overlap-copy",
        "content": f"补充段落：{QUOTE}",
    })
    monkeypatch.setattr(corpus_snapshots, "load", lambda snapshot_id: snapshot)

    with pytest.raises(ValueError, match="唯一稳定锚点"):
        _validate_imported_source_binding(
            payload, claims, verified, source_kind="import",
        )


def test_evidence_anchor_verification_matches_active_document_to_snapshot(monkeypatch):
    from backend.app.api.routes.evaluation_subroutes.base import verify_evidence_anchors
    from backend.evaluation import corpus_snapshots
    from backend.rag.authz import RagAuthorization

    payload, claims, _verified, snapshot = _binding_inputs()
    claim = {
        **claims[0],
        "source_content_hash": SOURCE_HASH,
    }
    monkeypatch.setattr(
        RagAuthorization,
        "build",
        staticmethod(lambda _principal: SimpleNamespace(kb_scope=frozenset({KB_ID}))),
    )
    monkeypatch.setattr(corpus_snapshots, "load", lambda _snapshot_id: snapshot)

    class Registry:
        def list_by_kb(self, kb_id):
            assert kb_id == KB_ID
            return [{
                "doc_id": DOC_ID,
                "version_id": DOC_VERSION,
                "file_name": SOURCE_FILE,
                "file_hash": SOURCE_HASH,
                "status": "active",
            }]

    class ChunkStore:
        def get_by_doc_id(self, doc_id):
            assert doc_id == DOC_ID
            return [{
                "kb_id": KB_ID,
                "doc_id": DOC_ID,
                "chunk_id": CHUNK_ID,
                "content": CHUNK_CONTENT,
            }]

    verified = verify_evidence_anchors(
        [claim],
        "user:admin",
        SimpleNamespace(tenant_id="tenant-a"),
        registry=Registry(),
        chunk_store=ChunkStore(),
    )

    assert verified[0]["snapshot_id"] == SNAPSHOT_ID
    assert verified[0]["doc_version"] == DOC_VERSION
    assert verified[0]["source_file"] == SOURCE_FILE
    assert verified[0]["source_content_hash"] == SOURCE_HASH
    assert verified[0]["anchor_id"] == CHUNK_ID


def test_import_review_does_not_write_when_source_provenance_is_missing(monkeypatch):
    import backend.app.api.routes.evaluation_v2 as routes

    payload, claims, verified, _snapshot = _binding_inputs()
    payload["metadata"]["tags"] = ["source_project:tests/rag.jsonl"]
    captured = {"review_written": False}

    async def direct_to_thread(func, *args, **kwargs):
        return func(*args, **kwargs)

    monkeypatch.setattr(routes.asyncio, "to_thread", direct_to_thread)
    monkeypatch.setattr(
        routes.repository,
        "get_candidate_review_context",
        lambda *_args: {
            "domain": "rag",
            "source_kind": "import",
            "payload": payload,
        },
    )
    monkeypatch.setattr(routes, "verify_evidence_anchors", lambda *_args: verified)

    def write_review(*_args, **_kwargs):
        captured["review_written"] = True
        return {"review_status": "approved"}

    monkeypatch.setattr(routes.repository, "review_candidate", write_review)
    body = routes.CandidateReview.model_validate({
        "expected_revision": 1,
        "verdict": "approved",
        "rationale": "已核对题目来源与证据。",
        "expected": {
            "behavior": "answer",
            "reference_answer": QUOTE,
            "required_facts": [QUOTE],
        },
        "evidence": claims,
    })

    with pytest.raises(HTTPException) as exc:
        asyncio.run(routes.review_candidate(
            candidate_id=uuid.UUID("62000000-0000-4000-8000-000000000001"),
            body=body,
            request=Request({"type": "http", "headers": []}),
            identity=Identity(user_id="admin", tenant_id="tenant-a"),
            actor=OperatorIdentity(role="admin", actor="user:admin"),
        ))

    assert exc.value.status_code == 422
    assert captured["review_written"] is False


def test_evidence_search_filters_to_the_declared_source_document(monkeypatch):
    from backend.app.api.routes.evaluation_subroutes import datasets as routes
    from backend.rag.authz import RagAuthorization

    snapshot = {
        "snapshot_id": SNAPSHOT_ID,
        "tenant_id": "tenant-a",
        "kb_id": KB_ID,
        "documents": [
            {
                "doc_id": DOC_ID,
                "version_id": DOC_VERSION,
                "file_name": SOURCE_FILE,
                "file_hash": SOURCE_HASH,
            },
            {
                "doc_id": "doc-other",
                "version_id": "generation-5",
                "file_name": "other.md",
                "file_hash": "d" * 64,
            },
        ],
        "fulltext": [
            {"kb_id": KB_ID, "doc_id": DOC_ID, "chunk_id": CHUNK_ID, "content": CHUNK_CONTENT},
            {"kb_id": KB_ID, "doc_id": "doc-other", "chunk_id": "other-chunk", "content": "其他资料"},
        ],
    }
    seen = {}

    async def direct_to_thread(func, *args, **kwargs):
        return func(*args, **kwargs)

    monkeypatch.setattr(routes, "facade", SimpleNamespace(load=lambda _snapshot_id: snapshot))
    monkeypatch.setattr(routes.asyncio, "to_thread", direct_to_thread)
    monkeypatch.setattr(
        RagAuthorization,
        "build",
        staticmethod(lambda _principal: SimpleNamespace(can_search_kb=lambda _kb: True)),
    )

    def search_evidence(fulltext, query, top_k):
        seen["doc_ids"] = {row["doc_id"] for row in fulltext}
        return [{
            "doc_id": DOC_ID,
            "chunk_id": CHUNK_ID,
            "chunk_index": 0,
            "title": SOURCE_FILE,
            "snippet": CHUNK_CONTENT,
            "content": CHUNK_CONTENT,
            "score": 1.0,
        }]

    monkeypatch.setattr("backend.evaluation_v2.evidence_search.search_evidence", search_evidence)
    result = asyncio.run(routes.search_dataset_evidence(
        routes.EvidenceSearchCreate.model_validate({
            "snapshot_id": SNAPSHOT_ID,
            "query": "年假怎么申请",
            "source_doc_id": DOC_ID,
            "source_file": SOURCE_FILE,
            "source_content_hash": SOURCE_HASH,
        }),
        identity=Identity(user_id="admin", tenant_id="tenant-a"),
        actor=OperatorIdentity(role="admin", actor="user:admin"),
        principal=SimpleNamespace(tenant_id="tenant-a"),
    ))

    assert seen["doc_ids"] == {DOC_ID}
    assert result["items"][0]["snapshot_id"] == SNAPSHOT_ID
    assert result["items"][0]["doc_version"] == DOC_VERSION
    assert result["items"][0]["source_file"] == SOURCE_FILE
    assert result["items"][0]["source_content_hash"] == SOURCE_HASH


def test_evidence_search_rejects_source_hash_conflict(monkeypatch):
    from backend.app.api.routes.evaluation_subroutes import datasets as routes
    from backend.rag.authz import RagAuthorization

    payload, _claims, _verified, snapshot = _binding_inputs()
    monkeypatch.setattr(routes, "facade", SimpleNamespace(load=lambda _snapshot_id: snapshot))
    monkeypatch.setattr(
        RagAuthorization,
        "build",
        staticmethod(lambda _principal: SimpleNamespace(can_search_kb=lambda _kb: True)),
    )
    body = routes.EvidenceSearchCreate.model_validate({
        "snapshot_id": SNAPSHOT_ID,
        "query": "年假怎么申请",
        "source_doc_id": DOC_ID,
        "source_file": SOURCE_FILE,
        "source_content_hash": "c" * 64,
    })

    with pytest.raises(HTTPException) as exc:
        asyncio.run(routes.search_dataset_evidence(
            body,
            identity=Identity(user_id="admin", tenant_id="tenant-a"),
            actor=OperatorIdentity(role="admin", actor="user:admin"),
            principal=SimpleNamespace(tenant_id="tenant-a"),
        ))

    assert exc.value.status_code == 409
