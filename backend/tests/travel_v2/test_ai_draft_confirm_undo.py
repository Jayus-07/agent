"""旅游 V2「AI 草案 → 确认 → 撤销」的版本与幂等契约回归（离线、内存账本）。

夹具是虚构两日行程：第 1 天上午湖边、下午博物馆，第 2 天上午公园；AI 草案只把
第 1 天下午的博物馆替换成美术馆。全程同一 owner / tenant，「两个标签页」即两个
独立客户端。

执行的是生产实现：TripAIEditService、TripEditService、TripService、
RevisionService 与 trips 路由。只替换两处外部依赖——
  * 存储换成本模块的内存账本（四张表、失败回滚、事务串行化）；
  * 模型候选换成固定输出（只替身 _generate_candidate）。

证据边界：内存账本的串行化不等于 PostgreSQL 行锁与唯一约束。并发用例只证明服务层
「先到先提交、后到重放」的逻辑；真实并发落库须在隔离环境另行验证。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from threading import Barrier, RLock
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.travel_v2.api import trips as trips_api
from backend.travel_v2.db import TravelV2PersistenceError
from backend.travel_v2.models.ai_edit import AITripEditCandidate
from backend.travel_v2.models.trip import PlaceSnapshotV2, TripDocumentV2
from backend.travel_v2.services.revision_service import RevisionService
from backend.travel_v2.services.trip_ai_edit_service import TripAIEditService
from backend.travel_v2.services.trip_edit_service import TripEditService
from backend.travel_v2.services.trip_service import TripService, canonical_request_hash
from backend.travel_v2.services.trip_write_validator import (
    trip_write_advisories,
    validate_trip_write,
)

OWNER = "owner-linlan"
TENANT = "tenant-demo"
TRIP_ID = UUID("6f0c2a5e-3b91-4f3a-9c47-2f1d0f5ab813")
HEADERS = {"X-User-Id": OWNER, "X-Auth-Type": "jwt", "X-Tenant-Id": TENANT}
TRIP_URL = f"/travel/v2/trips/{TRIP_ID}"
REVISIONS_URL = f"{TRIP_URL}/revisions"
AI_EDIT_URL = f"{TRIP_URL}/ai-edits"
RESTORE_URL = f"{TRIP_URL}/restore"
GALLERY_REQUEST = "把第一天的临澜博物馆换成临澜美术馆"
MUSEUM_TIME_REQUEST = "把第一天的临澜博物馆开始时间调整为15:00"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _place(place_id: str, name: str, lat: float, lng: float) -> dict:
    return {
        "place_id": place_id, "name": name, "lat": lat, "lng": lng,
        "address": f"临澜市虚构区{name}路",
        "facts": {
            "verification": "estimated", "source": "synthetic-fixture",
            "observed_at": "2026-12-01T08:00:00+08:00",
        },
    }


LAKE = _place("fixture-lake-jingpo", "镜泊湖畔", 30.0101, 120.0101)
MUSEUM = _place("fixture-museum-linlan", "临澜博物馆", 30.0202, 120.0202)
PARK = _place("fixture-park-bailu", "白鹭湿地公园", 30.0303, 120.0303)
# 结构化 replace_place 只接受腾讯地点快照形态（source / verification 由服务端校验）；
# 这里是虚构地点套用该形态，全程不发起任何地点查询。
GALLERY = {
    "place_id": "fixture-gallery-linlan", "name": "临澜美术馆",
    "lat": 30.0404, "lng": 120.0404, "address": "临澜市虚构区示例路 2 号",
    "facts": {"verification": "unknown", "source": "tencent:lbs", "observed_at": None},
}


def _item(item_id: str, place: dict, start_time: str, duration_min: int) -> dict:
    return {
        "item_id": item_id, "kind": "place", "title": place["name"],
        "start_time": start_time, "duration_min": duration_min,
        "fixed_start": False, "place": deepcopy(place),
        "must_visit": False, "locked": False, "note": "",
    }


def _document(park_start: str) -> dict:
    document = {
        "schema_version": 2,
        "brief": {
            "origin": "云洲", "destination": "临澜", "timezone": "Asia/Shanghai",
            "start_date": "2026-12-19", "day_count": 2,
            "travelers": {"adults": 2, "children": 0},
            "budget": {"amount": 2000, "currency": "CNY"},
            "pace": "balanced", "interests": ["湖泊", "博物馆", "公园"],
            "requirements": [],
        },
        "selections": [],
        "days": [
            {
                "day_id": "day-1", "date": "2026-12-19", "title": "湖畔与博物馆",
                "items": [
                    _item("item-lake", LAKE, "09:00", 150),
                    _item("item-museum", MUSEUM, "14:00", 120),
                ],
                "legs": [{
                    "leg_id": "leg-lake-museum", "from_item_id": "item-lake",
                    "to_item_id": "item-museum", "selected_mode": "transit",
                    "duration_min": None, "distance_m": None, "cost_cny": None,
                    "reliability": "unavailable", "source": None, "observed_at": None,
                }],
            },
            {
                "day_id": "day-2", "date": "2026-12-20", "title": "湿地晨行",
                "items": [_item("item-park", PARK, park_start, 120)], "legs": [],
            },
        ],
        "arrangements": {"lodgings": [], "intercity_trains": []},
        "totals": {
            "currency": "CNY", "estimated_cost": None,
            "transit_min": 0, "distance_m": None,
        },
        "health": {"status": "ok", "issues": []},
    }
    # 与服务层一致：落库的是模型规范化后的 JSON（默认字段补齐、日期转字符串）。
    return TripDocumentV2.model_validate(document).model_dump(mode="json")


class Ledger:
    """内存账本：trips / trip_revisions / edit_operations / ai_edit_requests。

    一个事务即一把可重入锁保护的临界区；异常或提交失败时四张表整体回滚，
    对应 memory_connection 的「失败回滚、提交失败不返回保存成功」。
    """

    def __init__(self) -> None:
        self.lock = RLock()
        self.trips: list[dict] = []
        self.trip_revisions: list[dict] = []
        self.edit_operations: dict[tuple[str, str], dict] = {}
        self.ai_edit_requests: dict[tuple[str, str], dict] = {}
        self.draft_transitions: list[str] = []
        self.fail_next_commit = False
        # 事务开始屏障：让并发请求都进入服务端后，再争抢事务锁。
        self.start_barrier: Barrier | None = None

    def connect(self) -> "_Transaction":
        return _Transaction(self)

    def trip(self) -> dict:
        return self.trips[0]

    def formal_state(self) -> tuple:
        return deepcopy((
            self.trips, self.trip_revisions, self.edit_operations,
            self.ai_edit_requests, self.draft_transitions,
        ))


class _Transaction:
    def __init__(self, ledger: Ledger) -> None:
        self._ledger = ledger

    def __enter__(self):
        if self._ledger.start_barrier is not None:
            self._ledger.start_barrier.wait(timeout=5)
        self._ledger.lock.acquire()
        self._snapshot = self._ledger.formal_state()
        return self

    def __exit__(self, exc_type, _exc_value, _traceback):
        try:
            if exc_type is not None:
                self._restore(self._snapshot)
            elif self._ledger.fail_next_commit:
                # 模拟提交失败：真实 memory_connection 此时回滚并抛出 503 的来源异常。
                self._ledger.fail_next_commit = False
                self._restore(self._snapshot)
                raise TravelV2PersistenceError("旅游 V2 数据库事务失败")
        finally:
            self._ledger.lock.release()
        return False

    def cursor(self):
        return nullcontext(self)

    def _restore(self, snapshot) -> None:
        ledger = self._ledger
        ledger.trips[:] = snapshot[0]
        ledger.trip_revisions[:] = snapshot[1]
        ledger.edit_operations.clear()
        ledger.edit_operations.update(snapshot[2])
        ledger.ai_edit_requests.clear()
        ledger.ai_edit_requests.update(snapshot[3])
        ledger.draft_transitions[:] = snapshot[4]


class _Repository:
    def __init__(self, ledger: Ledger) -> None:
        self._ledger = ledger

    @staticmethod
    def _in_scope(row: dict, trip_id, tenant_id: str, owner_id: str) -> bool:
        return (
            str(row["trip_id"]) == str(trip_id)
            and row["tenant_id"] == tenant_id and row["owner_id"] == owner_id
        )


class TripRepository(_Repository):
    def get(self, _cursor, trip_id, *, tenant_id: str, owner_id: str,
            for_update: bool = False) -> dict | None:
        row = next((trip for trip in self._ledger.trips
                    if self._in_scope(trip, trip_id, tenant_id, owner_id)), None)
        return deepcopy(row)

    def update_document_cas(self, _cursor, *, trip_id, tenant_id: str,
                            owner_id: str, expected_revision: int,
                            title: str, document: dict) -> int:
        row = next((trip for trip in self._ledger.trips
                    if self._in_scope(trip, trip_id, tenant_id, owner_id)), None)
        if row is None or row["revision"] != expected_revision:
            return 0
        row.update({
            "revision": expected_revision + 1, "title": title,
            "document": deepcopy(document),
        })
        return 1


class RevisionRepository(_Repository):
    def insert(self, _cursor, **values) -> None:
        # 主键 (trip_id, revision)：重复写入必须像唯一约束一样失败并回滚。
        if any(self._in_scope(row, values["trip_id"], values["tenant_id"],
                              values["owner_id"])
               and row["revision"] == values["revision"]
               for row in self._ledger.trip_revisions):
            raise RuntimeError("duplicate key value violates trip_revisions pkey")
        self._ledger.trip_revisions.append({
            **deepcopy(values), "trip_id": str(values["trip_id"]),
            "created_at": _now().isoformat(),
        })

    def get(self, _cursor, trip_id, revision: int, *, tenant_id: str,
            owner_id: str) -> dict | None:
        row = next((entry for entry in self._ledger.trip_revisions
                    if self._in_scope(entry, trip_id, tenant_id, owner_id)
                    and entry["revision"] == revision), None)
        return deepcopy(row)

    def list_for_trip(self, _cursor, trip_id, *, tenant_id: str,
                      owner_id: str) -> list[dict]:
        return deepcopy(sorted(
            (entry for entry in self._ledger.trip_revisions
             if self._in_scope(entry, trip_id, tenant_id, owner_id)),
            key=lambda entry: entry["revision"], reverse=True,
        ))


class EditOperationRepository(_Repository):
    def get_by_key(self, _cursor, trip_id, idempotency_key: str, *,
                   tenant_id: str, owner_id: str) -> dict | None:
        row = self._ledger.edit_operations.get((str(trip_id), idempotency_key))
        if row is None or not self._in_scope(row, trip_id, tenant_id, owner_id):
            return None
        return deepcopy(row)

    def insert(self, _cursor, **values) -> None:
        key = (str(values["trip_id"]), values["idempotency_key"])
        # 唯一约束 (trip_id, idempotency_key) 是「同键只记一次成功操作」的最后一道防线。
        if key in self._ledger.edit_operations:
            raise RuntimeError("duplicate key value violates edit_operations unique")
        self._ledger.edit_operations[key] = {
            **deepcopy(values), "trip_id": key[0],
            "created_at": _now().isoformat(),
        }


class AIEditRequestRepository(_Repository):
    def _row(self, trip_id, tenant_id: str, owner_id: str,
             idempotency_key: str) -> dict | None:
        row = self._ledger.ai_edit_requests.get((str(trip_id), idempotency_key))
        if row is None or not self._in_scope(row, trip_id, tenant_id, owner_id):
            return None
        return row

    @staticmethod
    def _view(row: dict) -> dict:
        return {name: deepcopy(value) for name, value in row.items()
                if name not in {"trip_id", "tenant_id", "owner_id"}}

    def get(self, _cursor, *, trip_id, tenant_id: str, owner_id: str,
            idempotency_key: str, for_update: bool = False) -> dict | None:
        row = self._row(trip_id, tenant_id, owner_id, idempotency_key)
        return self._view(row) if row else None

    def reserve(self, _cursor, *, request_id, trip_id, tenant_id: str,
                owner_id: str, idempotency_key: str, request_sha256: str,
                expected_revision: int) -> bool:
        if self._row(trip_id, tenant_id, owner_id, idempotency_key):
            return False
        now = _now()
        self._ledger.ai_edit_requests[(str(trip_id), idempotency_key)] = {
            "request_id": str(request_id), "trip_id": str(trip_id),
            "tenant_id": tenant_id, "owner_id": owner_id,
            "idempotency_key": idempotency_key,
            "request_sha256": request_sha256, "expected_revision": expected_revision,
            "status": "processing", "response": {}, "metadata": {},
            "created_at": now, "updated_at": now,
        }
        return True

    def finish(self, _cursor, *, trip_id, tenant_id: str, owner_id: str,
               idempotency_key: str, status: str, response: dict,
               metadata: dict | None = None, allow_unknown: bool = False) -> None:
        row = self._row(trip_id, tenant_id, owner_id, idempotency_key)
        stale_unknown = (
            row is not None and row["status"] == "unknown"
            and row["metadata"].get("unknown_reason") == "stale_processing"
        )
        if row is None or (
            row["status"] != "processing" and not (allow_unknown and stale_unknown)
        ):
            raise RuntimeError("AI 编辑请求状态无法完成")
        row.update({
            "status": status, "response": deepcopy(response),
            "metadata": deepcopy(metadata or {}), "updated_at": _now(),
        })

    def finish_pending_confirmation(self, _cursor, *, request_id, trip_id,
                                    tenant_id: str, owner_id: str,
                                    idempotency_key: str, request_sha256: str,
                                    expected_revision: int, response: dict,
                                    metadata: dict) -> None:
        row = self._row(trip_id, tenant_id, owner_id, idempotency_key)
        stale_unknown = (
            row is not None and row["status"] == "unknown"
            and row["metadata"].get("unknown_reason") == "stale_processing"
        )
        if row is None or (
            row["request_id"] != str(request_id)
            or row["request_sha256"] != request_sha256
            or row["expected_revision"] != expected_revision
            or (row["status"] != "processing" and not stale_unknown)
        ):
            raise RuntimeError("AI 编辑草案状态无法完成")
        row.update({
            "status": "pending_confirmation", "response": deepcopy(response),
            "metadata": deepcopy(metadata), "updated_at": _now(),
        })

    def get_pending_confirmation(self, _cursor, *, trip_id, tenant_id: str,
                                 owner_id: str, pending_id, for_update: bool = False) -> dict | None:
        row = next((entry for entry in self._ledger.ai_edit_requests.values()
                    if self._in_scope(entry, trip_id, tenant_id, owner_id)
                    and (entry["response"].get("pending_id") or None) == str(pending_id)
                    and "pending_confirmation" in entry["metadata"]), None)
        return self._view(row) if row else None

    def transition_pending_confirmation(self, _cursor, *, trip_id,
                                        tenant_id: str, owner_id: str,
                                        idempotency_key: str, status: str,
                                        response: dict) -> None:
        if status not in {"succeeded", "cancelled", "expired", "failed"}:
            raise ValueError("invalid AI edit confirmation transition")
        row = self._row(trip_id, tenant_id, owner_id, idempotency_key)
        # CAS：只有仍处于 pending_confirmation 的草案才能转换，后到者在这里落空。
        if row is None or row["status"] != "pending_confirmation":
            raise RuntimeError("AI 编辑草案状态已变化")
        self._ledger.draft_transitions.append(status)
        row.update({
            "status": status, "response": deepcopy(response), "updated_at": _now(),
        })


def _seed(ledger: Ledger) -> None:
    """v1 创建行程，v2 是一次既有手动修改（第二天公园改到 09:30）。

    用例不假设具体版本号，一律以账本里的当前 Revision 为基准推算。
    """
    created = _document("09:00")
    current = _document("09:30")
    stamp = "2026-12-06T08:00:00+00:00"
    ledger.trip_revisions.extend([
        {"trip_id": str(TRIP_ID), "tenant_id": TENANT, "owner_id": OWNER,
         "revision": 1, "parent_revision": None, "snapshot": created,
         "change_type": "create", "change_summary": "创建行程",
         "actor_id": OWNER, "created_at": stamp},
        {"trip_id": str(TRIP_ID), "tenant_id": TENANT, "owner_id": OWNER,
         "revision": 2, "parent_revision": 1, "snapshot": current,
         "change_type": "structured_edit", "change_summary": "第二天公园改到 09:30",
         "actor_id": OWNER, "created_at": stamp},
    ])
    ledger.trips.append({
        "trip_id": str(TRIP_ID), "tenant_id": TENANT, "owner_id": OWNER,
        "title": "临澜两日 · 湖畔与湿地", "status": "active", "revision": 2,
        "document": current, "source_template_id": None,
        "source_template_version": None, "created_at": stamp, "updated_at": stamp,
    })


def _status_url(key: str) -> str:
    return f"{AI_EDIT_URL}/{key}"


def _confirm_url(pending_id: str) -> str:
    return f"{AI_EDIT_URL}/drafts/{pending_id}/confirm"


def _keyed(key: str) -> dict:
    return {**HEADERS, "Idempotency-Key": key}


class Workspace:
    """生产路由 + 生产服务 + 内存账本；每个 client 相当于一个独立标签页。"""

    def __init__(self, monkeypatch, *, model_stub=None):
        self.ledger = Ledger()
        _seed(self.ledger)
        ledger = self.ledger
        self.edit_service = TripEditService(
            connect=ledger.connect, trip_repository=TripRepository(ledger),
            revision_repository=RevisionRepository(ledger),
            edit_operation_repository=EditOperationRepository(ledger),
            ai_edit_request_repository=AIEditRequestRepository(ledger),
        )
        self.ai_service = TripAIEditService(
            connect=ledger.connect, trip_repository=TripRepository(ledger),
            request_repository=AIEditRequestRepository(ledger),
            edit_operation_repository=EditOperationRepository(ledger),
            edit_service=self.edit_service,
        )
        trip_service = TripService(
            connect=ledger.connect, trip_repository=TripRepository(ledger),
            revision_repository=RevisionRepository(ledger),
        )
        monkeypatch.setattr(trips_api, "TripService", lambda: trip_service)
        monkeypatch.setattr(trips_api, "TripEditService", lambda: self.edit_service)
        monkeypatch.setattr(trips_api, "TripAIEditService", lambda: self.ai_service)
        monkeypatch.setattr(
            trips_api, "RevisionService",
            lambda: RevisionService(trips=trip_service, edits=self.edit_service),
        )
        if model_stub is not None:
            monkeypatch.setattr(
                TripAIEditService, "_generate_candidate",
                staticmethod(model_stub),
            )
        app = FastAPI()
        app.include_router(trips_api.router)
        self.app = app

    def tab(self) -> TestClient:
        return TestClient(self.app)

    @property
    def base_revision(self) -> int:
        return self.ledger.trip()["revision"]

    def expect_simultaneous_start(self) -> None:
        """让接下来的两个事务都进入服务端后再争抢事务锁；放行即解除。"""
        self.ledger.start_barrier = Barrier(
            2, action=lambda: setattr(self.ledger, "start_barrier", None),
        )

    def formal_document(self) -> dict:
        return deepcopy(self.ledger.trip()["document"])

    def revision_numbers(self) -> list[int]:
        return sorted(row["revision"] for row in self.ledger.trip_revisions)

    def persist_gallery_draft(self, *, key: str, expected_revision: int | None = None,
                              minutes: float = 15) -> str:
        """经真实的请求预留与草案持久化入口保存「博物馆 → 美术馆」草案。

        模型候选由这里提供。不经过 edit() 的原因：AI 候选的范围规则只允许替换成
        行程快照内已有的地点，而美术馆不在本夹具的行程里（见范围用例）。
        """
        expected_revision = self.base_revision if expected_revision is None else expected_revision
        request_hash = canonical_request_hash({
            "trip_id": str(TRIP_ID), "expected_revision": expected_revision,
            "user_message": GALLERY_REQUEST, "conversation_id": None,
            "command_type": "ai_edit",
        })
        existing, current, request_id = self.ai_service._reserve(
            trip_id=str(TRIP_ID), tenant_id=TENANT, owner_id=OWNER,
            idempotency_key=key, request_hash=request_hash,
            expected_revision=expected_revision,
        )
        assert existing is None and current is not None and request_id is not None
        candidate = AITripEditCandidate.model_validate({
            "outcome": "candidate", "change_summary": "第一天下午改为临澜美术馆",
            "operation": {
                "op": "replace_place", "item_id": "item-museum", "place": GALLERY,
            },
        })
        operation = TripAIEditService._normalized_operation(candidate)
        proposed = TripEditService._apply_structured_operation(
            current["document"], operation,
        )
        validate_trip_write(proposed, current_document=current["document"])
        diff = TripAIEditService._diff_documents(
            operation, current["document"], proposed,
        )
        pending_id = str(uuid4())
        expires_at = (_now() + timedelta(minutes=minutes)).isoformat()
        contract = {
            "pending_id": pending_id, "status": "pending_confirmation",
            "base_revision": expected_revision, "expires_at": expires_at,
            "change_summary": candidate.change_summary, "diff": diff,
        }
        response = {
            "status": "pending_confirmation", "saved": False,
            "trip_id": str(TRIP_ID), "base_revision": expected_revision,
            "operation_key": key, "pending_id": pending_id,
            "pending_confirmation": contract,
            "conflicts": trip_write_advisories(proposed),
        }
        result = self.edit_service.persist_ai_pending_confirmation(
            trip_id=str(TRIP_ID), tenant_id=TENANT, owner_id=OWNER,
            expected_revision=expected_revision, idempotency_key=key,
            request_id=request_id, request_sha256=request_hash,
            response=response,
            metadata={
                "result": "pending_confirmation",
                "pending_confirmation": {
                    "operation": operation,
                    "change_summary": candidate.change_summary,
                    "expires_at": expires_at,
                },
            },
        )
        assert result["status"] == "pending_confirmation" and result["replayed"] is False
        return pending_id


def _gallery_candidate(_message: str, _context: dict):
    return AITripEditCandidate.model_validate({
        "outcome": "candidate", "change_summary": "第一天下午改为临澜美术馆",
        "operation": {
            "op": "replace_place", "item_id": "item-museum", "place": GALLERY,
        },
    }), {"role": "main"}


def _museum_time_candidate(_message: str, _context: dict):
    return AITripEditCandidate.model_validate({
        "outcome": "candidate", "change_summary": "第一天下午临澜博物馆改到 15:00",
        "operation": {
            "op": "update_item", "item_id": "item-museum", "start_time": "15:00",
        },
    }), {"role": "main"}


# ── ① AI 只产草案，刷新不改变正式行程 ─────────────────────────────────────────

def test_ai_request_persists_only_a_draft_and_rereading_keeps_the_formal_trip(monkeypatch):
    calls: list[str] = []

    def model(message: str, context: dict):
        calls.append(message)
        return _museum_time_candidate(message, context)

    space = Workspace(monkeypatch, model_stub=model)
    base = space.base_revision
    formal_before = space.formal_document()
    history_before = space.revision_numbers()
    key = "ai-museum-time"

    first = space.tab().post(AI_EDIT_URL, headers=_keyed(key), json={
        "expected_revision": base, "user_message": MUSEUM_TIME_REQUEST,
    })

    assert first.status_code == 200
    assert first.json()["status"] == "pending_confirmation"
    assert first.json()["saved"] is False
    assert first.json()["base_revision"] == base
    assert "new_revision" not in first.json()
    assert first.json()["pending_confirmation"]["diff"]["changes"] == [{
        "item_id": "item-museum", "item_title": "临澜博物馆",
        "field": "start_time", "before": "14:00", "after": "15:00",
    }]

    tab = space.tab()
    # 「刷新」= 重新读取正式行程与状态；连续两次结果都必须与草案前一致。
    for _ in range(2):
        trip = tab.get(TRIP_URL, headers=HEADERS).json()
        assert trip["revision"] == base
        assert trip["document"] == formal_before
        status = tab.get(_status_url(key), headers=HEADERS).json()
        assert status["status"] == "pending_confirmation"
        assert status["saved"] is False
        assert status["base_revision"] == base
        assert tab.get(REVISIONS_URL, headers=HEADERS).json()["revisions"][0]["revision"] == base
    assert space.revision_numbers() == history_before
    assert space.ledger.edit_operations == {}
    assert len(calls) == 1

    # 同键重放（前端在状态 404 时会重发原请求）只回放已存草案，不再调用模型。
    replay = tab.post(AI_EDIT_URL, headers=_keyed(key), json={
        "expected_revision": base, "user_message": MUSEUM_TIME_REQUEST,
    })

    assert replay.status_code == 200
    assert replay.json()["replayed"] is True
    assert replay.json()["pending_id"] == first.json()["pending_id"]
    assert len(calls) == 1
    assert space.ledger.trip()["revision"] == base
    assert space.ledger.trip()["document"] == formal_before


def test_gallery_draft_leaves_the_formal_trip_untouched_until_confirmed(monkeypatch):
    space = Workspace(monkeypatch)
    base = space.base_revision
    formal_before = space.formal_document()
    history_before = space.revision_numbers()
    key = "ai-gallery-draft"

    pending_id = space.persist_gallery_draft(key=key)

    status = space.tab().get(_status_url(key), headers=HEADERS).json()
    assert status["status"] == "pending_confirmation"
    assert status["pending_id"] == pending_id
    assert status["pending_confirmation"]["base_revision"] == base
    changes = status["pending_confirmation"]["diff"]["changes"]
    assert [(change["field"], change["before"], change["after"]) for change in changes] == [
        ("title", "临澜博物馆", "临澜美术馆"),
        ("place", {"name": "临澜博物馆", "address": MUSEUM["address"]},
         {"name": "临澜美术馆", "address": GALLERY["address"]}),
    ]
    assert all(change["item_id"] == "item-museum" for change in changes)
    assert space.ledger.trip()["document"] == formal_before
    assert space.ledger.trip()["revision"] == base
    assert space.revision_numbers() == history_before
    assert space.ledger.edit_operations == {}


def test_ai_request_replacing_with_a_place_outside_the_trip_snapshot_creates_no_draft(monkeypatch):
    """范围边界：美术馆不在行程快照内时，AI 入口在落草案前就拒绝。

    这决定了真实模型验收的夹具：要让「换成美术馆」产出草案，行程里必须已经
    包含美术馆（或改用其它可接受的单项操作）。
    """
    space = Workspace(monkeypatch, model_stub=_gallery_candidate)
    before = space.ledger.formal_state()

    response = space.tab().post(AI_EDIT_URL, headers=_keyed("ai-gallery-outside-snapshot"), json={
        "expected_revision": space.base_revision, "user_message": GALLERY_REQUEST,
    })

    assert response.status_code == 422
    assert response.json()["code"] == "AI_EDIT_CANDIDATE_REJECTED"
    assert response.json()["saved"] is False
    assert "pending_id" not in response.json()
    assert space.ledger.trips == before[0]
    assert space.ledger.trip_revisions == before[1]
    assert space.ledger.edit_operations == {}
    assert all("pending_confirmation" not in row["metadata"]
               for row in space.ledger.ai_edit_requests.values())


# ── ② 两标签基于同一版本同时确认，只提交一次；过期草案被拒绝 ─────────────────

def test_two_tabs_confirming_the_same_draft_commit_exactly_one_revision(monkeypatch):
    space = Workspace(monkeypatch)
    base = space.base_revision
    formal_before = space.formal_document()
    history_before = space.revision_numbers()
    key = "ai-gallery-two-tabs"
    pending_id = space.persist_gallery_draft(key=key)
    tab_a, tab_b = space.tab(), space.tab()
    space.expect_simultaneous_start()

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = list(pool.map(
            lambda tab: tab.post(_confirm_url(pending_id), headers=HEADERS),
            [tab_a, tab_b],
        ))

    # 两边都收敛到同一正式结果；后到的一方拿到的是账本重放。
    assert [first.status_code, second.status_code] == [200, 200]
    assert [first.json()["status"], second.json()["status"]] == ["succeeded", "succeeded"]
    assert first.json()["revision"] == second.json()["revision"] == base + 1
    assert sorted([first.json()["replayed"], second.json()["replayed"]]) == [False, True]
    assert first.json()["document"] == second.json()["document"]
    assert space.ledger.draft_transitions == ["succeeded"]
    assert space.revision_numbers() == [*history_before, base + 1]
    assert len(space.ledger.edit_operations) == 1
    ledger_operation = next(iter(space.ledger.edit_operations.values()))
    assert ledger_operation["idempotency_key"] == key
    assert ledger_operation["base_revision"] == base
    assert ledger_operation["result_revision"] == base + 1
    assert ledger_operation["command_type"] == "ai_edit"

    # 「只把第 1 天下午替换成美术馆」：湖边、第二天公园与版本历史都保持原样。
    document = space.ledger.trip()["document"]
    afternoon = document["days"][0]["items"][1]
    assert afternoon["item_id"] == "item-museum"
    assert afternoon["title"] == "临澜美术馆"
    assert afternoon["place"] == PlaceSnapshotV2.model_validate(GALLERY).model_dump(mode="json")
    assert afternoon["start_time"] == "14:00"
    assert document["days"][0]["items"][0] == formal_before["days"][0]["items"][0]
    assert document["days"][1] == formal_before["days"][1]

    # 两标签各自刷新，读到的是同一份正式行程。
    trips = [tab.get(TRIP_URL, headers=HEADERS).json() for tab in (tab_a, tab_b)]
    assert [trip["revision"] for trip in trips] == [base + 1, base + 1]
    assert trips[0]["document"] == trips[1]["document"] == document
    statuses = [tab.get(_status_url(key), headers=HEADERS).json() for tab in (tab_a, tab_b)]
    assert [status["status"] for status in statuses] == ["succeeded", "succeeded"]
    assert [status["new_revision"] for status in statuses] == [base + 1, base + 1]


def test_draft_based_on_an_older_revision_is_rejected_without_writing(monkeypatch):
    """标签 B 先做了另一项正式修改，标签 A 基于旧版本的草案不能再应用。"""
    space = Workspace(monkeypatch)
    base = space.base_revision
    key = "ai-gallery-stale"
    pending_id = space.persist_gallery_draft(key=key)
    tab_a, tab_b = space.tab(), space.tab()
    moved = tab_b.post(f"{TRIP_URL}/edits", headers=_keyed("tab-b-manual-edit"), json={
        "expected_revision": base, "change_summary": "第二天公园改到10:00",
        "operation": {"op": "update_item", "item_id": "item-park", "start_time": "10:00"},
    })
    assert moved.status_code == 200 and moved.json()["revision"] == base + 1
    before_confirm = space.ledger.formal_state()[0:3]

    rejected = tab_a.post(_confirm_url(pending_id), headers=HEADERS)
    repeated = tab_a.post(_confirm_url(pending_id), headers=HEADERS)

    assert rejected.status_code == 409
    assert rejected.json()["status"] == "failed"
    assert rejected.json()["code"] == "VERSION_CONFLICT"
    assert rejected.json()["saved"] is False
    assert "版本已变化" in rejected.json()["conflicts"][0]["message"]
    assert space.ledger.draft_transitions == ["failed"]
    assert space.ledger.trips == before_confirm[0]
    assert space.ledger.trip_revisions == before_confirm[1]
    assert space.ledger.edit_operations == before_confirm[2]

    # 已判定版本冲突的草案是终态：再次确认与查询状态都不会改写正式行程。
    assert repeated.status_code == 409
    assert repeated.json()["replayed"] is True
    assert repeated.json()["code"] == "VERSION_CONFLICT"
    status = tab_a.get(_status_url(key), headers=HEADERS).json()
    assert status["status"] == "failed"
    assert status["code"] == "VERSION_CONFLICT"
    assert space.ledger.trips == before_confirm[0]
    assert space.ledger.trip_revisions == before_confirm[1]


def test_time_expired_draft_cannot_be_confirmed(monkeypatch):
    space = Workspace(monkeypatch)
    before = space.ledger.formal_state()[0:3]
    key = "ai-gallery-expired"
    pending_id = space.persist_gallery_draft(key=key, minutes=-1)
    tab = space.tab()

    # 只读查询按到期时间给出派生的 expired，正式行程不变。
    assert tab.get(_status_url(key), headers=HEADERS).json()["status"] == "expired"
    assert space.ledger.trips == before[0]

    confirmed = tab.post(_confirm_url(pending_id), headers=HEADERS)

    assert confirmed.status_code == 410
    assert confirmed.json()["status"] == "expired"
    assert confirmed.json()["saved"] is False
    assert space.ledger.draft_transitions == ["expired"]
    assert space.ledger.trips == before[0]
    assert space.ledger.trip_revisions == before[1]
    assert space.ledger.edit_operations == before[2]


# ── ③ 已提交但客户端没收到结果：重试不重复写入；与真正失败区分 ───────────────

def test_confirm_retry_after_a_lost_response_replays_without_a_second_write(monkeypatch):
    space = Workspace(monkeypatch)
    base = space.base_revision
    history_before = space.revision_numbers()
    key = "ai-gallery-lost-response"
    pending_id = space.persist_gallery_draft(key=key)
    tab = space.tab()

    # 服务端已提交；客户端"没收到"——测试刻意不使用这次回执。
    tab.post(_confirm_url(pending_id), headers=HEADERS)
    assert space.ledger.trip()["revision"] == base + 1
    assert space.ledger.draft_transitions == ["succeeded"]
    committed_document = space.formal_document()
    assert space.revision_numbers() == [*history_before, base + 1]

    retry = tab.post(_confirm_url(pending_id), headers=HEADERS)

    assert retry.status_code == 200
    assert retry.json()["replayed"] is True
    assert retry.json()["status"] == "succeeded"
    assert retry.json()["saved"] is True
    assert retry.json()["revision"] == base + 1
    assert retry.json()["document"] == committed_document
    assert retry.json()["pending_confirmation"]["status"] == "consumed"
    assert space.ledger.draft_transitions == ["succeeded"]
    assert space.revision_numbers() == [*history_before, base + 1]
    assert len(space.ledger.edit_operations) == 1

    # 不重发确认、只查权威账本，同样能拿到已提交的正式 Revision。
    status = tab.get(_status_url(key), headers=HEADERS).json()
    assert status["status"] == "succeeded"
    assert status["saved"] is True
    assert status["base_revision"] == base
    assert status["new_revision"] == base + 1
    assert status["edit_operation"]["operation_key"] == key


@pytest.mark.parametrize(
    ("setup", "expected_status", "expected_code"),
    [
        pytest.param("cancelled", 409, None, id="cancelled-draft"),
        pytest.param("unknown-draft", 404, "AI_EDIT_DRAFT_NOT_FOUND", id="unknown-draft"),
    ],
)
def test_terminal_confirm_failures_write_nothing_and_stay_terminal(
    monkeypatch, setup, expected_status, expected_code,
):
    space = Workspace(monkeypatch)
    key = "ai-gallery-terminal"
    pending_id = space.persist_gallery_draft(key=key)
    tab = space.tab()
    url = _confirm_url(pending_id)
    if setup == "cancelled":
        cancelled = tab.post(f"{AI_EDIT_URL}/drafts/{pending_id}/cancel", headers=HEADERS)
        assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
    else:
        url = _confirm_url("00000000-0000-4000-8000-00000000dead")
    before = space.ledger.formal_state()[0:2]
    transitions_before = list(space.ledger.draft_transitions)

    for _ in range(2):
        response = tab.post(url, headers=HEADERS)
        assert response.status_code == expected_status
        if expected_code:
            assert response.json()["detail"]["code"] == expected_code
        else:
            assert response.json()["status"] == "cancelled"
            assert response.json()["saved"] is False

    # 终态失败重试不会变成写入，也不会改写正式行程。
    assert space.ledger.trips == before[0]
    assert space.ledger.trip_revisions == before[1]
    assert space.ledger.edit_operations == {}
    assert space.ledger.draft_transitions == transitions_before


def test_commit_failure_is_reported_as_retryable_and_leaves_nothing_written(monkeypatch):
    """存储提交失败返回 503 且全部回滚；用同一 pending_id 重试只提交一次。"""
    space = Workspace(monkeypatch)
    base = space.base_revision
    history_before = space.revision_numbers()
    key = "ai-gallery-commit-failure"
    pending_id = space.persist_gallery_draft(key=key)
    tab = space.tab()
    before = space.ledger.formal_state()

    space.ledger.fail_next_commit = True
    failed = tab.post(_confirm_url(pending_id), headers=HEADERS)

    assert failed.status_code == 503
    assert failed.json()["detail"]["code"] == "TRAVEL_V2_PERSISTENCE_UNAVAILABLE"
    assert space.ledger.formal_state() == before

    retried = tab.post(_confirm_url(pending_id), headers=HEADERS)

    assert retried.status_code == 200
    assert retried.json()["status"] == "succeeded"
    assert retried.json()["replayed"] is False
    assert space.ledger.trip()["revision"] == base + 1
    assert space.revision_numbers() == [*history_before, base + 1]
    assert space.ledger.draft_transitions == ["succeeded"]
    assert len(space.ledger.edit_operations) == 1


# ── ④ 撤销后内容恢复、刷新一致；重复撤销不重复写 ─────────────────────────────

def test_undo_restores_the_pre_confirm_content_and_repeated_undo_writes_once(monkeypatch):
    space = Workspace(monkeypatch)
    base = space.base_revision
    pre_confirm_document = space.formal_document()
    history_before = space.revision_numbers()
    key = "ai-gallery-undo"
    pending_id = space.persist_gallery_draft(key=key)
    tab = space.tab()
    confirmed = tab.post(_confirm_url(pending_id), headers=HEADERS).json()
    confirmed_revision = confirmed["revision"]
    assert confirmed_revision == base + 1
    assert space.ledger.trip()["document"] != pre_confirm_document
    undo_key = "undo-gallery-confirm"

    undone = tab.post(RESTORE_URL, headers=_keyed(undo_key), json={
        "expected_revision": confirmed_revision, "target_revision": base,
    })

    assert undone.status_code == 200
    assert undone.json()["saved"] is True
    assert undone.json()["replayed"] is False
    assert undone.json()["revision"] == confirmed_revision + 1
    assert undone.json()["document"] == pre_confirm_document

    # 刷新一致：正式行程、最新 Revision 与摘要都指向同一次恢复。
    refreshed = tab.get(TRIP_URL, headers=HEADERS).json()
    assert refreshed["revision"] == confirmed_revision + 1
    assert refreshed["document"] == pre_confirm_document
    assert tab.get(_status_url(key), headers=HEADERS).json()["new_revision"] == base + 1
    history = tab.get(REVISIONS_URL, headers=HEADERS).json()["revisions"]
    assert [entry["revision"] for entry in history] == [
        confirmed_revision + 1, base + 1, *reversed(history_before),
    ]
    assert history[0]["change_type"] == "restore_revision"
    assert history[0]["parent_revision"] == confirmed_revision
    assert history[0]["snapshot"] == pre_confirm_document
    assert history[1]["change_type"] == "ai_edit"

    # 重复撤销（同键同载荷，例如回执丢失后的重试或请求被重放）：只回放，不再写。
    replayed = tab.post(RESTORE_URL, headers=_keyed(undo_key), json={
        "expected_revision": confirmed_revision, "target_revision": base,
    })

    assert replayed.status_code == 200
    assert replayed.json()["replayed"] is True
    assert replayed.json()["revision"] == undone.json()["revision"]
    expected_history = [*history_before, base + 1, confirmed_revision + 1]
    assert space.revision_numbers() == expected_history
    assert len(space.ledger.edit_operations) == 2
    assert space.ledger.trip()["document"] == pre_confirm_document

    # 同键不同载荷、或换了键却带着过期的 expected_revision，都被拒绝且不写入。
    mismatched = tab.post(RESTORE_URL, headers=_keyed(undo_key), json={
        "expected_revision": confirmed_revision, "target_revision": 1,
    })
    stale = tab.post(RESTORE_URL, headers=_keyed("undo-gallery-confirm-new-key"), json={
        "expected_revision": confirmed_revision, "target_revision": base,
    })

    assert mismatched.status_code == 409
    assert mismatched.json()["detail"]["code"] == "IDEMPOTENCY_CONFLICT"
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "VERSION_CONFLICT"
    assert space.revision_numbers() == expected_history
    assert len(space.ledger.edit_operations) == 2
    assert space.ledger.trip()["revision"] == confirmed_revision + 1
