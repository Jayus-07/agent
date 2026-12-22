from __future__ import annotations

import hashlib
from copy import deepcopy
from datetime import date, datetime, time, timedelta, timezone
from uuid import UUID, uuid4

from backend.travel_v2.db import memory_connection
from backend.travel_v2.leg_modes import recommend_leg_mode
from backend.travel_v2.models.commands import (
    AddMealSelectionCommand,
    SelectIntercityTrainCommand,
    SelectLodgingCommand,
    StructuredTripEditCommand,
)
from backend.travel_v2.models.trip import TripDocumentV2
from backend.travel_v2.repositories.ai_edit_request_repository import AIEditRequestRepository
from backend.travel_v2.repositories.edit_operation_repository import EditOperationRepository
from backend.travel_v2.repositories.revision_repository import RevisionRepository
from backend.travel_v2.repositories.trip_repository import TripRepository
from backend.travel_v2.services.search_service import stable_selection_id
from backend.travel_v2.services.trip_service import (
    TripNotFound,
    canonical_request_hash,
)
from backend.travel_v2.services.trip_write_validator import (
    TripWriteConflictError,
    validate_protected_items,
    validate_trip_write,
)


class VersionConflict(RuntimeError):  # noqa: N818 - 已有服务/API 异常契约
    """客户端基准版本不是当前正式版本。"""


class IdempotencyConflict(ValueError):  # noqa: N818 - 已有服务/API 异常契约
    """同一幂等键对应不同的编辑内容。"""


class RevisionNotFound(LookupError):  # noqa: N818 - 已有服务/API 异常契约
    """当前行程范围内没有该历史版本。"""


class TripEditService:
    def __init__(
        self, *, connect=memory_connection,
        trip_repository: TripRepository | None = None,
        revision_repository: RevisionRepository | None = None,
        edit_operation_repository: EditOperationRepository | None = None,
        ai_edit_request_repository: AIEditRequestRepository | None = None,
    ):
        self._connect = connect
        self._trips = trip_repository or TripRepository()
        self._revisions = revision_repository or RevisionRepository()
        self._operations = edit_operation_repository or EditOperationRepository()
        self._ai_edit_requests = ai_edit_request_repository or AIEditRequestRepository()

    def add_meal(
        self, *, trip_id: str | UUID, tenant_id: str, owner_id: str,
        actor_id: str, idempotency_key: str,
        command: AddMealSelectionCommand | dict,
    ) -> dict:
        payload = command if isinstance(command, AddMealSelectionCommand) else AddMealSelectionCommand.model_validate(command)
        if payload.merchant.source != "amap":
            raise ValueError("美食必须来自已接入的高德商户查询")
        self._assert_selection_id(
            payload.selection_id, "food", payload.merchant.source,
            payload.merchant.merchant_id,
        )
        current = self._get_trip_document(
            trip_id, tenant_id=tenant_id, owner_id=owner_id,
        )
        document = current["document"]
        days = document["days"]
        day = next((item for item in days if item["day_id"] == payload.day_id), None)
        if day is None:
            raise ValueError("所选日期不属于当前行程")
        period_label = "午餐" if payload.meal_period == "lunch" else "晚餐"
        already_added = any(
            item.get("activity_type") == "meal"
            and item.get("note") == period_label
            and (item.get("place") or {}).get("place_id") == payload.merchant.merchant_id
            for item in day["items"]
        )
        if not already_added:
            start_time = self._schedule_meal_time(
                day["items"], preferred="12:00" if payload.meal_period == "lunch" else "18:00",
            )
            item_digest = hashlib.sha256(
                f"{payload.day_id}\0{payload.meal_period}\0{payload.selection_id}".encode("utf-8")
            ).hexdigest()[:32]
            merchant = payload.merchant
            meal_item = {
                "item_id": f"meal-{item_digest}",
                "kind": "activity", "activity_type": "meal",
                "title": merchant.name, "start_time": start_time,
                "duration_min": 60, "fixed_start": False,
                "place": {
                    "place_id": merchant.merchant_id, "name": merchant.name,
                    "lat": merchant.lat, "lng": merchant.lng,
                    "address": merchant.address,
                    "facts": {
                        "verification": "verified", "source": merchant.source,
                        "observed_at": merchant.observed_at.isoformat(),
                        "rating": merchant.rating, "open_status": merchant.open_status,
                        "open_time_today": merchant.open_time_today,
                        "avg_cost_cny": merchant.avg_cost_cny,
                    },
                },
                "must_visit": False, "locked": False, "note": period_label,
            }
            self._insert_meal_in_order(day, meal_item)
            # 插入餐项后相邻关系变化：刷新当天腿（新边按推荐模式合成），
            # 否则旧 A→B 腿悬空、新边无腿，前端出现「待选择」（ux2 #5）。
            TripEditService._refresh_day_legs(day)
            self._refresh_derived_totals_and_budget(document, "add_meal")
        validated = TripDocumentV2.model_validate(document)
        return self.apply_document(
            trip_id=trip_id, tenant_id=tenant_id, owner_id=owner_id,
            actor_id=actor_id, expected_revision=payload.expected_revision,
            idempotency_key=idempotency_key, command_type="structured_edit",
            change_summary=f"添加{period_label}：{payload.merchant.name}",
            document=validated,
        )

    def select_lodging(
        self, *, trip_id: str | UUID, tenant_id: str, owner_id: str,
        actor_id: str, idempotency_key: str,
        command: SelectLodgingCommand | dict,
    ) -> dict:
        payload = command if isinstance(command, SelectLodgingCommand) else SelectLodgingCommand.model_validate(command)
        lodging = payload.lodging
        if lodging.source != "amap" or lodging.merchant.source != "amap":
            raise ValueError("住宿商户必须来自已接入的高德查询")
        self._assert_selection_id(
            lodging.selection_id, "hotel", lodging.source,
            lodging.merchant.merchant_id,
        )
        current = self._get_trip_document(trip_id, tenant_id=tenant_id, owner_id=owner_id)
        document = current["document"]
        arrangements = document.setdefault("arrangements", {"lodgings": [], "intercity_trains": []})
        lodgings = arrangements.setdefault("lodgings", [])
        record = lodging.model_dump(mode="json")
        existing_index = next((
            index for index, item in enumerate(lodgings)
            if item.get("selection_id") == lodging.selection_id
        ), None)
        if existing_index is None:
            lodgings.append(record)
        else:
            lodgings[existing_index] = record
        validated = TripDocumentV2.model_validate(document)
        return self.apply_document(
            trip_id=trip_id, tenant_id=tenant_id, owner_id=owner_id,
            actor_id=actor_id, expected_revision=payload.expected_revision,
            idempotency_key=idempotency_key, command_type="structured_edit",
            change_summary=f"选择住宿：{lodging.merchant.name}（计划参考，未预订）",
            document=validated,
        )

    def select_intercity_train(
        self, *, trip_id: str | UUID, tenant_id: str, owner_id: str,
        actor_id: str, idempotency_key: str,
        command: SelectIntercityTrainCommand | dict,
    ) -> dict:
        payload = command if isinstance(command, SelectIntercityTrainCommand) else SelectIntercityTrainCommand.model_validate(command)
        train = payload.train
        if train.ticket_source != "12306":
            raise ValueError("动车安排必须来自已接入的 12306 查询")
        identity = "|".join((
            train.travel_date.isoformat(), train.departure_station,
            train.arrival_station, train.train_code,
        ))
        self._assert_selection_id(train.selection_id, "train", "12306", identity)
        current = self._get_trip_document(trip_id, tenant_id=tenant_id, owner_id=owner_id)
        document = current["document"]
        arrangements = document.setdefault("arrangements", {"lodgings": [], "intercity_trains": []})
        trains = arrangements.setdefault("intercity_trains", [])
        record = train.model_dump(mode="json")
        existing_index = next((
            index for index, item in enumerate(trains)
            if item.get("selection_id") == train.selection_id
        ), None)
        if existing_index is None:
            trains.append(record)
        else:
            trains[existing_index] = record
        validated = TripDocumentV2.model_validate(document)
        return self.apply_document(
            trip_id=trip_id, tenant_id=tenant_id, owner_id=owner_id,
            actor_id=actor_id, expected_revision=payload.expected_revision,
            idempotency_key=idempotency_key, command_type="structured_edit",
            change_summary=f"添加城际交通：{train.train_code}（计划参考，未购票）",
            document=validated,
        )

    def _get_trip_document(self, trip_id: str | UUID, *, tenant_id: str, owner_id: str) -> dict:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                trip = self._trips.get(
                    cursor, trip_id, tenant_id=tenant_id, owner_id=owner_id,
                )
        if not trip:
            raise TripNotFound("行程不存在")
        return trip

    @staticmethod
    def _assert_selection_id(selection_id: str, kind: str, source: str, identity: str) -> None:
        expected = stable_selection_id(kind, source, identity)
        if selection_id != expected:
            raise ValueError("查询结果选择编号无效或数据已变化，请重新查询")

    @staticmethod
    def _schedule_meal_time(items: list[dict], *, preferred: str) -> str:
        preferred_time = time.fromisoformat(preferred)
        start_seconds = (
            preferred_time.hour * 60 * 60
            + preferred_time.minute * 60
            + preferred_time.second
        )
        busy = []
        for item in items:
            if not item.get("start_time"):
                continue
            item_time = time.fromisoformat(item["start_time"])
            item_start = (
                item_time.hour * 60 * 60
                + item_time.minute * 60
                + item_time.second
            )
            item_end = item_start + int(item.get("duration_min") or 0) * 60
            busy.append((item_start, item_end))
        for candidate in range(start_seconds, 22 * 60 * 60, 15 * 60):
            if all(
                candidate + 60 * 60 <= start or candidate >= end
                for start, end in busy
            ):
                return f"{candidate // 3600:02d}:{candidate % 3600 // 60:02d}"
        raise ValueError("当天没有合适的餐饮时间，请先调整行程安排")

    @staticmethod
    def _insert_meal_in_order(day: dict, meal_item: dict) -> None:
        """只插入餐饮项，保留原项目顺序并刷新受相邻关系影响的路线。"""
        meal_start = time.fromisoformat(meal_item["start_time"])
        insertion_index = len(day["items"])
        for index, item in enumerate(day["items"]):
            item_start = item.get("start_time")
            if item_start and time.fromisoformat(item_start) > meal_start:
                insertion_index = index
                break
        day["items"].insert(insertion_index, meal_item)
        TripEditService._refresh_day_legs(day, deterministic_new_leg_ids=True)

    def apply_document(
        self, *, trip_id: str | UUID, tenant_id: str, owner_id: str,
        actor_id: str, expected_revision: int, idempotency_key: str,
        command_type: str, change_summary: str,
        document: TripDocumentV2 | dict,
    ) -> dict:
        if expected_revision < 1:
            raise ValueError("expected_revision must be >= 1")
        key = str(idempotency_key or "").strip()
        if not key or len(key) > 128:
            raise ValueError("Idempotency-Key must contain 1 to 128 characters")
        if not command_type or len(command_type) > 48:
            raise ValueError("command_type must contain 1 to 48 characters")
        if len(tenant_id) > 128 or len(owner_id) > 128 or len(actor_id) > 128:
            raise ValueError("trip identity fields exceed 128 characters")
        snapshot = (
            document.model_dump(mode="json")
            if isinstance(document, TripDocumentV2)
            else TripDocumentV2.model_validate(document).model_dump(mode="json")
        )
        request_hash = canonical_request_hash({
            "trip_id": str(trip_id), "expected_revision": expected_revision,
            "command_type": command_type, "change_summary": change_summary,
            "document": snapshot,
        })

        with self._connect() as connection:
            with connection.cursor() as cursor:
                replay = self._replay_if_present(
                    cursor, trip_id=trip_id, tenant_id=tenant_id,
                    owner_id=owner_id, idempotency_key=key,
                    request_hash=request_hash,
                )
                if replay is not None:
                    return replay
                self._assert_ai_key_available(
                    cursor, trip_id=trip_id, tenant_id=tenant_id,
                    owner_id=owner_id, idempotency_key=key,
                )

                current = self._trips.get(
                    cursor, trip_id, tenant_id=tenant_id,
                    owner_id=owner_id, for_update=True,
                )
                if not current:
                    raise TripNotFound("行程不存在")
                # 并发同 key 请求会在 trip 行锁处等待；锁后重查以返回赢家结果。
                replay = self._replay_if_present(
                    cursor, trip_id=trip_id, tenant_id=tenant_id,
                    owner_id=owner_id, idempotency_key=key,
                    request_hash=request_hash,
                )
                if replay is not None:
                    return replay
                self._assert_ai_key_available(
                    cursor, trip_id=trip_id, tenant_id=tenant_id,
                    owner_id=owner_id, idempotency_key=key,
                )
                if int(current["revision"]) != expected_revision:
                    raise VersionConflict("行程版本已变化，请刷新后重试")

                response = self._commit_locked(
                    cursor, trip_id=trip_id, tenant_id=tenant_id,
                    owner_id=owner_id, actor_id=actor_id,
                    expected_revision=expected_revision,
                    idempotency_key=key, request_hash=request_hash,
                    command_type=command_type,
                    change_summary=change_summary or command_type,
                    current=current, snapshot=snapshot,
                )
        return {**response, "replayed": False}

    def apply_operation(
        self, *, trip_id: str | UUID, tenant_id: str, owner_id: str,
        actor_id: str, idempotency_key: str,
        command: StructuredTripEditCommand | dict,
        _request_hash: str | None = None,
        _command_type: str = "structured_edit",
        _response_extra: dict | None = None,
        _complete_ai_request: bool = False,
        _ai_metadata: dict | None = None,
    ) -> dict:
        """在行锁内应用一次结构化编辑，再以现有 CAS 写入新 Revision。"""
        payload = (
            command if isinstance(command, StructuredTripEditCommand)
            else StructuredTripEditCommand.model_validate(command)
        )
        key = str(idempotency_key or "").strip()
        if not key or len(key) > 128:
            raise ValueError("Idempotency-Key must contain 1 to 128 characters")
        if len(tenant_id) > 128 or len(owner_id) > 128 or len(actor_id) > 128:
            raise ValueError("trip identity fields exceed 128 characters")
        operation = payload.operation.model_dump(mode="json", exclude_unset=True)
        command_type = _command_type
        if not command_type or len(command_type) > 48:
            raise ValueError("command_type must contain 1 to 48 characters")
        request_hash = _request_hash or canonical_request_hash({
            "trip_id": str(trip_id),
            "expected_revision": payload.expected_revision,
            "command_type": command_type,
            "change_summary": payload.change_summary,
            "operation": operation,
        })
        if len(request_hash) != 64 or any(char not in "0123456789abcdef" for char in request_hash):
            raise ValueError("request hash must be a lowercase SHA-256 digest")

        with self._connect() as connection:
            with connection.cursor() as cursor:
                replay = self._replay_if_present(
                    cursor, trip_id=trip_id, tenant_id=tenant_id,
                    owner_id=owner_id, idempotency_key=key,
                    request_hash=request_hash,
                )
                if replay is not None:
                    return replay
                if not _complete_ai_request:
                    self._assert_ai_key_available(
                        cursor, trip_id=trip_id, tenant_id=tenant_id,
                        owner_id=owner_id, idempotency_key=key,
                    )
                current = self._trips.get(
                    cursor, trip_id, tenant_id=tenant_id,
                    owner_id=owner_id, for_update=True,
                )
                if not current:
                    raise TripNotFound("行程不存在")
                replay = self._replay_if_present(
                    cursor, trip_id=trip_id, tenant_id=tenant_id,
                    owner_id=owner_id, idempotency_key=key,
                    request_hash=request_hash,
                )
                if replay is not None:
                    return replay
                if not _complete_ai_request:
                    self._assert_ai_key_available(
                        cursor, trip_id=trip_id, tenant_id=tenant_id,
                        owner_id=owner_id, idempotency_key=key,
                    )
                if int(current["revision"]) != payload.expected_revision:
                    raise VersionConflict("行程版本已变化，请刷新后重试")

                snapshot = self._apply_structured_operation(
                    current["document"], operation,
                )
                response = self._commit_locked(
                    cursor, trip_id=trip_id, tenant_id=tenant_id,
                    owner_id=owner_id, actor_id=actor_id,
                    expected_revision=payload.expected_revision,
                    idempotency_key=key, request_hash=request_hash,
                    command_type=command_type,
                    change_summary=payload.change_summary,
                    current=current, snapshot=snapshot,
                    response_extra=_response_extra,
                )
                if _complete_ai_request:
                    ai_receipt_fields = (
                        "status", "saved", "trip_id", "base_revision",
                        "new_revision", "operation_key", "change_summary", "diff",
                    )
                    self._ai_edit_requests.finish(
                        cursor, trip_id=trip_id, tenant_id=tenant_id,
                        owner_id=owner_id, idempotency_key=key,
                        status="succeeded",
                        response={
                            name: response[name] for name in ai_receipt_fields
                            if name in response
                        },
                        metadata=_ai_metadata, allow_unknown=True,
                    )
        return {**response, "replayed": False}

    def persist_ai_pending_resolution(
        self, *, trip_id: str | UUID, tenant_id: str, owner_id: str,
        expected_revision: int, idempotency_key: str, response: dict,
        metadata: dict, request_id: UUID | str, request_sha256: str,
    ) -> dict:
        """只为仍在运行或被超时回收的原始请求保存 Pending，不改正式 Trip。"""
        with self._connect() as connection:
            with connection.cursor() as cursor:
                current = self._trips.get(
                    cursor, trip_id, tenant_id=tenant_id,
                    owner_id=owner_id, for_update=True,
                )
                if not current:
                    raise TripNotFound("行程不存在")
                request = self._ai_edit_requests.get(
                    cursor, trip_id=trip_id, tenant_id=tenant_id,
                    owner_id=owner_id, idempotency_key=idempotency_key,
                    for_update=True,
                )
                if not request:
                    raise RuntimeError("AI 编辑请求账本不存在")
                if (
                    request["request_id"] != str(request_id)
                    or request["request_sha256"] != request_sha256
                    or request["expected_revision"] != expected_revision
                ):
                    raise RuntimeError("AI 编辑请求身份不匹配")
                stale_unknown = (
                    request["status"] == "unknown"
                    and request["metadata"].get("unknown_reason")
                    == "stale_processing"
                )
                if request["status"] != "processing" and not stale_unknown:
                    return {**request["response"], "replayed": True}
                if int(current["revision"]) != expected_revision:
                    result = {
                        "status": "failed", "saved": False,
                        "trip_id": str(trip_id),
                        "base_revision": expected_revision,
                        "operation_key": idempotency_key,
                        "code": "VERSION_CONFLICT",
                        "conflicts": [{
                            "conflict_code": "VERSION_CONFLICT",
                            "severity": "BLOCKED",
                            "message": "行程版本已变化，请刷新后重试。",
                            "affected_item_ids": [],
                            "allowed_resolutions": [],
                        }],
                    }
                    self._ai_edit_requests.finish(
                        cursor, trip_id=trip_id, tenant_id=tenant_id,
                        owner_id=owner_id, idempotency_key=idempotency_key,
                        status="failed", response=result,
                        metadata={**metadata, "result": "version_conflict"},
                        allow_unknown=True,
                    )
                    return {**result, "replayed": False}
                self._ai_edit_requests.finish_pending_resolution(
                    cursor, request_id=request_id, trip_id=trip_id,
                    tenant_id=tenant_id, owner_id=owner_id,
                    idempotency_key=idempotency_key,
                    request_sha256=request_sha256,
                    expected_revision=expected_revision,
                    response=response, metadata=metadata,
                )
        return {**response, "replayed": False}

    def persist_ai_pending_confirmation(
        self, *, trip_id: str | UUID, tenant_id: str, owner_id: str,
        expected_revision: int, idempotency_key: str, response: dict,
        metadata: dict, request_id: UUID | str, request_sha256: str,
    ) -> dict:
        """持久保存普通 AI 草案，不修改正式 Trip 或 Revision。"""
        with self._connect() as connection:
            with connection.cursor() as cursor:
                current = self._trips.get(
                    cursor, trip_id, tenant_id=tenant_id,
                    owner_id=owner_id, for_update=True,
                )
                if not current:
                    raise TripNotFound("行程不存在")
                request = self._ai_edit_requests.get(
                    cursor, trip_id=trip_id, tenant_id=tenant_id,
                    owner_id=owner_id, idempotency_key=idempotency_key,
                    for_update=True,
                )
                if not request:
                    raise RuntimeError("AI 编辑请求账本不存在")
                if (
                    request["request_id"] != str(request_id)
                    or request["request_sha256"] != request_sha256
                    or request["expected_revision"] != expected_revision
                ):
                    raise RuntimeError("AI 编辑请求身份不匹配")
                stale_unknown = (
                    request["status"] == "unknown"
                    and request["metadata"].get("unknown_reason")
                    == "stale_processing"
                )
                if request["status"] != "processing" and not stale_unknown:
                    return {**request["response"], "replayed": True}
                if int(current["revision"]) != expected_revision:
                    result = {
                        "status": "failed", "saved": False,
                        "trip_id": str(trip_id),
                        "base_revision": expected_revision,
                        "operation_key": idempotency_key,
                        "code": "VERSION_CONFLICT",
                        "conflicts": [{
                            "conflict_code": "VERSION_CONFLICT",
                            "severity": "BLOCKED",
                            "message": "行程版本已变化，请刷新后重试。",
                            "affected_item_ids": [],
                            "allowed_resolutions": [],
                        }],
                    }
                    self._ai_edit_requests.finish(
                        cursor, trip_id=trip_id, tenant_id=tenant_id,
                        owner_id=owner_id, idempotency_key=idempotency_key,
                        status="failed", response=result,
                        metadata={**metadata, "result": "version_conflict"},
                        allow_unknown=True,
                    )
                    return {**result, "replayed": False}
                self._ai_edit_requests.finish_pending_confirmation(
                    cursor, request_id=request_id, trip_id=trip_id,
                    tenant_id=tenant_id, owner_id=owner_id,
                    idempotency_key=idempotency_key,
                    request_sha256=request_sha256,
                    expected_revision=expected_revision,
                    response=response, metadata=metadata,
                )
        return {**response, "replayed": False}

    def confirm_ai_edit_draft(
        self, *, trip_id: str | UUID, tenant_id: str, owner_id: str,
        actor_id: str, pending_id: UUID | str,
    ) -> dict | None:
        """原子消费普通 AI 草案并写一次 Revision；Trip/草案共用事务锁。"""
        with self._connect() as connection:
            with connection.cursor() as cursor:
                current = self._trips.get(
                    cursor, trip_id, tenant_id=tenant_id,
                    owner_id=owner_id, for_update=True,
                )
                if not current:
                    raise TripNotFound("行程不存在")
                pending = self._ai_edit_requests.get_pending_confirmation(
                    cursor, trip_id=trip_id, tenant_id=tenant_id,
                    owner_id=owner_id, pending_id=pending_id,
                    for_update=True,
                )
                if not pending:
                    return None
                key = pending["idempotency_key"]
                request_hash = pending["request_sha256"]
                response = pending["response"]
                contract = response.get("pending_confirmation") or {}
                expected_revision = pending["expected_revision"]

                if pending["status"] == "succeeded":
                    replay = self._replay_if_present(
                        cursor, trip_id=trip_id, tenant_id=tenant_id,
                        owner_id=owner_id, idempotency_key=key,
                        request_hash=request_hash,
                    )
                    if replay is None:
                        raise RuntimeError("AI 草案成功状态与正式操作账本不一致")
                    return {
                        **replay, "status": "succeeded", "saved": True,
                        "pending_id": str(pending_id),
                        "pending_confirmation": {
                            **contract, "status": "consumed",
                        },
                    }
                if pending["status"] != "pending_confirmation":
                    return {**response, "replayed": True}

                expires_at = datetime.fromisoformat(
                    str(contract.get("expires_at", "")).replace("Z", "+00:00"),
                )
                if expires_at <= datetime.now(timezone.utc):
                    expired = {
                        **response, "status": "expired", "saved": False,
                        "pending_confirmation": {
                            **contract, "status": "expired",
                        },
                    }
                    self._ai_edit_requests.transition_pending_confirmation(
                        cursor, trip_id=trip_id, tenant_id=tenant_id,
                        owner_id=owner_id, idempotency_key=key,
                        status="expired", response=expired,
                    )
                    return {**expired, "replayed": False}

                if int(current["revision"]) != expected_revision:
                    conflict = {
                        "conflict_code": "VERSION_CONFLICT",
                        "severity": "BLOCKED",
                        "message": "行程版本已变化，不能应用旧的 AI 草案。",
                        "affected_item_ids": [],
                        "allowed_resolutions": [],
                    }
                    failed = {
                        **response, "status": "failed", "saved": False,
                        "code": "VERSION_CONFLICT",
                        "conflicts": [conflict],
                        "pending_confirmation": {
                            **contract, "status": "version_conflict",
                        },
                    }
                    self._ai_edit_requests.transition_pending_confirmation(
                        cursor, trip_id=trip_id, tenant_id=tenant_id,
                        owner_id=owner_id, idempotency_key=key,
                        status="failed", response=failed,
                    )
                    return {**failed, "replayed": False}

                diff = contract.get("diff") or {}
                changes = diff.get("changes") if isinstance(diff, dict) else None
                if not isinstance(changes, list) or not changes:
                    failed = {
                        **response, "status": "failed", "saved": False,
                        "code": "AI_EDIT_NO_CHANGES",
                        "message": "这项修改没有实际差异，正式行程没有变化。",
                        "pending_confirmation": {
                            **contract, "status": "blocked",
                        },
                    }
                    self._ai_edit_requests.transition_pending_confirmation(
                        cursor, trip_id=trip_id, tenant_id=tenant_id,
                        owner_id=owner_id, idempotency_key=key,
                        status="failed", response=failed,
                    )
                    return {**failed, "replayed": False}

                plan = pending["metadata"].get("pending_confirmation") or {}
                operation = plan.get("operation")
                if not isinstance(operation, dict):
                    raise RuntimeError("AI 草案缺少服务端操作内容")
                summary = str(plan.get("change_summary") or "")
                try:
                    command = StructuredTripEditCommand.model_validate({
                        "expected_revision": expected_revision,
                        "change_summary": summary,
                        "operation": operation,
                    })
                    normalized_operation = command.operation.model_dump(
                        mode="json", exclude_unset=True,
                    )
                    snapshot = self._apply_structured_operation(
                        current["document"], normalized_operation,
                    )
                    validate_trip_write(
                        snapshot, current_document=current["document"],
                    )
                    saved = self._commit_locked(
                        cursor, trip_id=trip_id, tenant_id=tenant_id,
                        owner_id=owner_id, actor_id=actor_id,
                        expected_revision=expected_revision,
                        idempotency_key=key, request_hash=request_hash,
                        command_type="ai_edit",
                        change_summary=summary, current=current, snapshot=snapshot,
                        response_extra={
                            "status": "succeeded", "base_revision": expected_revision,
                            "new_revision": expected_revision + 1,
                            "operation_key": key,
                            "pending_id": str(pending_id),
                            "change_summary": summary,
                            "diff": contract.get("diff") or {"changes": []},
                            "conflicts": [],
                            "pending_confirmation": {
                                **contract, "status": "consumed",
                            },
                        },
                    )
                except VersionConflict:
                    conflict = {
                        "conflict_code": "VERSION_CONFLICT",
                        "severity": "BLOCKED",
                        "message": "行程版本已变化，不能应用旧的 AI 草案。",
                        "affected_item_ids": [], "allowed_resolutions": [],
                    }
                    failed = {
                        **response, "status": "failed", "saved": False,
                        "code": "VERSION_CONFLICT", "conflicts": [conflict],
                        "pending_confirmation": {
                            **contract, "status": "version_conflict",
                        },
                    }
                    self._ai_edit_requests.transition_pending_confirmation(
                        cursor, trip_id=trip_id, tenant_id=tenant_id,
                        owner_id=owner_id, idempotency_key=key,
                        status="failed", response=failed,
                    )
                    return {**failed, "replayed": False}
                except TripWriteConflictError as exc:
                    failed = {
                        **response, "status": "failed", "saved": False,
                        "code": "AI_EDIT_VALIDATION_REJECTED",
                        "conflicts": [exc.conflict],
                        "pending_confirmation": {
                            **contract, "status": "blocked",
                        },
                    }
                    self._ai_edit_requests.transition_pending_confirmation(
                        cursor, trip_id=trip_id, tenant_id=tenant_id,
                        owner_id=owner_id, idempotency_key=key,
                        status="failed", response=failed,
                    )
                    return {**failed, "replayed": False}
                except ValueError:
                    failed = {
                        **response, "status": "failed", "saved": False,
                        "code": "AI_EDIT_VALIDATION_REJECTED",
                        "pending_confirmation": {
                            **contract, "status": "blocked",
                        },
                    }
                    self._ai_edit_requests.transition_pending_confirmation(
                        cursor, trip_id=trip_id, tenant_id=tenant_id,
                        owner_id=owner_id, idempotency_key=key,
                        status="failed", response=failed,
                    )
                    return {**failed, "replayed": False}

                consumed = {
                    **saved, "status": "succeeded",
                    "pending_confirmation": {
                        **contract, "status": "consumed",
                    },
                }
                persisted = {
                    name: value for name, value in consumed.items()
                    if name != "document"
                }
                self._ai_edit_requests.transition_pending_confirmation(
                    cursor, trip_id=trip_id, tenant_id=tenant_id,
                    owner_id=owner_id, idempotency_key=key,
                    status="succeeded", response=persisted,
                )
        return {**consumed, "replayed": False}

    def cancel_ai_edit_draft(
        self, *, trip_id: str | UUID, tenant_id: str, owner_id: str,
        pending_id: UUID | str,
    ) -> dict | None:
        """取消未确认的普通 AI 草案；不能触发 Trip 或 Revision 写入。"""
        with self._connect() as connection:
            with connection.cursor() as cursor:
                current = self._trips.get(
                    cursor, trip_id, tenant_id=tenant_id,
                    owner_id=owner_id, for_update=True,
                )
                if not current:
                    raise TripNotFound("行程不存在")
                pending = self._ai_edit_requests.get_pending_confirmation(
                    cursor, trip_id=trip_id, tenant_id=tenant_id,
                    owner_id=owner_id, pending_id=pending_id,
                    for_update=True,
                )
                if not pending:
                    return None
                response = pending["response"]
                contract = response.get("pending_confirmation") or {}
                if pending["status"] != "pending_confirmation":
                    return {**response, "replayed": True}
                expires_at = datetime.fromisoformat(
                    str(contract.get("expires_at", "")).replace("Z", "+00:00"),
                )
                status = (
                    "expired" if expires_at <= datetime.now(timezone.utc)
                    else "cancelled"
                )
                result = {
                    **response, "status": status, "saved": False,
                    "pending_confirmation": {**contract, "status": status},
                }
                self._ai_edit_requests.transition_pending_confirmation(
                    cursor, trip_id=trip_id, tenant_id=tenant_id,
                    owner_id=owner_id, idempotency_key=pending["idempotency_key"],
                    status=status, response=result,
                )
        return {**result, "replayed": False}

    def resolve_ai_pending(
        self, *, trip_id: str | UUID, tenant_id: str, owner_id: str,
        actor_id: str, pending_id: UUID | str, resolution_id: str,
        idempotency_key: str,
    ) -> dict:
        """在同一事务中消费 pending、写入 Revision 和确认请求回执。"""
        key = str(idempotency_key or "").strip()
        if not key or len(key) > 128:
            raise ValueError("Idempotency-Key must contain 1 to 128 characters")
        request_hash = canonical_request_hash({
            "trip_id": str(trip_id), "pending_id": str(pending_id),
            "resolution_id": resolution_id,
            "command_type": "ai_edit_resolution",
        })
        with self._connect() as connection:
            with connection.cursor() as cursor:
                current = self._trips.get(
                    cursor, trip_id, tenant_id=tenant_id,
                    owner_id=owner_id, for_update=True,
                )
                if not current:
                    raise TripNotFound("行程不存在")

                confirmation = self._ai_edit_requests.get(
                    cursor, trip_id=trip_id, tenant_id=tenant_id,
                    owner_id=owner_id, idempotency_key=key,
                    for_update=True,
                )
                if confirmation:
                    return self._replay_resolution(
                        cursor, confirmation, request_hash, trip_id,
                        tenant_id, owner_id, key,
                    )
                operation = self._operations.get_by_key(
                    cursor, trip_id, key, tenant_id=tenant_id,
                    owner_id=owner_id,
                )
                if operation:
                    if operation["request_sha256"] != request_hash:
                        raise IdempotencyConflict(
                            "Idempotency-Key 已用于其他行程操作",
                        )
                    return {**operation["response"], "replayed": True}

                pending = self._ai_edit_requests.get_pending(
                    cursor, trip_id=trip_id, tenant_id=tenant_id,
                    owner_id=owner_id, pending_id=pending_id,
                    for_update=True,
                )
                if not pending:
                    raise TripNotFound("待解决操作不存在")
                expected_revision = pending["expected_revision"]
                inserted = self._ai_edit_requests.reserve(
                    cursor, request_id=uuid4(), trip_id=trip_id,
                    tenant_id=tenant_id, owner_id=owner_id,
                    idempotency_key=key, request_sha256=request_hash,
                    expected_revision=expected_revision,
                )
                if not inserted:
                    confirmation = self._ai_edit_requests.get(
                        cursor, trip_id=trip_id, tenant_id=tenant_id,
                        owner_id=owner_id, idempotency_key=key,
                        for_update=True,
                    )
                    if not confirmation:
                        raise RuntimeError("确认请求预留状态不可读取")
                    return self._replay_resolution(
                        cursor, confirmation, request_hash, trip_id,
                        tenant_id, owner_id, key,
                    )

                if pending["status"] != "pending_resolution":
                    expired = pending["status"] == "expired"
                    return self._finish_resolution_failure(
                        cursor, trip_id=trip_id, tenant_id=tenant_id,
                        owner_id=owner_id, key=key, pending_id=str(pending_id),
                        expected_revision=expected_revision,
                        code="PENDING_EXPIRED" if expired else "PENDING_NOT_ACTIVE",
                        message=("待确认操作已过期。" if expired
                                 else "待确认操作已结束，不能再次执行。"),
                        request_hash=request_hash,
                    )

                pending_response = pending["response"]
                pending_contract = pending_response.get("pending_resolution") or {}
                expires_at = datetime.fromisoformat(
                    str(pending_contract.get("expires_at", "")).replace("Z", "+00:00"),
                )
                if expires_at <= datetime.now(timezone.utc):
                    expired = {
                        **pending_response, "status": "expired", "saved": False,
                        "pending_resolution": {**pending_contract, "status": "expired"},
                    }
                    self._ai_edit_requests.transition_pending(
                        cursor, trip_id=trip_id, tenant_id=tenant_id,
                        owner_id=owner_id, idempotency_key=pending["idempotency_key"],
                        status="expired", response=expired,
                    )
                    return self._finish_resolution_failure(
                        cursor, trip_id=trip_id, tenant_id=tenant_id,
                        owner_id=owner_id, key=key, pending_id=str(pending_id),
                        expected_revision=expected_revision,
                        code="PENDING_EXPIRED", message="待确认操作已过期。",
                        request_hash=request_hash,
                    )
                if int(current["revision"]) != expected_revision:
                    failed = {
                        **pending_response, "status": "failed", "saved": False,
                        "code": "VERSION_CONFLICT",
                        "pending_resolution": {
                            **pending_contract, "status": "version_conflict",
                        },
                        "conflicts": [{
                            "conflict_code": "VERSION_CONFLICT",
                            "severity": "BLOCKED",
                            "message": "行程版本已变化，不能应用旧的解决方案。",
                            "affected_item_ids": pending_contract.get(
                                "affected_item_ids", [],
                            ),
                            "allowed_resolutions": [],
                        }],
                    }
                    self._ai_edit_requests.transition_pending(
                        cursor, trip_id=trip_id, tenant_id=tenant_id,
                        owner_id=owner_id, idempotency_key=pending["idempotency_key"],
                        status="failed", response=failed,
                    )
                    return self._finish_resolution_failure(
                        cursor, trip_id=trip_id, tenant_id=tenant_id,
                        owner_id=owner_id, key=key, pending_id=str(pending_id),
                        expected_revision=expected_revision,
                        code="VERSION_CONFLICT",
                        message="行程版本已变化，不能应用旧的解决方案。",
                        request_hash=request_hash,
                        conflicts=failed["conflicts"],
                    )

                plan = pending["metadata"].get("pending_resolution") or {}
                resolution_operations = plan.get("resolution_operations") or {}
                resolution = resolution_operations.get(resolution_id)
                if not resolution:
                    return self._finish_resolution_failure(
                        cursor, trip_id=trip_id, tenant_id=tenant_id,
                        owner_id=owner_id, key=key, pending_id=str(pending_id),
                        expected_revision=expected_revision,
                        code="INVALID_RESOLUTION", message="该解决选项不属于当前待确认操作。",
                        request_hash=request_hash,
                    )

                original_operation = plan.get("operation") or {}
                operation = resolution.get("operation") or {}
                mutable_fields = set(plan.get("mutable_fields") or [])
                authorized_scope = plan.get("authorized_scope") or {}
                changed_fields = {
                    name for name in set(original_operation) | set(operation)
                    if original_operation.get(name) != operation.get(name)
                }
                if (
                    operation.get("op") != original_operation.get("op")
                    or operation.get("item_id") != original_operation.get("item_id")
                    or authorized_scope.get("operation_type") != operation.get("op")
                    or authorized_scope.get("item_id") != operation.get("item_id")
                    or mutable_fields != set(authorized_scope.get("mutable_fields") or [])
                    or not changed_fields
                    or not changed_fields.issubset(mutable_fields)
                ):
                    return self._finish_resolution_failure(
                        cursor, trip_id=trip_id, tenant_id=tenant_id,
                        owner_id=owner_id, key=key, pending_id=str(pending_id),
                        expected_revision=expected_revision,
                        code="INVALID_RESOLUTION", message="解决选项超出原始修改范围。",
                        request_hash=request_hash,
                    )

                summary = str(plan.get("change_summary") or "解决行程冲突")
                try:
                    command = StructuredTripEditCommand.model_validate({
                        "expected_revision": expected_revision,
                        "change_summary": summary,
                        "operation": operation,
                    })
                    operation = command.operation.model_dump(
                        mode="json", exclude_unset=True,
                    )
                    snapshot = self._apply_structured_operation(
                        current["document"], operation,
                    )
                    validate_trip_write(
                        snapshot, current_document=current["document"],
                    )
                    response = self._commit_locked(
                        cursor, trip_id=trip_id, tenant_id=tenant_id,
                        owner_id=owner_id, actor_id=actor_id,
                        expected_revision=expected_revision,
                        idempotency_key=key, request_hash=request_hash,
                        command_type="ai_edit_resolution",
                        change_summary=summary, current=current, snapshot=snapshot,
                        response_extra={
                            "status": "saved", "base_revision": expected_revision,
                            "new_revision": expected_revision + 1,
                            "operation_key": key,
                            "original_operation_key": pending["idempotency_key"],
                            "pending_id": str(pending_id),
                            "resolution_id": resolution_id,
                            "change_summary": summary,
                            "diff": resolution.get("diff", {}),
                            "conflicts": [],
                        },
                    )
                except TripWriteConflictError as exc:
                    failed = {
                        **pending_response, "status": "failed", "saved": False,
                        "code": "AI_EDIT_VALIDATION_REJECTED",
                        "pending_resolution": {**pending_contract, "status": "blocked"},
                        "conflicts": [exc.conflict],
                    }
                    self._ai_edit_requests.transition_pending(
                        cursor, trip_id=trip_id, tenant_id=tenant_id,
                        owner_id=owner_id, idempotency_key=pending["idempotency_key"],
                        status="failed", response=failed,
                    )
                    return self._finish_resolution_failure(
                        cursor, trip_id=trip_id, tenant_id=tenant_id,
                        owner_id=owner_id, key=key, pending_id=str(pending_id),
                        expected_revision=expected_revision,
                        code="AI_EDIT_VALIDATION_REJECTED",
                        message="解决方案重新校验未通过，行程没有保存。",
                        request_hash=request_hash, conflicts=[exc.conflict],
                    )
                except VersionConflict:
                    return self._finish_resolution_failure(
                        cursor, trip_id=trip_id, tenant_id=tenant_id,
                        owner_id=owner_id, key=key, pending_id=str(pending_id),
                        expected_revision=expected_revision,
                        code="VERSION_CONFLICT", message="行程版本已变化，不能应用旧的解决方案。",
                        request_hash=request_hash,
                    )

                consumed = {
                    **pending_response, "status": "succeeded", "saved": True,
                    "new_revision": expected_revision + 1,
                    "resolution_operation_key": key,
                    "pending_resolution": {**pending_contract, "status": "consumed"},
                }
                self._ai_edit_requests.transition_pending(
                    cursor, trip_id=trip_id, tenant_id=tenant_id,
                    owner_id=owner_id, idempotency_key=pending["idempotency_key"],
                    status="succeeded", response=consumed,
                )
                self._ai_edit_requests.finish(
                    cursor, trip_id=trip_id, tenant_id=tenant_id,
                    owner_id=owner_id, idempotency_key=key,
                    status="succeeded",
                    response={name: value for name, value in response.items()
                              if name != "document"},
                    metadata={
                        "result": "succeeded", "pending_id": str(pending_id),
                        "original_operation_key": pending["idempotency_key"],
                    },
                )
        return {**response, "replayed": False}

    def cancel_ai_pending_resolution(
        self, *, trip_id: str | UUID, tenant_id: str, owner_id: str,
        pending_id: UUID | str,
    ) -> dict | None:
        """拒绝/取消一个尚未消费的 pending；与确认共享 Trip 行锁。"""
        with self._connect() as connection:
            with connection.cursor() as cursor:
                current = self._trips.get(
                    cursor, trip_id, tenant_id=tenant_id,
                    owner_id=owner_id, for_update=True,
                )
                if not current:
                    raise TripNotFound("行程不存在")
                pending = self._ai_edit_requests.get_pending(
                    cursor, trip_id=trip_id, tenant_id=tenant_id,
                    owner_id=owner_id, pending_id=pending_id,
                    for_update=True,
                )
                if not pending:
                    return None
                response = pending["response"]
                contract = response.get("pending_resolution") or {}
                if pending["status"] != "pending_resolution":
                    if pending["status"] in {"cancelled", "expired"}:
                        return {**response, "replayed": True}
                    return {
                        "status": "failed", "saved": False,
                        "trip_id": str(trip_id), "pending_id": str(pending_id),
                        "operation_key": pending["idempotency_key"],
                        "code": "PENDING_NOT_ACTIVE",
                        "message": "待确认操作已结束，不能取消或执行。",
                        "pending_resolution": {
                            **contract, "status": contract.get("status", "consumed"),
                        },
                        "replayed": True,
                    }
                expires_at = datetime.fromisoformat(
                    str(contract.get("expires_at", "")).replace("Z", "+00:00"),
                )
                expired = expires_at <= datetime.now(timezone.utc)
                status = "expired" if expired else "cancelled"
                result = {
                    **response, "status": status, "saved": False,
                    "pending_resolution": {**contract, "status": status},
                }
                self._ai_edit_requests.transition_pending(
                    cursor, trip_id=trip_id, tenant_id=tenant_id,
                    owner_id=owner_id, idempotency_key=pending["idempotency_key"],
                    status=status, response=result,
                )
        return {**result, "replayed": False}

    def _finish_resolution_failure(
        self, cursor, *, trip_id: str | UUID, tenant_id: str,
        owner_id: str, key: str, pending_id: str, expected_revision: int,
        code: str, message: str, request_hash: str,
        conflicts: list[dict] | None = None,
    ) -> dict:
        result = {
            "status": "failed", "saved": False, "trip_id": str(trip_id),
            "base_revision": expected_revision, "operation_key": key,
            "pending_id": pending_id, "code": code, "message": message,
            "conflicts": conflicts or [], "replayed": False,
        }
        self._ai_edit_requests.finish(
            cursor, trip_id=trip_id, tenant_id=tenant_id,
            owner_id=owner_id, idempotency_key=key, status="failed",
            response={name: value for name, value in result.items()
                      if name != "replayed"},
            metadata={"result": code.lower(), "pending_id": pending_id},
        )
        return result

    def _replay_resolution(
        self, cursor, existing: dict, request_hash: str,
        trip_id: str | UUID, tenant_id: str, owner_id: str, key: str,
    ) -> dict:
        if existing["request_sha256"] != request_hash:
            raise IdempotencyConflict(
                "Idempotency-Key 已用于不同的冲突解决请求",
            )
        if existing["status"] == "succeeded":
            operation = self._operations.get_by_key(
                cursor, trip_id, key, tenant_id=tenant_id, owner_id=owner_id,
            )
            if not operation or operation["request_sha256"] != request_hash:
                raise RuntimeError("冲突解决成功状态与操作账本不一致")
            return {**operation["response"], "replayed": True}
        return {**existing["response"], "replayed": True}

    def _assert_ai_key_available(
        self, cursor, *, trip_id: str | UUID, tenant_id: str,
        owner_id: str, idempotency_key: str,
    ) -> None:
        ai_request = self._ai_edit_requests.get(
            cursor, trip_id=trip_id, tenant_id=tenant_id,
            owner_id=owner_id, idempotency_key=idempotency_key,
        )
        if ai_request:
            raise IdempotencyConflict(
                "Idempotency-Key 已用于 AI 行程修改请求",
            )

    def _commit_locked(
        self, cursor, *, trip_id: str | UUID, tenant_id: str,
        owner_id: str, actor_id: str, expected_revision: int,
        idempotency_key: str, request_hash: str, command_type: str,
        change_summary: str, current: dict, snapshot: dict,
        response_extra: dict | None = None,
    ) -> dict:
        validate_trip_write(snapshot, current_document=current["document"])
        next_revision = expected_revision + 1
        updated = self._trips.update_document_cas(
            cursor, trip_id=trip_id, tenant_id=tenant_id,
            owner_id=owner_id, expected_revision=expected_revision,
            title=current["title"], document=snapshot,
        )
        if updated != 1:
            raise VersionConflict("行程版本已变化，请刷新后重试")

        self._revisions.insert(
            cursor, trip_id=trip_id, tenant_id=tenant_id,
            owner_id=owner_id, revision=next_revision,
            parent_revision=expected_revision, snapshot=snapshot,
            change_type=command_type,
            change_summary=change_summary or command_type,
            actor_id=actor_id,
        )
        response = {
            "saved": True, "trip_id": str(trip_id),
            "revision": next_revision, "document": snapshot,
            "status": "active",
        }
        if response_extra:
            response.update(response_extra)
        self._operations.insert(
            cursor, operation_id=uuid4(), trip_id=trip_id,
            tenant_id=tenant_id, owner_id=owner_id,
            idempotency_key=idempotency_key, request_sha256=request_hash,
            command_type=command_type,
            base_revision=expected_revision,
            result_revision=next_revision, response=response,
        )
        return response

    @staticmethod
    def _apply_structured_operation(current_document: dict, operation: dict) -> dict:
        """纯结构变换；不访问 Provider、LLM 或存储。"""
        document = deepcopy(current_document)
        op = operation.get("op")

        def get_day(day_id: str) -> dict:
            day = next((item for item in document["days"] if item["day_id"] == day_id), None)
            if day is None:
                raise ValueError("所选日期不属于当前行程")
            return day

        def find_item(item_id: str) -> tuple[dict, dict, int]:
            for day in document["days"]:
                for index, item in enumerate(day["items"]):
                    if item["item_id"] == item_id:
                        return day, item, index
            raise TripWriteConflictError(
                "TARGET_NOT_FOUND", "行程项不存在或已变化", (item_id,),
            )

        def insertion_index(day: dict, position: int | None) -> int:
            index = len(day["items"]) if position is None else position
            if index > len(day["items"]):
                raise ValueError("插入位置超出当天安排范围")
            return index

        if op == "add_activity":
            day = get_day(operation["day_id"])
            day["items"].insert(insertion_index(day, operation.get("position")), {
                "item_id": f"item-{uuid4().hex}",
                "kind": "activity",
                "activity_type": operation["activity_type"],
                "title": operation["title"].strip(),
                "start_time": operation.get("start_time"),
                "duration_min": operation["duration_min"],
                "fixed_start": False,
                "place": None,
                "must_visit": False,
                "locked": False,
                "note": operation.get("note", ""),
            })
        elif op == "add_place":
            day = get_day(operation["day_id"])
            place = operation["place"]
            TripEditService._assert_place_snapshot(place)
            TripEditService._assert_selection_id(
                operation["selection_id"], "place", "tencent:lbs", place["place_id"],
            )
            place_id = place["place_id"]
            day["items"].insert(insertion_index(day, operation.get("position")), {
                "item_id": f"item-{uuid4().hex}", "kind": "place",
                "activity_type": None, "title": place["name"],
                "start_time": operation.get("start_time"),
                "duration_min": operation["duration_min"],
                "fixed_start": False, "place": place,
                "must_visit": False, "locked": False, "note": "",
            })
            TripEditService._upsert_selection(document, place_id, place["name"])
        elif op == "replace_place":
            _day, item, _index = find_item(operation["item_id"])
            if item.get("locked"):
                raise TripWriteConflictError(
                    "LOCKED_ITEM_CHANGED", "locked item cannot be replaced",
                    (item["item_id"],),
                )
            place = operation["place"]
            TripEditService._assert_place_snapshot(place)
            TripEditService._assert_selection_id(
                operation["selection_id"], "place", "tencent:lbs", place["place_id"],
            )
            item.update({
                "kind": "place", "activity_type": None,
                "title": place["name"], "place": place,
                "must_visit": False,
            })
            TripEditService._upsert_selection(document, place["place_id"], place["name"])
        elif op == "update_item":
            _day, item, _index = find_item(operation["item_id"])
            for field in ("start_time", "duration_min", "note"):
                if field in operation:
                    item[field] = operation[field]
        elif op == "remove_item":
            day, item, index = find_item(operation["item_id"])
            if item.get("locked"):
                raise TripWriteConflictError(
                    "LOCKED_ITEM_REMOVED",
                    f"locked item cannot be removed: {item['item_id']}",
                    (item["item_id"],),
                )
            if item.get("fixed_start"):
                raise TripWriteConflictError(
                    "FIXED_ITEM_MOVED_OR_REMOVED",
                    f"fixed item cannot be removed: {item['item_id']}",
                    (item["item_id"],),
                )
            day["items"].pop(index)
        elif op == "move_item":
            source, item, index = find_item(operation["item_id"])
            target = get_day(operation["target_day_id"])
            if source["day_id"] == target["day_id"]:
                raise ValueError("移动目标与当前日期相同")
            if item.get("locked"):
                raise TripWriteConflictError(
                    "LOCKED_ITEM_MOVED",
                    f"locked item cannot be moved: {item['item_id']}",
                    (item["item_id"],),
                )
            if item.get("fixed_start"):
                raise TripWriteConflictError(
                    "FIXED_ITEM_MOVED_OR_REMOVED",
                    f"fixed item cannot be moved: {item['item_id']}",
                    (item["item_id"],),
                )
            source["items"].pop(index)
            target["items"].insert(insertion_index(target, operation.get("position")), item)
        elif op == "reorder_day":
            day = get_day(operation["day_id"])
            before = {item["item_id"]: item for item in day["items"]}
            requested = operation["item_ids"]
            if len(requested) != len(before) or set(requested) != set(before):
                raise ValueError("排序请求必须包含该日期的全部行程项且不能重复")
            day["items"] = [before[item_id] for item_id in requested]
        elif op == "add_day":
            count = len(document["days"])
            if count >= 60:
                raise ValueError("行程最多支持 60 天")
            document["days"].append({
                "day_id": f"day-{uuid4().hex}",
                "date": None,
                "title": operation.get("title") or f"第 {count + 1} 天",
                "items": [], "legs": [],
            })
            TripEditService._refresh_day_dates(document)
        elif op == "remove_day":
            if len(document["days"]) <= 1:
                raise ValueError("行程至少保留一天")
            day = get_day(operation["day_id"])
            if any(item.get("locked") or item.get("fixed_start") for item in day["items"]):
                raise ValueError("包含锁定或固定时间安排的日期不能删除")
            document["days"].remove(day)
            TripEditService._refresh_day_dates(document)
        elif op == "set_leg_mode":
            day = next((
                item for item in document["days"]
                if any(stop["item_id"] == operation["from_item_id"] for stop in item["items"])
                and any(stop["item_id"] == operation["to_item_id"] for stop in item["items"])
            ), None)
            if day is None:
                raise ValueError("交通路段端点不属于同一天")
            item_ids = [item["item_id"] for item in day["items"]]
            try:
                from_index = item_ids.index(operation["from_item_id"])
            except ValueError as exc:
                raise ValueError("交通路段起点不存在") from exc
            if from_index + 1 >= len(item_ids) or item_ids[from_index + 1] != operation["to_item_id"]:
                raise ValueError("交通方式只能设置在相邻地点之间")
            leg = next((
                value for value in day["legs"]
                if value["from_item_id"] == operation["from_item_id"]
                and value["to_item_id"] == operation["to_item_id"]
            ), None)
            if leg is None:
                leg = {
                    "leg_id": f"leg-{uuid4().hex}",
                    "from_item_id": operation["from_item_id"],
                    "to_item_id": operation["to_item_id"],
                    "duration_min": None, "distance_m": None, "cost_cny": None,
                    "reliability": "unavailable", "source": None, "observed_at": None,
                }
                day["legs"].append(leg)
            leg.update({
                "selected_mode": operation["selected_mode"],
                "duration_min": None, "distance_m": None, "cost_cny": None,
                "reliability": "unavailable", "source": None, "observed_at": None,
            })
        else:
            raise ValueError("不支持的结构化编辑操作")

        for day in document["days"]:
            TripEditService._refresh_day_legs(day)
        TripEditService._refresh_derived_totals_and_budget(document, op)
        validated = TripDocumentV2.model_validate(document)
        return validated.model_dump(mode="json")

    @staticmethod
    def _upsert_selection(document: dict, place_id: str, name: str) -> None:
        selections = document.setdefault("selections", [])
        selection = next((item for item in selections if item["place_id"] == place_id), None)
        if selection is None:
            selections.append({"place_id": place_id, "name": name, "preference": "interested"})
        else:
            selection["name"] = name
            if selection["preference"] == "excluded":
                selection["preference"] = "interested"

    @staticmethod
    def _assert_place_snapshot(place: dict) -> None:
        facts = place.get("facts") or {}
        if facts.get("source") != "tencent:lbs":
            raise ValueError("地点候选必须来自已接入的腾讯地点查询")
        if facts.get("verification") != "unknown":
            raise ValueError("该地点查询没有营业时间或价格核实结果")
        if facts.get("opening_hours") is not None or facts.get("ticket_price_cny") is not None:
            raise ValueError("腾讯地点查询未提供营业时间或门票价格")

    @staticmethod
    def _refresh_day_dates(document: dict) -> None:
        document["brief"]["day_count"] = len(document["days"])
        start_date = document["brief"].get("start_date")
        if start_date is None:
            for day in document["days"]:
                day["date"] = None
            return
        base_date = date.fromisoformat(start_date) if isinstance(start_date, str) else start_date
        for index, day in enumerate(document["days"]):
            day["date"] = (base_date + timedelta(days=index)).isoformat()

    @staticmethod
    def _refresh_day_legs(
        day: dict, *, deterministic_new_leg_ids: bool = False,
    ) -> None:
        existing = {
            (leg["from_item_id"], leg["to_item_id"]): leg
            for leg in day.get("legs", [])
        }
        legs: list[dict] = []
        for source, target in zip(day["items"], day["items"][1:]):
            edge = (source["item_id"], target["item_id"])
            leg = existing.get(edge)
            if leg is None:
                if deterministic_new_leg_ids:
                    edge_hash = hashlib.sha256(
                        f"{edge[0]}\0{edge[1]}".encode("utf-8")
                    ).hexdigest()
                    leg_id = f"leg-{edge_hash}"
                else:
                    leg_id = f"leg-{uuid4().hex}"
                # 缺失腿按直线距离推荐交通方式（ux2 #5）：生成/插入新安排后
                # 用户不必逐段手选；耗时/费用仍未知（无真实路线查询不编造）。
                leg = {
                    "leg_id": leg_id,
                    "from_item_id": edge[0], "to_item_id": edge[1],
                    "selected_mode": recommend_leg_mode(
                        source.get("place"), target.get("place"),
                    ),
                    "duration_min": None,
                    "distance_m": None, "cost_cny": None,
                    "reliability": "unavailable", "source": None,
                    "observed_at": None,
                }
            legs.append(leg)
        day["legs"] = legs

    @staticmethod
    def _refresh_derived_totals_and_budget(document: dict, operation: str) -> None:
        legs = [leg for day in document["days"] for leg in day.get("legs", [])]
        document["totals"]["transit_min"] = sum(
            int(leg["duration_min"])
            for leg in legs
            if leg.get("reliability") in {"verified", "estimated"}
            and leg.get("duration_min") is not None
        )
        if legs and all(
            leg.get("reliability") in {"verified", "estimated"}
            and leg.get("distance_m") is not None
            for leg in legs
        ):
            document["totals"]["distance_m"] = sum(int(leg["distance_m"]) for leg in legs)
        else:
            document["totals"]["distance_m"] = None

        budget_amount = document["brief"]["budget"].get("amount")
        estimated_cost = document["totals"].get("estimated_cost")
        health = document.setdefault("health", {"status": "ok", "issues": []})
        issues = [
            issue for issue in health.get("issues", [])
            if issue.get("code") not in {
                "BUDGET_EXCEEDED", "BUDGET_ESTIMATE_UNKNOWN", "BUDGET_ESTIMATE_REVIEW",
            }
        ]
        if budget_amount is not None and estimated_cost is not None and estimated_cost > budget_amount:
            issues.append({
                "code": "BUDGET_EXCEEDED", "severity": "warning",
                "message": "当前行程估算费用已超过预算上限，请复核安排。",
            })
        elif budget_amount is not None and operation in {
            "add_activity", "add_place", "replace_place", "remove_item", "add_day", "remove_day",
        }:
            if estimated_cost is None:
                code = "BUDGET_ESTIMATE_UNKNOWN"
                message = "本次编辑可能影响总费用，但当前没有可用的费用估算。"
            else:
                code = "BUDGET_ESTIMATE_REVIEW"
                message = "行程项已调整；缺少按项目费用明细，总费用估算需要复核。"
            issues.append({"code": code, "severity": "warning", "message": message})
        health["issues"] = issues
        if any(issue.get("severity") == "error" for issue in issues):
            health["status"] = "blocked"
        elif any(issue.get("severity") == "warning" for issue in issues):
            health["status"] = "needs_attention"

    @staticmethod
    def _validate_edit_schedule(document: dict) -> None:
        validate_trip_write(document)

    def restore(
        self, *, trip_id: str | UUID, tenant_id: str, owner_id: str,
        actor_id: str, expected_revision: int, target_revision: int,
        idempotency_key: str,
    ) -> dict:
        if target_revision < 1:
            raise ValueError("target_revision must be >= 1")
        with self._connect() as connection:
            with connection.cursor() as cursor:
                target = self._revisions.get(
                    cursor, trip_id, target_revision,
                    tenant_id=tenant_id, owner_id=owner_id,
                )
        if not target:
            raise RevisionNotFound("历史版本不存在")
        snapshot = TripDocumentV2.model_validate(target["snapshot"])
        return self.apply_document(
            trip_id=trip_id, tenant_id=tenant_id, owner_id=owner_id,
            actor_id=actor_id, expected_revision=expected_revision,
            idempotency_key=idempotency_key,
            command_type="restore_revision",
            change_summary=f"恢复版本 {target_revision}",
            document=snapshot,
        )

    def _replay_if_present(
        self, cursor, *, trip_id: str | UUID, tenant_id: str,
        owner_id: str, idempotency_key: str, request_hash: str,
    ) -> dict | None:
        operation = self._operations.get_by_key(
            cursor, trip_id, idempotency_key,
            tenant_id=tenant_id, owner_id=owner_id,
        )
        if not operation:
            return None
        if operation["request_sha256"] != request_hash:
            raise IdempotencyConflict("Idempotency-Key 已用于不同的编辑请求")
        return {**operation["response"], "replayed": True}

    @staticmethod
    def _validate_protected_items(current: dict, proposed: dict) -> None:
        validate_protected_items(current, proposed)
