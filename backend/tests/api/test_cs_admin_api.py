"""test_cs_admin_api.py — CS Admin API route tests.

Covers:
- GET /cs/conversations — paginated list, filters, keyset cursor
- GET /cs/conversations/{id} — detail with messages, 404 on missing
- GET /cs/conversations/{id}/traces — trace resolution, 503 on DB error
- Backward compatibility: existing observability endpoints unaffected
"""
from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.api.routes import cs_admin


@pytest.fixture
def client(monkeypatch):
    """Minimal FastAPI app with only the cs_admin router."""
    app = FastAPI()
    app.include_router(cs_admin.router)
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def confirm_client():
    app = FastAPI()
    app.include_router(cs_admin.confirm_router)
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture(autouse=True)
def _operator_identity(monkeypatch):
    """STOP CS-A P0-1：list/stats/detail/traces 已挂 operator 闸 + 租户谓词。

    默认以「平台 admin（tenant=default）」身份驱动全部用例；个别用例
    （guest/普通用户/他人会话 403）在自己的作用域内覆盖 resolve_identity。
    """
    from backend.app.api.identity import Identity

    monkeypatch.setattr(
        "backend.app.api.identity.resolve_identity",
        lambda req: Identity(
            user_id="op-1", user_name="op-1", auth_type="jwt",
            source="header", roles=("admin",), tenant_id="default",
        ),
    )


def _conv_row_stub(user_id="user-1", tenant_id="default", assigned=None):
    """detail/traces 归属校验的会话行桩（AsyncSessionLocal.first()）。"""
    from types import SimpleNamespace

    class _Result:
        def first(self):
            return SimpleNamespace(
                user_id=user_id, tenant_id=tenant_id,
                assigned_agent_id=assigned,
            )

    class _DB:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def execute(self, _q):
            return _Result()

    return _DB()


def _make_summary(**overrides):
    defaults = dict(
        conversation_id="conv-001",
        user_id="user-1",
        conversation_status="active",
        handling_mode="ai",
        priority="normal",
        message_count=4,
        trace_count=2,
        last_trace_id="trace-abc",
        last_activity_at="2026-09-04T10:00:00+00:00",
        created_at="2026-09-04T09:00:00+00:00",
        summary=None,
    )
    defaults.update(overrides)
    return defaults


class TestListConversations:

    def test_list_paths_do_not_redirect(self, client, monkeypatch):
        """管理端会话列表的两种斜杠形式都应直接返回结果。"""
        async def fake_list(**kwargs):
            return cs_admin.PaginatedConversations(items=[], total=0, has_more=False)

        monkeypatch.setattr(cs_admin, "_async_list_conversations", fake_list)
        for path in ("/cs/conversations", "/cs/conversations/"):
            resp = client.get(path, follow_redirects=False)
            assert resp.status_code == 200
            assert not resp.history
            assert resp.json()["items"] == []

    def test_empty_list(self, client, monkeypatch):
        """No conversations → empty items, total=0, has_more=False."""
        async def fake_list(**kwargs):
            return cs_admin.PaginatedConversations(items=[], total=0, has_more=False)

        monkeypatch.setattr(cs_admin, "_async_list_conversations", fake_list)
        resp = client.get("/cs/conversations")
        assert resp.status_code == 200
        data = resp.json()
        assert data["items"] == []
        assert data["total"] == 0
        assert data["has_more"] is False

    def test_returns_items(self, client, monkeypatch):
        """List endpoint returns conversation summaries."""
        items = [cs_admin.ConversationSummary(**_make_summary())]

        async def fake_list(**kwargs):
            return cs_admin.PaginatedConversations(items=items, total=1, has_more=False)

        monkeypatch.setattr(cs_admin, "_async_list_conversations", fake_list)
        resp = client.get("/cs/conversations")
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["items"]) == 1
        assert data["items"][0]["conversation_id"] == "conv-001"

    def test_db_error_returns_503(self, client, monkeypatch):
        """DB failure → 503 with detail message."""
        async def fake_list(**kwargs):
            raise RuntimeError("connection refused")

        monkeypatch.setattr(cs_admin, "_async_list_conversations", fake_list)
        resp = client.get("/cs/conversations")
        assert resp.status_code == 503
        assert "unavailable" in resp.json()["detail"].lower()

    def test_limit_param_accepted(self, client, monkeypatch):
        """limit query param is forwarded correctly."""
        received_kwargs = {}

        async def fake_list(**kwargs):
            received_kwargs.update(kwargs)
            return cs_admin.PaginatedConversations(items=[], total=0, has_more=False)

        monkeypatch.setattr(cs_admin, "_async_list_conversations", fake_list)
        resp = client.get("/cs/conversations?limit=5")
        assert resp.status_code == 200
        assert received_kwargs.get("limit") == 5

    def test_filter_params_accepted(self, client, monkeypatch):
        """status/handling_mode/user_id/q filters are forwarded."""
        received_kwargs = {}

        async def fake_list(**kwargs):
            received_kwargs.update(kwargs)
            return cs_admin.PaginatedConversations(items=[], total=0, has_more=False)

        monkeypatch.setattr(cs_admin, "_async_list_conversations", fake_list)
        resp = client.get("/cs/conversations?status=active&handling_mode=ai&user_id=u1&q=hello")
        assert resp.status_code == 200
        assert received_kwargs["status"] == "active"
        assert received_kwargs["handling_mode"] == "ai"
        assert received_kwargs["user_id"] == "u1"
        assert received_kwargs["q"] == "hello"


class TestGetConversation:

    def test_detail_includes_waiting_handoff_for_supervisor_reassign(
        self, monkeypatch,
    ):
        """主管详情要返回排队中 handoff ID，才能定向重派。"""
        import asyncio
        from types import SimpleNamespace

        from backend.app.api.routes.cs_admin_subroutes.conversations import (
            _async_get_conversation,
        )

        now = datetime(2026, 12, 2, tzinfo=timezone.utc)
        conv = SimpleNamespace(
            conversation_id="conv-waiting",
            user_id="user-1",
            tenant_id="default",
            conversation_status="open",
            handling_mode="waiting_human",
            priority="normal",
            channel="web",
            summary="派单验收",
            context_summary=None,
            trace_count=0,
            last_trace_id=None,
            created_at=now,
            last_activity_at=now,
        )

        class _Result:
            def scalar_one_or_none(self):
                return conv

            def scalars(self):
                return self

            def all(self):
                return []

        class _DB:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def execute(self, _query):
                return _Result()

            async def scalar(self, query):
                sql = str(query.compile(compile_kwargs={"literal_binds": True}))
                return "handoff-waiting" if "waiting_human" in sql else None

        monkeypatch.setattr(
            "backend.memory.database.AsyncSessionLocal", lambda: _DB(),
        )

        detail = asyncio.run(
            _async_get_conversation("conv-waiting", run_sync=None)
        )

        assert detail is not None
        assert detail.handoff_id == "handoff-waiting"

    def test_returns_detail(self, client, monkeypatch):
        """Existing conversation → 200 with messages（admin 免归属限制）。"""
        monkeypatch.setattr(
            "backend.memory.database.AsyncSessionLocal",
            lambda: _conv_row_stub(),
        )
        detail = cs_admin.ConversationDetail(
            conversation_id="conv-001",
            user_id="user-1",
            conversation_status="active",
            handling_mode="ai",
            priority="normal",
            channel="web",
            trace_count=1,
            created_at="2026-09-04T09:00:00+00:00",
            messages=[
                cs_admin.MessageDTO(
                    message_id="msg-1",
                    sender_type="user",
                    content="你好",
                    created_at="2026-09-04T09:00:00+00:00",
                ),
            ],
        )

        async def fake_get(conv_id, run_sync):
            return detail

        monkeypatch.setattr(cs_admin, "_async_get_conversation", fake_get)
        resp = client.get("/cs/conversations/conv-001")
        assert resp.status_code == 200
        data = resp.json()
        assert data["conversation_id"] == "conv-001"
        assert len(data["messages"]) == 1
        assert data["messages"][0]["content"] == "你好"

    def test_not_found_returns_404(self, client, monkeypatch):
        """Missing conversation → 404（归属校验阶段即判 404，不泄露存在性）。"""
        class _Result:
            def first(self):
                return None

        class _DB:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def execute(self, _q):
                return _Result()

        monkeypatch.setattr("backend.memory.database.AsyncSessionLocal", lambda: _DB())
        resp = client.get("/cs/conversations/nonexistent")
        assert resp.status_code == 404

    def test_db_error_returns_503(self, client, monkeypatch):
        """DB failure → 503（归属校验阶段即 503）。"""
        class _BrokenDB:
            async def __aenter__(self):
                raise RuntimeError("connection refused")

            async def __aexit__(self, *args):
                return False

        monkeypatch.setattr(
            "backend.memory.database.AsyncSessionLocal", lambda: _BrokenDB()
        )
        resp = client.get("/cs/conversations/conv-001")
        assert resp.status_code == 503


class TestGetConversationTraces:

    def test_returns_traces(self, client, monkeypatch):
        """Traces endpoint resolves trace_ids and returns DTOs."""
        monkeypatch.setattr(
            "backend.memory.database.AsyncSessionLocal",
            lambda: _conv_row_stub(),
        )

        async def fake_trace_ids(conv_id, run_sync):
            return ["trace-1", "trace-2"]

        monkeypatch.setattr(cs_admin, "_async_get_trace_ids", fake_trace_ids)

        fake_store = {
            "trace-1": {"id": "trace-1", "question": "q1", "duration_ms": 100},
            "trace-2": {"id": "trace-2", "question": "q2", "duration_ms": 200},
            "trace-action": {
                "id": "trace-action",
                "workflow_name": "customer_service_action",
                "duration_ms": 40,
            },
        }

        class MockStore:
            def get(self, tid):
                return fake_store.get(tid)

            def list_ids_by_session_id(self, _session_id):
                return ["trace-action"]

        monkeypatch.setattr(
            "backend.observability.trace_store.get_trace_store",
            lambda: MockStore(),
        )

        resp = client.get("/cs/conversations/conv-001/traces")
        assert resp.status_code == 200
        data = resp.json()
        assert data["conversation_id"] == "conv-001"
        assert len(data["traces"]) == 3

    def test_missing_trace_skipped(self, client, monkeypatch):
        """If trace_store.get returns None, that trace is skipped."""
        monkeypatch.setattr(
            "backend.memory.database.AsyncSessionLocal",
            lambda: _conv_row_stub(),
        )

        async def fake_trace_ids(conv_id, run_sync):
            return ["trace-1", "trace-missing"]

        monkeypatch.setattr(cs_admin, "_async_get_trace_ids", fake_trace_ids)

        class MockStore:
            def get(self, tid):
                if tid == "trace-1":
                    return {"id": "trace-1", "question": "q1", "duration_ms": 100}
                return None

            def list_ids_by_session_id(self, _session_id):
                return []

        monkeypatch.setattr(
            "backend.observability.trace_store.get_trace_store",
            lambda: MockStore(),
        )

        resp = client.get("/cs/conversations/conv-001/traces")
        assert resp.status_code == 200
        assert len(resp.json()["traces"]) == 1

    def test_db_error_returns_503(self, client, monkeypatch):
        """DB failure during trace_id lookup → 503."""
        class _BrokenDB:
            async def __aenter__(self):
                raise RuntimeError("connection refused")

            async def __aexit__(self, *args):
                return False

        monkeypatch.setattr(
            "backend.memory.database.AsyncSessionLocal", lambda: _BrokenDB()
        )
        resp = client.get("/cs/conversations/conv-001/traces")
        assert resp.status_code == 503


class TestMyRefundRequests:
    def test_default_tenant_queries_scoped_by_authenticated_user(
        self, confirm_client, monkeypatch,
    ):
        """default 是注册账号的正式租户值（auth.users 全部真实用户均在
        default，2026-11-03 实测）：已认证的 default 用户按 user_id +
        tenant_id 过滤正常查询，仅空租户仍 403。"""
        from backend.app.api.identity import Identity

        received = {}

        class _CaseService:
            async def async_list_refund_requests(self, **kwargs):
                received.update(kwargs)
                return []

        monkeypatch.setattr(
            "backend.customer_service.case.service.get_case_service",
            lambda: _CaseService(),
        )
        monkeypatch.setattr(
            "backend.app.api.identity.resolve_identity",
            lambda _req: Identity(
                user_id="customer-9", user_name="customer-9", auth_type="jwt",
                source="header", roles=(), tenant_id="default",
            ),
        )
        # 钉住 sandbox 双开关：本用例桩掉 case service，不能被本机 .env 的
        # http 双开关劫持到真实 business-service（同 test_list_uses_… 口径）。
        monkeypatch.setattr(
            "backend.config.customer_service.CS_REFUND_REQUEST_MODE",
            "sandbox", raising=False,
        )
        monkeypatch.setattr(
            "backend.config.customer_service.CS_BUSINESS_GATEWAY_MODE",
            "sandbox", raising=False,
        )

        response = confirm_client.get("/cs/refund-requests")

        assert response.status_code == 200
        assert received == {
            "user_id": "customer-9", "tenant_id": "default", "limit": 20,
        }

    def test_missing_tenant_is_rejected_without_reading_case_data(
        self, confirm_client, monkeypatch,
    ):
        service = type("CaseService", (), {
            "async_list_refund_requests": staticmethod(
                lambda **_kwargs: pytest.fail("不可查询缺失租户的申请"),
            ),
        })()
        monkeypatch.setattr(
            "backend.customer_service.case.service.get_case_service",
            lambda: service,
        )
        from backend.app.api.identity import Identity

        monkeypatch.setattr(
            "backend.app.api.identity.resolve_identity",
            lambda _req: Identity(
                user_id="customer-1", user_name="customer-1", auth_type="jwt",
                source="header", roles=(), tenant_id="",
            ),
        )

        response = confirm_client.get("/cs/refund-requests")

        assert response.status_code == 403
        assert "有效租户" in response.json()["detail"]

    def test_list_uses_authenticated_user_and_tenant_scope(
        self, confirm_client, monkeypatch,
    ):
        from backend.app.api.identity import Identity

        monkeypatch.setattr(
            "backend.app.api.identity.resolve_identity",
            lambda _req: Identity(
                user_id="customer-1", user_name="customer-1", auth_type="jwt",
                source="header", roles=(), tenant_id="tenant-1",
            ),
        )
        # 钉住审核模式：本用例桩掉 case service（sandbox 路径），不能被本机
        # .env 的 http 双开关劫持到真实 business-service（宿主进程不可达其
        # 容器网络主机名，连接失败被映射 502 → 503，且 CI 无 .env 本就 sandbox）。
        monkeypatch.setattr(
            "backend.config.customer_service.CS_REFUND_REQUEST_MODE",
            "sandbox", raising=False,
        )
        monkeypatch.setattr(
            "backend.config.customer_service.CS_BUSINESS_GATEWAY_MODE",
            "sandbox", raising=False,
        )
        received = {}

        class _CaseService:
            async def async_list_refund_requests(self, **kwargs):
                received.update(kwargs)
                return [{
                    "request_id": "request-1", "status": "pending_review",
                    "order_display": "订单尾号 ****1234", "amount": "49.95",
                }]

        monkeypatch.setattr(
            "backend.customer_service.case.service.get_case_service",
            _CaseService,
        )

        response = confirm_client.get("/cs/refund-requests?limit=7")

        assert response.status_code == 200
        assert response.json()["total"] == 1
        assert received == {
            "user_id": "customer-1", "tenant_id": "tenant-1", "limit": 7,
        }


class TestMyRefundDraftUpdate:
    @staticmethod
    def _prepare_route(monkeypatch, proposal_amount="49.95"):
        from backend.app.api.identity import Identity

        monkeypatch.setattr(
            "backend.app.api.identity.resolve_identity",
            lambda _req: Identity(
                user_id="customer-1", user_name="customer-1", auth_type="jwt",
                source="header", roles=(), tenant_id="tenant-1",
            ),
        )
        async def ensure_my_conversation(*_args):
            return None

        monkeypatch.setattr(cs_admin, "_ensure_my_conversation", ensure_my_conversation)
        monkeypatch.setattr(
            "backend.config.customer_service.CS_REFUND_REQUEST_MODE", "sandbox",
        )
        monkeypatch.setattr(
            "backend.config.customer_service.CS_BUSINESS_GATEWAY_MODE", "sandbox",
        )
        monkeypatch.setattr(
            "backend.customer_service.handoff.lifecycle.load_active_handoff_sync",
            lambda *_a, **_kw: None,
        )
        pending = {
            "action_id": "d2c8f8bb-5a87-4e3c-98c4-2dcb3a8f2a11",
            "proposal_id": "d2c8f8bb-5a87-4e3c-98c4-2dcb3a8f2a11",
            "version": 4,
            "tenant_id": "tenant-1",
            "action_type": "refund_request",
            "target_type": "order",
            "target_id": "trusted-order-42",
            "before_state": {
                "order_id": "trusted-order-42", "status": "paid",
                "amount": "49.95", "policy_version": "refund-v1",
            },
            "after_state": {"status": "refund_requested", "reason": "旧原因"},
            "created_at": "2026-10-15T00:00:00+00:00",
            "expires_at": "2099-10-15T00:00:00+00:00",
        }
        store = type("ConfirmationStore", (), {
            "load_authoritative": lambda _self, *_a: pending,
            "update_pending_if_version": MagicMock(return_value=True),
        })()
        monkeypatch.setattr(
            "backend.customer_service.confirmation_store.get_confirmation_store",
            lambda: store,
        )
        captured = {}

        def build(user_id, order_id, reason):
            captured.update(user_id=user_id, order_id=order_id, reason=reason)
            from backend.customer_service.action import ActionProposal
            from backend.customer_service.risk import RiskLevel

            return ActionProposal(
                action_type="refund_request",
                target_type="order",
                target_id=order_id,
                risk_level=RiskLevel.HIGH,
                proposal_text=f"退款原因：{reason}",
                before_state={
                    "order_id": order_id, "status": "paid",
                    "amount": proposal_amount, "policy_version": "refund-v1",
                },
                after_state={"status": "refund_requested", "reason": reason},
            )

        refund_service = type("RefundService", (), {
            "build_refund_proposal": staticmethod(build),
        })()
        monkeypatch.setattr(
            "backend.customer_service.service.refund_service.get_refund_service",
            lambda: refund_service,
        )
        return pending, store, captured

    def test_reason_only_edit_rebuilds_from_server_order_and_increments_cas(
        self, confirm_client, monkeypatch,
    ):
        pending, store, captured = self._prepare_route(monkeypatch)

        response = confirm_client.patch(
            "/cs/conversations/my/conv-1/refund-draft",
            json={
                "proposal_id": pending["proposal_id"],
                "expected_version": 4,
                "reason": "包装破损",
                "order_id": "attacker-chosen-order",
                "amount": "0.01",
            },
        )

        assert response.status_code == 200
        assert captured == {
            "user_id": "customer-1",
            "order_id": "trusted-order-42",
            "reason": "包装破损",
        }
        updated = store.update_pending_if_version.call_args.args[2]
        assert updated["action_id"] == pending["action_id"]
        assert updated["version"] == 5
        assert updated["target_id"] == "trusted-order-42"
        assert updated["before_state"]["amount"] == "49.95"
        assert updated["expires_at"] == pending["expires_at"]

    def test_reason_only_edit_rejects_changed_amount(self, confirm_client, monkeypatch):
        pending, store, _captured = self._prepare_route(
            monkeypatch, proposal_amount="59.95",
        )

        response = confirm_client.patch(
            "/cs/conversations/my/conv-1/refund-draft",
            json={
                "proposal_id": pending["proposal_id"],
                "expected_version": 4,
                "reason": "包装破损",
            },
        )

        assert response.status_code == 409
        store.update_pending_if_version.assert_not_called()

    def test_stale_confirmation_version_cannot_edit_reason(self, confirm_client, monkeypatch):
        pending, store, _captured = self._prepare_route(monkeypatch)

        response = confirm_client.patch(
            "/cs/conversations/my/conv-1/refund-draft",
            json={
                "proposal_id": pending["proposal_id"],
                "expected_version": 3,
                "reason": "包装破损",
            },
        )

        assert response.status_code == 409
        store.update_pending_if_version.assert_not_called()


class TestMyConversations:
    """GET /cs/conversations/my — 用户侧恢复历史（按登录身份过滤）。"""

    @staticmethod
    def _fake_identity(user_id):
        from backend.app.api.identity import Identity

        return Identity(
            user_id=user_id,
            auth_type="jwt" if user_id else "guest",
            source="header" if user_id else "guest",
            tenant_id="default",
        )

    def test_guest_returns_401(self, client, monkeypatch):
        """未认证（guest）一律 401，不触发 DB。"""
        monkeypatch.setattr(
            "backend.app.api.identity.resolve_identity",
            lambda req: self._fake_identity(""),
        )
        resp = client.get("/cs/conversations/my")
        assert resp.status_code == 401

    def test_returns_own_items(self, client, monkeypatch):
        """认证用户 → 返回自己的会话（含消息），user_id/limit 透传 helper。"""
        captured = {}

        async def fake_my(*, user_id, tenant_id, limit):
            captured["user_id"] = user_id
            captured["tenant_id"] = tenant_id
            captured["limit"] = limit
            return cs_admin.MyConversationsResponse(items=[
                cs_admin.MyConversationItem(
                    conversation_id="conv-9",
                    summary="转人工",
                    conversation_status="open",
                    handling_mode="human",
                    created_at="2026-09-17T05:00:00+00:00",
                    last_activity_at="2026-09-17T05:30:00+00:00",
                    messages=[
                        cs_admin.MyConversationMessage(
                            message_id="m1", sender_type="user",
                            content="我想转接人工客服",
                            created_at="2026-09-17T05:00:00+00:00",
                        ),
                        cs_admin.MyConversationMessage(
                            message_id="m2", sender_type="human_agent",
                            content="您好，我是人工坐席",
                            created_at="2026-09-17T05:30:00+00:00",
                        ),
                    ],
                ),
            ])

        monkeypatch.setattr(cs_admin, "_async_my_conversations", fake_my)
        monkeypatch.setattr(
            "backend.app.api.identity.resolve_identity",
            lambda req: self._fake_identity("9"),
        )
        resp = client.get("/cs/conversations/my?limit=5")
        assert resp.status_code == 200
        assert captured == {"user_id": "9", "tenant_id": "default", "limit": 5}
        items = resp.json()["items"]
        assert len(items) == 1
        assert items[0]["conversation_id"] == "conv-9"
        assert items[0]["messages"][1]["sender_type"] == "human_agent"

    def test_db_error_returns_503(self, client, monkeypatch):
        """DB 故障 → 503（与其它读端点语义一致）。"""
        async def fake_my(**kwargs):
            raise RuntimeError("connection refused")

        monkeypatch.setattr(cs_admin, "_async_my_conversations", fake_my)
        monkeypatch.setattr(
            "backend.app.api.identity.resolve_identity",
            lambda req: self._fake_identity("9"),
        )
        resp = client.get("/cs/conversations/my")
        assert resp.status_code == 503


class TestResponseModels:

    def test_message_dto_defaults(self):
        """MessageDTO has sensible defaults."""
        msg = cs_admin.MessageDTO(
            message_id="m1", sender_type="user", content="hi", created_at="2026-09-04T10:00:00",
        )
        assert msg.content_type == "text"
        assert msg.intent_domain is None
        assert msg.trace_id is None

    def test_conversation_summary_defaults(self):
        """ConversationSummary has sensible defaults."""
        s = cs_admin.ConversationSummary(
            conversation_id="c1", user_id="u1",
            conversation_status="active", handling_mode="ai",
            priority="normal", created_at="2026-09-04T10:00:00",
        )
        assert s.message_count == 0
        assert s.trace_count == 0
        assert s.last_trace_id is None
        assert s.summary is None

    def test_paginated_model(self):
        """PaginatedConversations serializes correctly."""
        p = cs_admin.PaginatedConversations(items=[], total=0, has_more=False)
        d = p.model_dump()
        assert d == {"items": [], "total": 0, "has_more": False}


class TestReplayConversationEvents:

    def test_replays_events_after_cursor_in_order(self, client, monkeypatch):
        """断线补发透传游标，并保持 seq 升序与 event_id。"""
        class _Result:
            def first(self):
                from types import SimpleNamespace

                return SimpleNamespace(
                    user_id="user-1", tenant_id="default",
                    assigned_agent_id=None,
                )

            def scalar_one_or_none(self):
                return "user-1"

        class _DB:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def execute(self, _query):
                return _Result()

        calls = []

        class _Repo:
            def __init__(self, _db):
                pass

            async def replay(self, conversation_id, after_seq, limit, tenant_id=None):
                calls.append((conversation_id, after_seq, limit, tenant_id))
                return [
                    {
                        "seq": 4,
                        "event_id": "event-4",
                        "type": "message.created",
                        "payload": {"message_id": "msg-4"},
                        "ts": "2026-09-19T14:00:04+00:00",
                    },
                    {
                        "seq": 5,
                        "event_id": "event-5",
                        "type": "conversation.claimed",
                        "payload": {"conversation_id": "conv-1"},
                        "ts": "2026-09-19T14:00:05+00:00",
                    },
                ]

        monkeypatch.setattr(
            "backend.memory.database.AsyncSessionLocal", lambda: _DB()
        )
        monkeypatch.setattr(
            "backend.customer_service.repository.event_repo.EventRepository",
            _Repo,
        )

        resp = client.get(
            "/cs/conversations/conv-1/events?after_seq=3&limit=2",
            headers={"X-Auth-Type": "api-key"},
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["conversation_id"] == "conv-1"
        assert data["after_seq"] == 3
        assert [event["seq"] for event in data["events"]] == [4, 5]
        assert [event["event_id"] for event in data["events"]] == [
            "event-4", "event-5",
        ]
        assert calls == [("conv-1", 3, 2, "default")]


class TestMyMessages:
    """GET /cs/conversations/my/{id}/messages — P3.4 用户侧端点拆分。

    与坐席端差异：登录态强制（401 拒 guest）+ 本人会话精确匹配（403 他人）。
    """

    @staticmethod
    def _identity(user_id):
        from backend.app.api.identity import Identity

        return Identity(
            user_id=user_id,
            auth_type="jwt" if user_id else "guest",
            source="header" if user_id else "guest",
        )

    @staticmethod
    def _patch_db(monkeypatch, owner_user_id):
        """桩掉归属查询：_ensure_my_conversation 读 (user_id, tenant_id) 行。"""
        from types import SimpleNamespace

        class _Result:
            def first(self):
                return SimpleNamespace(
                    user_id=owner_user_id, tenant_id="default",
                )

        class _FakeDB:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def execute(self, q):
                return _Result()

        monkeypatch.setattr(
            "backend.memory.database.AsyncSessionLocal", lambda: _FakeDB()
        )

    def test_guest_401(self, client, monkeypatch):
        """未认证一律 401，不触 DB。"""
        monkeypatch.setattr(
            "backend.app.api.identity.resolve_identity",
            lambda req: self._identity(""),
        )
        resp = client.get("/cs/conversations/my/conv-1/messages")
        assert resp.status_code == 401

    def test_other_users_conversation_403(self, client, monkeypatch):
        """登录用户只能拉自己的会话（owner 不匹配 → 403）。"""
        monkeypatch.setattr(
            "backend.app.api.identity.resolve_identity",
            lambda req: self._identity("user-A"),
        )
        self._patch_db(monkeypatch, owner_user_id="user-B")
        resp = client.get("/cs/conversations/my/conv-1/messages")
        assert resp.status_code == 403

    def test_own_conversation_returns_messages(self, client, monkeypatch):
        """本人会话 → 透传 _async_messages_since（since_id/limit）。"""
        captured = {}

        async def fake_since(conversation_id, since_id, limit, run_sync):
            captured.update(
                conversation_id=conversation_id, since_id=since_id, limit=limit
            )
            return cs_admin.HandoffMessagesResponse(
                conversation_id=conversation_id,
                handoff_state="none",
                last_id=3,
                messages=[],
            )

        monkeypatch.setattr(
            "backend.app.api.identity.resolve_identity",
            lambda req: self._identity("user-A"),
        )
        self._patch_db(monkeypatch, owner_user_id="user-A")
        monkeypatch.setattr(cs_admin, "_async_messages_since", fake_since)

        resp = client.get("/cs/conversations/my/conv-1/messages?since_id=3&limit=50")
        assert resp.status_code == 200
        assert captured == {
            "conversation_id": "conv-1", "since_id": 3, "limit": 50,
        }

    def test_ownership_check_db_error_503(self, client, monkeypatch):
        """归属查询 DB 故障 → 503。"""
        monkeypatch.setattr(
            "backend.app.api.identity.resolve_identity",
            lambda req: self._identity("user-A"),
        )

        class _BrokenDB:
            async def __aenter__(self):
                raise RuntimeError("connection refused")

            async def __aexit__(self, *args):
                return False

        monkeypatch.setattr(
            "backend.memory.database.AsyncSessionLocal", lambda: _BrokenDB()
        )
        resp = client.get("/cs/conversations/my/conv-1/messages")
        assert resp.status_code == 503


class TestTyping:
    """双向「输入中」指示端点（2026-09-18）。

    - POST /{id}/typing        坐席上行（api-key 通道，同 /agent-messages）
    - POST /my/{id}/typing     用户上行（登录强制 + 归属校验，同 /my/messages）
    - GET  /my/{id}/messages   响应携带 agent_typing 瞬态字段
    """

    @staticmethod
    def _identity(user_id):
        from backend.app.api.identity import Identity

        return Identity(
            user_id=user_id,
            auth_type="jwt" if user_id else "guest",
            source="header" if user_id else "guest",
        )

    @staticmethod
    def _patch_db(monkeypatch, owner_user_id):
        from types import SimpleNamespace

        class _Result:
            def first(self):
                return SimpleNamespace(
                    user_id=owner_user_id, tenant_id="default",
                )

        class _FakeDB:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def execute(self, q):
                return _Result()

        monkeypatch.setattr(
            "backend.memory.database.AsyncSessionLocal", lambda: _FakeDB()
        )

    def test_agent_typing_ok(self, client, monkeypatch):
        """坐席上行：200 + set_typing('agent', cid) 被调用。"""
        captured = []

        def fake_set(side, cid):
            captured.append((side, cid))

        monkeypatch.setattr(
            "backend.customer_service.typing_state.set_typing", fake_set
        )
        resp = client.post(
            "/cs/conversations/conv-1/typing",
            json={"agent_id": "agent-01"},
            headers={"X-Auth-Type": "api-key"},
        )
        assert resp.status_code == 200
        assert resp.json() == {"conversation_id": "conv-1", "ok": True}
        assert captured == [("agent", "conv-1")]

    def test_user_typing_guest_401(self, client, monkeypatch):
        """用户上行：未认证 401，不触 DB。"""
        monkeypatch.setattr(
            "backend.app.api.identity.resolve_identity",
            lambda req: self._identity(""),
        )
        resp = client.post("/cs/conversations/my/conv-1/typing")
        assert resp.status_code == 401

    def test_user_typing_other_users_conversation_403(self, client, monkeypatch):
        """用户上行：他人会话 403（归属校验复用 _ensure_my_conversation）。"""
        monkeypatch.setattr(
            "backend.app.api.identity.resolve_identity",
            lambda req: self._identity("user-A"),
        )
        self._patch_db(monkeypatch, owner_user_id="user-B")
        resp = client.post("/cs/conversations/my/conv-1/typing")
        assert resp.status_code == 403

    def test_user_typing_ok_and_broadcasts_transient_event(
        self, client, monkeypatch
    ):
        """用户上行：200 + set_typing('user') + user.typing 瞬态事件
        （persist=False：typing 不落库不占 seq）。"""
        captured = []
        published = []

        monkeypatch.setattr(
            "backend.app.api.identity.resolve_identity",
            lambda req: self._identity("user-A"),
        )
        self._patch_db(monkeypatch, owner_user_id="user-A")
        monkeypatch.setattr(
            "backend.customer_service.typing_state.set_typing",
            lambda side, cid: captured.append((side, cid)),
        )

        class _FakeHub:
            def publish(self, event_type, **payload):
                published.append((event_type, payload))

        monkeypatch.setattr(
            "backend.customer_service.realtime.get_agent_hub", lambda: _FakeHub()
        )

        resp = client.post("/cs/conversations/my/conv-1/typing")
        assert resp.status_code == 200
        assert captured == [("user", "conv-1")]
        assert len(published) == 1
        event_type, payload = published[0]
        assert event_type == "user.typing"
        assert payload["conversation_id"] == "conv-1"
        assert payload["persist"] is False

    def test_my_messages_carries_agent_typing(self, client, monkeypatch):
        """/my/messages 响应带 agent_typing（读 typing 瞬态状态）。"""
        monkeypatch.setattr(
            "backend.app.api.identity.resolve_identity",
            lambda req: self._identity("user-A"),
        )
        self._patch_db(monkeypatch, owner_user_id="user-A")

        async def fake_since(conversation_id, since_id, limit, run_sync):
            return cs_admin.HandoffMessagesResponse(
                conversation_id=conversation_id,
                handoff_state="human_active",
                last_id=3,
                messages=[],
            )

        monkeypatch.setattr(cs_admin, "_async_messages_since", fake_since)
        monkeypatch.setattr(
            "backend.customer_service.typing_state.is_typing",
            lambda side, cid: side == "agent" and cid == "conv-1",
        )

        resp = client.get("/cs/conversations/my/conv-1/messages")
        assert resp.status_code == 200
        assert resp.json()["agent_typing"] is True


class TestMessagesSinceHandoffState:
    """D11（2026-11-23 P0）：_async_messages_since 的 handoff_state 口径。

    此前查询过滤 closed 行 → 关单后恒返回 "none"，用户端「人工服务已结束」
    灰横幅/满意度卡的 closed 分支不可达（实时与回放两侧同时失效）。
    修复后取最新一条 handoff：closed 是真实历史终态；从无人工会话仍为 none
    （维持 2026-09-17 修复：新会话不误显示已结束）。
    """

    @staticmethod
    def _patch_db(monkeypatch, handoff_state):
        """桩掉 AsyncSessionLocal：按序返回 handoff 行/消息/排队计数。"""
        from datetime import datetime, timezone
        from types import SimpleNamespace

        handoff_row = None
        if handoff_state:
            handoff_row = SimpleNamespace(
                handoff_id="hd-1",
                handoff_state=handoff_state,
                total_deadline_at=None,
                # 排队计数 SQL 以 created_at 作绑定参数，None 会让
                # SQLAlchemy 在构造比较表达式时直接抛 ArgumentError
                created_at=datetime(2026, 11, 23, tzinfo=timezone.utc),
                tenant_id="default",
            )

        class _Result:
            def __init__(self, value):
                self._value = value

            def scalar_one_or_none(self):
                return self._value

            def scalar(self):
                return self._value if isinstance(self._value, int) else 0

            def scalars(self):
                return self

            def all(self):
                return self._value if isinstance(self._value, list) else []

        class _FakeDB:
            def __init__(self):
                self._calls = 0

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def execute(self, _q):
                self._calls += 1
                if self._calls == 1:
                    return _Result(handoff_row)
                return _Result([])

        monkeypatch.setattr(
            "backend.memory.database.AsyncSessionLocal", lambda: _FakeDB()
        )

    async def test_closed_handoff_returns_closed(self, monkeypatch):
        """曾转人工且已关单 → closed（支撑前端结束态横幅+满意度卡）。"""
        self._patch_db(monkeypatch, handoff_state="closed")
        result = await cs_admin._async_messages_since("conv-1", 0, 100, None)
        assert result.handoff_state == "closed"
        # closed 不携带倒计时/排队位（只属于进行中的转人工）
        assert result.handoff_meta is None

    async def test_no_handoff_returns_none(self, monkeypatch):
        """从无人工记录的新会话 → none（2026-09-17 修复不回归）。"""
        self._patch_db(monkeypatch, handoff_state=None)
        result = await cs_admin._async_messages_since("conv-1", 0, 100, None)
        assert result.handoff_state == "none"
        assert result.handoff_meta is None

    async def test_waiting_human_keeps_meta(self, monkeypatch):
        """进行中转人工 → 现行为保持（状态+倒计时元信息）。"""
        self._patch_db(monkeypatch, handoff_state="waiting_human")
        result = await cs_admin._async_messages_since("conv-1", 0, 100, None)
        assert result.handoff_state == "waiting_human"
        assert result.handoff_meta is not None
        assert result.handoff_meta.handoff_state == "waiting_human"


class TestD13EnsureConversationAccess:
    """D13：会话管理详情面板鉴权验证（支持主管/坐席在同租户下查看详情，跨租户与普通用户越权拦截）。"""

    @pytest.mark.asyncio
    async def test_supervisor_same_tenant_allowed(self, monkeypatch):
        from unittest.mock import MagicMock
        from backend.app.api.identity import Identity

        ident = Identity(
            user_id="sup_1",
            auth_type="jwt",
            roles=("supervisor",),
            tenant_id="tenant_a",
        )
        monkeypatch.setattr("backend.app.api.identity.resolve_identity", lambda req: ident)
        # 不应抛出异常
        await cs_admin._ensure_conversation_access(
            MagicMock(), conv_user_id="user_99", conv_tenant_id="tenant_a"
        )

    @pytest.mark.asyncio
    async def test_agent_same_tenant_allowed(self, monkeypatch):
        from unittest.mock import AsyncMock, MagicMock
        from backend.app.api.identity import Identity

        ident = Identity(
            user_id="agent_1",
            auth_type="jwt",
            roles=("agent",),
            tenant_id="tenant_a",
        )
        monkeypatch.setattr("backend.app.api.identity.resolve_identity", lambda req: ident)
        monkeypatch.setattr(cs_admin, "_lookup_bound_agent_id", AsyncMock(return_value="agent_row_1"))
        await cs_admin._ensure_conversation_access(
            MagicMock(), conv_user_id="user_99", conv_tenant_id="tenant_a"
        )

    @pytest.mark.asyncio
    async def test_cross_tenant_forbidden(self, monkeypatch):
        from unittest.mock import MagicMock
        from fastapi import HTTPException
        from backend.app.api.identity import Identity

        ident = Identity(
            user_id="sup_1",
            auth_type="jwt",
            roles=("supervisor",),
            tenant_id="tenant_b",
        )
        monkeypatch.setattr("backend.app.api.identity.resolve_identity", lambda req: ident)
        with pytest.raises(HTTPException) as exc_info:
            await cs_admin._ensure_conversation_access(
                MagicMock(), conv_user_id="user_99", conv_tenant_id="tenant_a"
            )
        assert exc_info.value.status_code == 403

    @pytest.mark.asyncio
    async def test_normal_user_other_conversation_forbidden(self, monkeypatch):
        from unittest.mock import MagicMock
        from fastapi import HTTPException
        from backend.app.api.identity import Identity

        ident = Identity(
            user_id="user_1",
            auth_type="jwt",
            roles=("viewer",),
            tenant_id="tenant_a",
        )
        monkeypatch.setattr("backend.app.api.identity.resolve_identity", lambda req: ident)
        with pytest.raises(HTTPException) as exc_info:
            await cs_admin._ensure_conversation_access(
                MagicMock(), conv_user_id="user_2", conv_tenant_id="tenant_a"
            )
        assert exc_info.value.status_code == 403
