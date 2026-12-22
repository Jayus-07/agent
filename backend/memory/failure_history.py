"""Bounded view of failed Agent attempts; never used for model context."""
from datetime import datetime, timezone
from hashlib import sha256

_LIMIT = 20


def add_failure(rows, request_id, trace_id, error_code, *, created_at=None):
    """Return a new bounded list or None for a replay/invalid identity."""
    if not isinstance(request_id, str) or not request_id or len(request_id) > 200:
        return None
    if not isinstance(trace_id, str) or not trace_id or len(trace_id) > 64:
        return None
    key = sha256(request_id.encode("utf-8")).hexdigest()
    rows = [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
    if any(row.get("key") == key for row in rows):
        return None
    code = {"TIMEOUT": "TIMEOUT", "UPSTREAM_UNAVAILABLE": "UNAVAILABLE"}.get(error_code, "FAILED")
    return [*rows[-(_LIMIT - 1):], {
        "key": key,
        "trace_id": trace_id,
        "code": code,
        "created_at": (created_at or datetime.now(timezone.utc)).isoformat(),
    }]


def history_time_key(item):
    """Compare offset-aware (Postgres) and UTC-naive legacy timestamps."""
    try:
        stamp = datetime.fromisoformat(item["created_at"])
        return stamp if stamp.tzinfo is not None else stamp.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return datetime.min.replace(tzinfo=timezone.utc)


def public_failures(rows):
    """Only emit the bounded, typed presentation fields; no request/Trace IDs."""
    if not isinstance(rows, list):
        return []
    return [{
        "id": f"failed-{row['key']}",
        "role": "assistant",
        "content": "",
        "created_at": row["created_at"],
        "failure_status": row["code"].lower(),
    } for row in rows[-_LIMIT:] if isinstance(row, dict)
        and row.get("code") in ("TIMEOUT", "UNAVAILABLE", "FAILED")
        and isinstance(row.get("key"), str) and len(row["key"]) == 64
        and isinstance(row.get("created_at"), str)]
