"""旅游 V2 AI 草案 owner/tenant 读写隔离与 API 拒绝契约回归。

契约见 docs/auth/authorization-standard.md §4 与 AU-03/AU-04。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from threading import Barrier, RLock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.tests.travel_v2.test_trip_document import valid_document
from backend.travel_v2.api import trips as trips_api
from backend.travel_v2.models.trip import TripDocumentV2
from backend.travel_v2.services.trip_ai_edit_service import TripAIEditService
from backend.travel_v2.services.trip_edit_service import TripEditService


class DraftConnection:
    def __enter__(self):
        return self

    def __exit__(self, *_exc_info):
        return False

    def cursor(self):
        return nullcontext(object())


class TransactionalDraftConnection(DraftConnection):
    """模拟单连接事务；失败回滚各仓储内存状态，锁模拟行级串行化。"""

    def __init__(self, stores, lock):
        self.stores = stores
        self.lock = lock
        self.snapshots = []

    def __enter__(self):
        self.lock.acquire()
        self.snapshots = [deepcopy(store.__dict__) for store in self.stores]
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        try:
            if exc_type is not None:
                for store, snapshot in zip(self.stores, self.snapshots):
                    store.__dict__.clear()
                    store.__dict__.update(snapshot)
        finally:
            self.lock.release()
        return False


def use_transactional_fake(service, *stores):
    lock = RLock()
    service._connect = lambda: TransactionalDraftConnection(stores, lock)

class TripRepositoryFake:
    def __init__(self, revision: int = 1):
        self.current = {
            "trip_id": "trip-1", "tenant_id": "tenant-1",
            "owner_id": "owner-1", "title": "杭州一日",
            "revision": revision, "document": valid_document(),
        }

    def get(self, _cursor, trip_id, *, tenant_id, owner_id, for_update=False):
        if (
            str(trip_id) != self.current["trip_id"]
            or tenant_id != self.current["tenant_id"]
            or owner_id != self.current["owner_id"]
        ):
            return None
        assert for_update is True
        return deepcopy(self.current)

    def update_document_cas(
        self, _cursor, *, trip_id, tenant_id, owner_id, expected_revision,
        title, document,
    ):
        if (
            str(trip_id) != self.current["trip_id"]
            or tenant_id != self.current["tenant_id"]
            or owner_id != self.current["owner_id"]
            or expected_revision != self.current["revision"]
        ):
            return 0
        self.current.update({
            "revision": expected_revision + 1,
            "title": title,
            "document": deepcopy(document),
        })
        return 1


class RevisionRepositoryFake:
    def __init__(self):
        self.rows = []

    def insert(self, _cursor, **values):
        self.rows.append(values)


class EditOperationRepositoryFake:
    def __init__(self):
        self.rows = {}
        self.trip_id = "trip-1"

    def get_by_key(self, _cursor, trip_id, key, *, tenant_id, owner_id):
        if (
            str(trip_id) != self.trip_id
            or tenant_id != "tenant-1"
            or owner_id != "owner-1"
        ):
            return None
        return self.rows.get(key)

    def insert(self, _cursor, **values):
        self.rows[values["idempotency_key"]] = {
            **values, "request_sha256": values["request_sha256"],
            "response": deepcopy(values["response"]),
        }


class AIEditRequestRepositoryFake:
    def __init__(self, *, expires_at: datetime | None = None):
        self.request = {
            "request_id": "request-1", "idempotency_key": "op-1",
            "request_sha256": "a" * 64, "expected_revision": 1,
            "trip_id": "trip-1", "tenant_id": "tenant-1",
            "owner_id": "owner-1",
            "status": "processing", "response": {}, "metadata": {},
        }
        self.pending_id = "draft-1"
        expiration = expires_at or datetime.now(timezone.utc) + timedelta(minutes=5)
        operation = {"op": "update_item", "item_id": "item-1", "start_time": "10:00"}
        response = {
            "status": "pending_confirmation", "saved": False,
            "trip_id": "trip-1", "base_revision": 1,
            "operation_key": "op-1", "pending_id": self.pending_id,
            "pending_confirmation": {
                "pending_id": self.pending_id,
                "status": "pending_confirmation", "base_revision": 1,
                "expires_at": expiration.isoformat(),
                "change_summary": "调整西湖时间",
                "diff": {"changes": [{
                    "item_id": "item-1", "item_title": "西湖",
                    "field": "start_time", "before": "09:00", "after": "10:00",
                }]},
            },
        }
        self.request.update({
            "status": "pending_confirmation", "response": response,
            "metadata": {"pending_confirmation": {
                "operation": operation, "change_summary": "调整西湖时间",
            }},
        })
        self.transitions = []

    def _matches_scope(self, *, trip_id, tenant_id, owner_id) -> bool:
        return (
            str(trip_id) == self.request["trip_id"]
            and tenant_id == self.request["tenant_id"]
            and owner_id == self.request["owner_id"]
        )

    def get(
        self, _cursor, *, trip_id, tenant_id, owner_id, idempotency_key,
        **_scope,
    ):
        if (
            not self._matches_scope(
                trip_id=trip_id, tenant_id=tenant_id, owner_id=owner_id,
            )
            or idempotency_key != self.request["idempotency_key"]
        ):
            return None
        return deepcopy(self.request)

    def get_pending_confirmation(
        self, _cursor, *, trip_id, tenant_id, owner_id, pending_id,
        **_scope,
    ):
        if (
            not self._matches_scope(
                trip_id=trip_id, tenant_id=tenant_id, owner_id=owner_id,
            )
            or str(pending_id) != self.pending_id
        ):
            return None
        return deepcopy(self.request)

    def finish_pending_confirmation(self, _cursor, *, response, metadata, **_scope):
        self.request.update({
            "status": "pending_confirmation",
            "response": deepcopy(response), "metadata": deepcopy(metadata),
        })

    def transition_pending_confirmation(
        self, _cursor, *, status, response, **_scope,
    ):
        assert self.request["status"] == "pending_confirmation"
        self.transitions.append(status)
        self.request.update({"status": status, "response": deepcopy(response)})

    def finish(self, _cursor, *, status, response, metadata, **_scope):
        self.request.update({
            "status": status, "response": deepcopy(response),
            "metadata": deepcopy(metadata),
        })


def make_service(*, revision: int = 1, expires_at: datetime | None = None):
    trips = TripRepositoryFake(revision=revision)
    revisions = RevisionRepositoryFake()
    operations = EditOperationRepositoryFake()
    requests = AIEditRequestRepositoryFake(expires_at=expires_at)
    service = TripEditService(
        connect=DraftConnection,
        trip_repository=trips,
        revision_repository=revisions,
        edit_operation_repository=operations,
        ai_edit_request_repository=requests,
    )
    return service, trips, revisions, operations, requests


def test_persist_ai_draft_does_not_write_active_trip_or_revision():
    service, trips, revisions, operations, requests = make_service()
    requests.request["status"] = "processing"
    original = deepcopy(trips.current)
    response = deepcopy(requests.request["response"])
    metadata = deepcopy(requests.request["metadata"])

    result = service.persist_ai_pending_confirmation(
        trip_id="trip-1", tenant_id="tenant-1", owner_id="owner-1",
        expected_revision=1, idempotency_key="op-1", request_id="request-1",
        request_sha256="a" * 64, response=response, metadata=metadata,
    )

    assert result["status"] == "pending_confirmation"
    assert requests.request["status"] == "pending_confirmation"
    assert trips.current == original
    assert revisions.rows == []
    assert operations.rows == {}


def test_confirm_second_day_afternoon_edit_preserves_day_one_and_lodging():
    service, trips, revisions, operations, requests = make_service()
    document = deepcopy(trips.current["document"])
    document["brief"]["day_count"] = 2
    second_day = deepcopy(document["days"][0])
    second_day.update({"day_id": "day-2", "date": "2026-10-21", "title": "第二天"})
    second_day["items"][0].update({
        "item_id": "item-day-2",
        "title": "灵隐寺",
        "start_time": "14:00",
        "place": {
            "place_id": "lingyin-temple",
            "name": "灵隐寺",
            "lat": 30.24,
            "lng": 120.15,
            "address": "杭州市西湖区",
            "facts": {
                "verification": "verified",
                "source": "synthetic-test",
                "observed_at": "2026-10-19T08:00:00+08:00",
            },
        },
    })
    document["days"].append(second_day)
    document["arrangements"] = {
        "lodgings": [{
            "selection_id": "hotel:synthetic-1",
            "merchant": {
                "merchant_id": "synthetic-hotel-1",
                "name": "合成西湖酒店",
                "address": "杭州市西湖区",
                "lat": 30.24,
                "lng": 120.15,
                "rating": 4.5,
                "open_status": "未知",
                "source": "synthetic-test",
                "observed_at": "2026-10-19T08:00:00+08:00",
            },
            "check_in": "2026-10-20",
            "check_out": "2026-10-22",
            "source": "synthetic-test",
            "queried_at": "2026-10-19T08:00:00+08:00",
            "verification": "unknown",
            "booking_status": "not_booked",
            "nightly_price_cny": None,
        }],
        "intercity_trains": [],
    }
    trips.current["document"] = document
    normalized_before = TripDocumentV2.model_validate(document).model_dump(mode="json")
    day_one_before = deepcopy(normalized_before["days"][0])
    lodging_before = deepcopy(normalized_before["arrangements"]["lodgings"])
    requests.request["metadata"]["pending_confirmation"]["operation"] = {
        "op": "update_item", "item_id": "item-day-2", "start_time": "15:00",
    }
    requests.request["metadata"]["pending_confirmation"]["change_summary"] = "调整第二天下午"
    requests.request["response"]["pending_confirmation"]["change_summary"] = "调整第二天下午"
    requests.request["response"]["pending_confirmation"]["diff"] = {"changes": [{
        "item_id": "item-day-2", "item_title": "灵隐寺", "field": "start_time",
        "before": "14:00", "after": "15:00",
    }]}
    result = service.confirm_ai_edit_draft(
        trip_id="trip-1", tenant_id="tenant-1", owner_id="owner-1",
        actor_id="owner-1", pending_id="draft-1",
    )

    assert result["status"] == "succeeded", result
    assert trips.current["revision"] == 2
    assert trips.current["document"]["days"][0] == day_one_before
    assert trips.current["document"]["days"][1]["items"][0]["start_time"] == "15:00"
    assert trips.current["document"]["arrangements"]["lodgings"] == lodging_before
    assert len(revisions.rows) == 1
    assert operations.rows["op-1"]["response"]["document"] == trips.current["document"]


def test_confirm_ai_draft_writes_one_revision_and_duplicate_replays():
    service, trips, revisions, operations, requests = make_service()

    result = service.confirm_ai_edit_draft(
        trip_id="trip-1", tenant_id="tenant-1", owner_id="owner-1",
        actor_id="owner-1", pending_id="draft-1",
    )
    repeated = service.confirm_ai_edit_draft(
        trip_id="trip-1", tenant_id="tenant-1", owner_id="owner-1",
        actor_id="owner-1", pending_id="draft-1",
    )
    late_cancel = service.cancel_ai_edit_draft(
        trip_id="trip-1", tenant_id="tenant-1", owner_id="owner-1",
        pending_id="draft-1",
    )

    assert result["status"] == "succeeded"
    assert result["saved"] is True
    assert trips.current["revision"] == 2
    assert trips.current["document"]["days"][0]["items"][0]["start_time"] == "10:00"
    assert len(revisions.rows) == 1
    assert len(operations.rows) == 1
    assert requests.transitions == ["succeeded"]
    assert repeated["replayed"] is True
    assert repeated["status"] == "succeeded"
    assert repeated["pending_confirmation"]["status"] == "consumed"
    assert late_cancel["status"] == "succeeded"
    assert len(revisions.rows) == 1


def test_cancel_and_expired_ai_drafts_never_write_a_revision():
    service, trips, revisions, operations, requests = make_service()
    original_trip = deepcopy(trips.current)
    cancelled = service.cancel_ai_edit_draft(
        trip_id="trip-1", tenant_id="tenant-1", owner_id="owner-1",
        pending_id="draft-1",
    )
    late_confirm = service.confirm_ai_edit_draft(
        trip_id="trip-1", tenant_id="tenant-1", owner_id="owner-1",
        actor_id="owner-1", pending_id="draft-1",
    )
    assert cancelled["status"] == "cancelled"
    assert late_confirm["status"] == "cancelled"
    assert requests.transitions == ["cancelled"]
    assert trips.current == original_trip
    assert revisions.rows == []
    assert operations.rows == {}

    expired_service, expired_trips, expired_revisions, expired_ops, expired_requests = make_service(
        expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
    )
    expired_original_trip = deepcopy(expired_trips.current)
    expired = expired_service.confirm_ai_edit_draft(
        trip_id="trip-1", tenant_id="tenant-1", owner_id="owner-1",
        actor_id="owner-1", pending_id="draft-1",
    )
    assert expired["status"] == "expired"
    assert expired_requests.transitions == ["expired"]
    assert expired_trips.current == expired_original_trip
    assert expired_revisions.rows == []
    assert expired_ops.rows == {}


def test_outdated_ai_draft_is_rejected_without_writing_a_revision():
    service, trips, revisions, operations, requests = make_service(revision=2)

    result = service.confirm_ai_edit_draft(
        trip_id="trip-1", tenant_id="tenant-1", owner_id="owner-1",
        actor_id="owner-1", pending_id="draft-1",
    )

    assert result["status"] == "failed"
    assert result["code"] == "VERSION_CONFLICT"
    assert requests.transitions == ["failed"]
    assert trips.current["revision"] == 2
    assert revisions.rows == []
    assert operations.rows == {}


def test_confirmation_rejects_empty_diff_without_writing_a_revision():
    service, trips, revisions, operations, requests = make_service()
    requests.request["response"]["pending_confirmation"]["diff"]["changes"] = []

    result = service.confirm_ai_edit_draft(
        trip_id="trip-1", tenant_id="tenant-1", owner_id="owner-1",
        actor_id="owner-1", pending_id="draft-1",
    )

    assert result["status"] == "failed"
    assert result["code"] == "AI_EDIT_NO_CHANGES"
    assert requests.transitions == ["failed"]
    assert trips.current["revision"] == 1
    assert revisions.rows == []
    assert operations.rows == {}

def test_concurrent_duplicate_confirm_commits_one_revision():
    service, trips, revisions, operations, requests = make_service()
    use_transactional_fake(service, trips, revisions, operations, requests)
    barrier = Barrier(2)

    def confirm():
        barrier.wait(timeout=3)
        return service.confirm_ai_edit_draft(
            trip_id="trip-1", tenant_id="tenant-1", owner_id="owner-1",
            actor_id="owner-1", pending_id="draft-1",
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _index: confirm(), range(2)))

    assert [result["status"] for result in results] == ["succeeded", "succeeded"]
    assert sorted(result["replayed"] for result in results) == [False, True]
    assert trips.current["revision"] == 2
    assert len(revisions.rows) == 1
    assert len(operations.rows) == 1
    assert requests.transitions == ["succeeded"]


def test_concurrent_confirm_and_cancel_have_one_terminal_winner():
    service, trips, revisions, operations, requests = make_service()
    use_transactional_fake(service, trips, revisions, operations, requests)
    barrier = Barrier(2)

    def confirm():
        barrier.wait(timeout=3)
        return service.confirm_ai_edit_draft(
            trip_id="trip-1", tenant_id="tenant-1", owner_id="owner-1",
            actor_id="owner-1", pending_id="draft-1",
        )

    def cancel():
        barrier.wait(timeout=3)
        return service.cancel_ai_edit_draft(
            trip_id="trip-1", tenant_id="tenant-1", owner_id="owner-1",
            pending_id="draft-1",
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        confirmed = pool.submit(confirm)
        cancelled = pool.submit(cancel)
        confirm_result = confirmed.result(timeout=5)
        cancel_result = cancelled.result(timeout=5)

    assert requests.transitions in (["succeeded"], ["cancelled"])
    if requests.transitions == ["succeeded"]:
        assert confirm_result["status"] == "succeeded"
        assert cancel_result["status"] == "succeeded"
        assert trips.current["revision"] == 2
        assert len(revisions.rows) == len(operations.rows) == 1
    else:
        assert confirm_result["status"] == "cancelled"
        assert cancel_result["status"] == "cancelled"
        assert trips.current["revision"] == 1
        assert revisions.rows == []
        assert operations.rows == {}


def test_confirm_rolls_back_trip_revision_and_draft_if_terminal_write_fails():
    service, trips, revisions, operations, requests = make_service()
    use_transactional_fake(service, trips, revisions, operations, requests)
    original_trip = deepcopy(trips.current)
    original_request = deepcopy(requests.request)
    original_transition = requests.transition_pending_confirmation

    def fail_after_transition(cursor, **kwargs):
        original_transition(cursor, **kwargs)
        raise RuntimeError("simulated terminal write failure")

    requests.transition_pending_confirmation = fail_after_transition

    with pytest.raises(RuntimeError, match="simulated terminal write failure"):
        service.confirm_ai_edit_draft(
            trip_id="trip-1", tenant_id="tenant-1", owner_id="owner-1",
            actor_id="owner-1", pending_id="draft-1",
        )

    assert trips.current == original_trip
    assert revisions.rows == []
    assert operations.rows == {}
    assert requests.request == original_request
    assert requests.transitions == []


def _draft_api_client(monkeypatch):
    service, trips, revisions, operations, requests = make_service()
    trip_id = "00000000-0000-4000-8000-000000000111"
    pending_id = "00000000-0000-4000-8000-000000000222"
    trips.current["trip_id"] = trip_id
    operations.trip_id = trip_id
    requests.request["trip_id"] = trip_id
    requests.pending_id = pending_id
    requests.request["response"]["trip_id"] = trip_id
    requests.request["response"]["pending_id"] = pending_id
    requests.request["response"]["pending_confirmation"]["pending_id"] = pending_id
    ai_service = TripAIEditService(
        connect=DraftConnection,
        trip_repository=trips,
        request_repository=requests,
        edit_operation_repository=operations,
        edit_service=service,
    )
    monkeypatch.setattr(trips_api, "TripAIEditService", lambda: ai_service)
    app = FastAPI()
    app.include_router(trips_api.router)
    return TestClient(app), trips, revisions, operations, requests, trip_id, pending_id


def _identity_headers(*, owner_id: str, tenant_id: str) -> dict[str, str]:
    return {
        "X-User-Id": owner_id,
        "X-Auth-Type": "jwt",
        "X-Tenant-Id": tenant_id,
    }


def test_trip_ai_draft_owner_can_read_and_confirm_through_api(monkeypatch):
    client, trips, revisions, operations, requests, trip_id, pending_id = (
        _draft_api_client(monkeypatch)
    )
    headers = _identity_headers(owner_id="owner-1", tenant_id="tenant-1")
    status_url = f"/travel/v2/trips/{trip_id}/ai-edits/op-1"
    confirm_url = (
        f"/travel/v2/trips/{trip_id}/ai-edits/drafts/{pending_id}/confirm"
    )

    read = client.get(status_url, headers=headers)

    assert read.status_code == 200
    assert read.json()["status"] == "pending_confirmation"
    assert read.json()["pending_id"] == pending_id
    assert trips.current["revision"] == 1
    assert revisions.rows == []
    assert operations.rows == {}

    confirmed = client.post(confirm_url, headers=headers)

    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "succeeded"
    assert trips.current["revision"] == 2
    assert trips.current["document"]["days"][0]["items"][0]["start_time"] == "10:00"
    assert len(revisions.rows) == 1
    assert len(operations.rows) == 1
    assert requests.request["status"] == "succeeded"


@pytest.mark.parametrize(
    ("owner_id", "tenant_id"),
    [("owner-2", "tenant-1"), ("owner-1", "tenant-2")],
    ids=["different-owner", "different-tenant"],
)
def test_non_owner_or_other_tenant_cannot_read_or_confirm_ai_draft(
    monkeypatch, owner_id: str, tenant_id: str,
):
    client, trips, revisions, operations, requests, trip_id, pending_id = (
        _draft_api_client(monkeypatch)
    )
    headers = _identity_headers(owner_id=owner_id, tenant_id=tenant_id)
    status_url = f"/travel/v2/trips/{trip_id}/ai-edits/op-1"
    confirm_url = (
        f"/travel/v2/trips/{trip_id}/ai-edits/drafts/{pending_id}/confirm"
    )

    read = client.get(status_url, headers=headers)
    confirm = client.post(confirm_url, headers=headers)

    assert read.status_code == 404
    assert read.json()["detail"]["code"] == "AI_EDIT_OPERATION_NOT_FOUND"
    assert confirm.status_code == 404
    assert confirm.json()["detail"]["code"] == "NOT_FOUND"
    assert trips.current["revision"] == 1
    assert trips.current["document"]["days"][0]["items"][0]["start_time"] == "09:00"
    assert revisions.rows == []
    assert operations.rows == {}
    assert requests.request["status"] == "pending_confirmation"
    assert requests.transitions == []
