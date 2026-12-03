from __future__ import annotations

import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.api.routes import mcp
from backend.core.tool_governance.models import OperationPreview
from backend.security import tool_approval
from backend.security.tool_approval import _MemoryApprovalStore

USER_HEADERS = {
    "X-Auth-Type": "jwt",
    "X-User-Id": "user-a",
    "X-Tenant-Id": "tenant-a",
}


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setattr("backend.config.auth.GATEWAY_TRUST_SECRET", "")
    app = FastAPI()
    app.include_router(mcp.router)
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture()
def memory_store(monkeypatch):
    store = _MemoryApprovalStore()
    monkeypatch.setattr(tool_approval, "_store", store)
    monkeypatch.setattr(tool_approval, "_store_degraded", False)
    return store


def _prepared_confirmation(*, user_id="user-a", tenant_id="tenant-a"):
    preview = OperationPreview(
        confirmation_id="f1aaf996d56c4d12ad8e243b5a14a06b",
        capability="mcp.dynamic.issue_tracker",
        operation="update",
        reason="更新工单",
        target={"ticket": "T-123"},
        impact={"irreversible": False},
        preview={"arguments": {"action": "update", "ticket": "T-123"}},
        args_hash="a" * 64,
        expires_at=time.time() + 60,
        tool_spec_version=3,
    )
    return tool_approval.prepare_user_confirmation(
        preview, user_id=user_id, tenant_id=tenant_id,
    )


def test_confirmation_endpoint_binds_to_authenticated_owner_and_tenant(
    client, memory_store,
):
    preview = _prepared_confirmation()
    response = client.post(
        f"/mcp/confirmations/{preview.confirmation_id}/confirm",
        headers=USER_HEADERS,
    )
    assert response.status_code == 200
    assert response.json()["confirmed"] is True
    assert response.json()["confirmation"]["confirmation_id"] == preview.confirmation_id

    replay = client.post(
        f"/mcp/confirmations/{preview.confirmation_id}/confirm",
        headers=USER_HEADERS,
    )
    assert replay.status_code == 404


def test_confirmation_endpoint_does_not_disclose_other_users_records(
    client, memory_store,
):
    preview = _prepared_confirmation()
    other_user = {
        **USER_HEADERS,
        "X-User-Id": "user-b",
    }
    response = client.post(
        f"/mcp/confirmations/{preview.confirmation_id}/confirm",
        headers=other_user,
    )
    assert response.status_code == 404
    assert memory_store.get(preview.confirmation_id)["status"] == "pending"


def test_mcp_call_binds_confirmation_and_idempotency_headers_to_runtime(
    client, monkeypatch,
):
    observed = {}

    def _route(tool_name, params):
        from backend.core.request_context import (
            get_tool_confirmation_id,
            get_tool_idempotency_key,
            get_tool_tenant_id,
            get_tool_user_id,
        )

        observed.update(
            tool=tool_name,
            confirmation_id=get_tool_confirmation_id(),
            idempotency_key=get_tool_idempotency_key(),
            user_id=get_tool_user_id(),
            tenant_id=get_tool_tenant_id(),
        )
        return {"ok": True}

    monkeypatch.setattr(mcp.manager, "route", _route)
    response = client.post(
        "/mcp/call",
        json={
            "tool_name": "mcp.dynamic.issue_tracker",
            "params": {"action": "update"},
            "confirmation_id": "f1aaf996d56c4d12ad8e243b5a14a06b",
        },
        headers={**USER_HEADERS, "Idempotency-Key": "request-key-1"},
    )
    assert response.status_code == 200
    assert observed == {
        "tool": "mcp.dynamic.issue_tracker",
        "confirmation_id": "f1aaf996d56c4d12ad8e243b5a14a06b",
        "idempotency_key": "request-key-1",
        "user_id": "user-a",
        "tenant_id": "tenant-a",
    }
