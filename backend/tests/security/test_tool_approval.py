"""tests/security/test_tool_approval.py — 写操作工具审批门测试

覆盖（内存存储路径，不依赖 DB）:
1. auto 模式直接放行
2. required 模式首次调用 → pending 提示 + 建单
3. 同指纹重复调用 → 复用同一审批单（幂等）
4. 批准后重试同指纹 → 放行并标记 executed
5. TTL 过期 → 重新建单
6. 驳回 → 不放行
7. 不同指纹 → 不同审批单
"""
import time

import pytest

from backend.security import tool_approval
from backend.security.tool_approval import (
    STATUS_APPROVED,
    STATUS_EXECUTED,
    STATUS_PENDING,
    STATUS_REJECTED,
    _MemoryApprovalStore,
    ensure_approved,
)


@pytest.fixture()
def memory_store():
    """强制使用全新内存存储（隔离 DB，测试可重复）。"""
    previous_store = tool_approval._store
    previous_degraded = tool_approval._store_degraded
    store = _MemoryApprovalStore()
    tool_approval._store = store
    tool_approval._store_degraded = False
    yield store
    tool_approval._store = previous_store
    tool_approval._store_degraded = previous_degraded


@pytest.fixture()
def clean_store_state():
    """为存储恢复测试隔离全局单例状态。"""
    previous_store = tool_approval._store
    previous_degraded = tool_approval._store_degraded
    tool_approval._store = None
    tool_approval._store_degraded = False
    yield
    tool_approval._store = previous_store
    tool_approval._store_degraded = previous_degraded


@pytest.fixture(autouse=True)
def required_mode(monkeypatch):
    monkeypatch.setattr(tool_approval, "TOOL_APPROVAL_MODE", "required")


@pytest.fixture(autouse=True)
def budget_not_enforced(monkeypatch):
    """审批门测试不依赖 .env 的 LLM_BUDGET_MODE。

    2026-09-20 起写副作用预算门（并行工作）在 enforce 模式下要求可信
    tenant 上下文，单测无网关头会抛 QuotaConfigurationError。预算门是
    独立关注点，这里固定为 monitor 保持本文件只测审批语义。
    """
    import backend.config.llm as llm_config

    monkeypatch.setattr(llm_config, "LLM_BUDGET_MODE", "monitor")


class TestAutoMode:
    def test_auto_mode_allows_without_request(self, monkeypatch, memory_store):
        monkeypatch.setattr(tool_approval, "TOOL_APPROVAL_MODE", "auto")
        result = ensure_approved("send_email", "send", "u1", {"to": "a@b.c"})
        assert result is None
        assert memory_store.list(limit=10) == []


class TestRequiredMode:
    def test_first_call_creates_pending(self, memory_store):
        result = ensure_approved("send_email", "send", "u1", {"to": "a@b.c"})
        assert result is not None
        assert "需要人工审批" in result
        assert "审批单号" in result
        pending = memory_store.list(status=STATUS_PENDING, limit=10)
        assert len(pending) == 1
        assert pending[0]["tool_name"] == "send_email"
        assert pending[0]["user_id"] == "u1"

    def test_same_fingerprint_reuses_request(self, memory_store):
        """同指纹重复触发复用单号（不重复建单）。"""
        r1 = ensure_approved("send_email", "send", "u1", {"to": "a@b.c"})
        r2 = ensure_approved("send_email", "send", "u1", {"to": "a@b.c"})
        assert r1 == r2
        assert len(memory_store.list(status=STATUS_PENDING, limit=10)) == 1

    def test_different_fingerprint_creates_new(self, memory_store):
        ensure_approved("send_email", "send", "u1", {"to": "a@b.c"})
        ensure_approved("send_email", "send", "u1", {"to": "other@b.c"})
        assert len(memory_store.list(status=STATUS_PENDING, limit=10)) == 2

    def test_approve_then_retry_executes(self, memory_store):
        r1 = ensure_approved("data_collection", "write_db", "u1",
                             {"source": "products", "target_table": "stg"})
        rid = r1.split("审批单号: `")[1].split("`")[0]
        rec = tool_approval.decide_request(rid, approve=True, reviewer="boss")
        assert rec["status"] == STATUS_APPROVED

        # 批准后重试同指纹 → 放行
        assert ensure_approved("data_collection", "write_db", "u1",
                               {"source": "products", "target_table": "stg"}) is None
        # 消费后标记 executed
        assert memory_store.list(status=STATUS_EXECUTED, limit=10)[0]["id"] == rid

    def test_rejected_does_not_pass(self, memory_store):
        r1 = ensure_approved("export_csv", "export", "u1", {"question": "q"})
        rid = r1.split("审批单号: `")[1].split("`")[0]
        tool_approval.decide_request(rid, approve=False, reviewer="boss")
        assert memory_store.list(status=STATUS_REJECTED, limit=10)
        result = ensure_approved("export_csv", "export", "u1", {"question": "q"})
        # 驳回后旧单不再生效：再次触发建新单（新 pending），不放行
        assert result is not None
        assert result != r1

    def test_ttl_expiry_creates_new_request(self, memory_store, monkeypatch):
        r1 = ensure_approved("send_email", "send", "u1", {"to": "a@b.c"})
        rid = r1.split("审批单号: `")[1].split("`")[0]
        tool_approval.decide_request(rid, approve=True, reviewer="boss")
        # TTL 缩到 0 → 批准立即过期 → 重新建单
        monkeypatch.setattr(tool_approval, "TOOL_APPROVAL_TTL_SECONDS", 0)
        result = ensure_approved("send_email", "send", "u1", {"to": "a@b.c"})
        assert result is not None

    def test_decide_twice_returns_none(self, memory_store):
        r1 = ensure_approved("send_email", "send", "u1", {"to": "a@b.c"})
        rid = r1.split("审批单号: `")[1].split("`")[0]
        assert tool_approval.decide_request(rid, True, "boss") is not None
        # 已决定的单再次决定 → None
        assert tool_approval.decide_request(rid, False, "boss") is None

    def test_decide_unknown_id(self, memory_store):
        assert tool_approval.decide_request("no-such-id", True, "boss") is None


class TestIdentityBinding:
    """2026-09-21 审查 #3 回归：审批单必须绑定发起身份。

    旧实现指纹 = sha256(tool|action|detail)，不含 user_id/tenant，
    用户 B 可用与用户 A 完全相同的参数消耗 A 的审批单并执行副作用。
    """

    def test_other_user_same_params_cannot_consume(self, memory_store):
        r1 = ensure_approved("send_email", "send", "u1", {"to": "a@b.c"})
        rid = r1.split("审批单号: `")[1].split("`")[0]
        tool_approval.decide_request(rid, approve=True, reviewer="boss")

        # 用户 B 用完全相同的参数 → 不得消耗 A 的审批单，须自己建单
        r2 = ensure_approved("send_email", "send", "u2", {"to": "a@b.c"})
        assert r2 is not None
        assert r2 != r1

        # A 的审批单仍处于 approved（未被 B 消耗）
        recs = memory_store.list(limit=10)
        a_rec = next(r for r in recs if r["id"] == rid)
        assert a_rec["status"] == STATUS_APPROVED

    def test_same_user_retry_still_passes(self, memory_store):
        """身份绑定不破坏正常流程：同一用户批准后重试仍放行。"""
        r1 = ensure_approved("send_email", "send", "u1", {"to": "a@b.c"})
        rid = r1.split("审批单号: `")[1].split("`")[0]
        tool_approval.decide_request(rid, approve=True, reviewer="boss")
        assert ensure_approved("send_email", "send", "u1", {"to": "a@b.c"}) is None

    def test_same_params_different_user_separate_requests(self, memory_store):
        """同参数不同用户 → 不同指纹 → 各自独立审批单。"""
        ensure_approved("send_email", "send", "u1", {"to": "a@b.c"})
        ensure_approved("send_email", "send", "u2", {"to": "a@b.c"})
        pending = memory_store.list(status=STATUS_PENDING, limit=10)
        assert len(pending) == 2
        assert {r["user_id"] for r in pending} == {"u1", "u2"}

    def test_user_confirmation_is_actor_tenant_fingerprint_bound_and_one_time(
        self, memory_store,
    ):
        from backend.core.tool_governance.models import OperationPreview
        from backend.security.tool_approval import (
            confirm_user_request,
            consume_user_confirmation,
            is_user_confirmation_approved,
            prepare_user_confirmation,
        )

        preview = OperationPreview(
            confirmation_id="b26a6251f4664c30a83ff999bf268c33",
            capability="mcp.dynamic.issue_tracker",
            operation="update",
            reason="更新工单",
            target={"ticket": "T-123"},
            impact={"irreversible": False},
            preview={"arguments": {"action": "update", "ticket": "T-123"}},
            args_hash="f" * 64,
            expires_at=time.time() + 60,
            tool_spec_version=3,
        )
        prepared = prepare_user_confirmation(
            preview, user_id="user-a", tenant_id="tenant-a",
        )
        assert prepared.confirmation_id == preview.confirmation_id

        assert confirm_user_request(
            preview.confirmation_id, user_id="user-b", tenant_id="tenant-a",
        ) is None
        assert confirm_user_request(
            preview.confirmation_id, user_id="user-a", tenant_id="tenant-b",
        ) is None
        confirmed = confirm_user_request(
            preview.confirmation_id, user_id="user-a", tenant_id="tenant-a",
        )
        assert confirmed is not None
        assert is_user_confirmation_approved(
            preview.confirmation_id, preview.args_hash,
            user_id="user-a", tenant_id="tenant-a",
        )
        assert not is_user_confirmation_approved(
            preview.confirmation_id, "0" * 64,
            user_id="user-a", tenant_id="tenant-a",
        )
        assert not consume_user_confirmation(
            preview.confirmation_id, preview.args_hash,
            user_id="user-b", tenant_id="tenant-a",
        )
        assert consume_user_confirmation(
            preview.confirmation_id, preview.args_hash,
            user_id="user-a", tenant_id="tenant-a",
        )
        assert not consume_user_confirmation(
            preview.confirmation_id, preview.args_hash,
            user_id="user-a", tenant_id="tenant-a",
        )
        assert memory_store.list(tenant_id="tenant-a") == []

    def test_expired_confirmation_cannot_be_confirmed(self, memory_store):
        from backend.core.tool_governance.models import OperationPreview
        from backend.security.tool_approval import (
            confirm_user_request,
            prepare_user_confirmation,
        )

        preview = OperationPreview(
            confirmation_id="0bb3e95fb48b4a16b4bb0d98f10c5d83",
            capability="mcp.dynamic.issue_tracker",
            operation="delete",
            reason="删除工单",
            target={}, impact={"irreversible": True}, preview={"arguments": {}},
            args_hash="e" * 64, expires_at=time.time() - 1,
            tool_spec_version=3,
        )
        prepare_user_confirmation(
            preview, user_id="user-a", tenant_id="tenant-a",
        )
        assert confirm_user_request(
            preview.confirmation_id, user_id="user-a", tenant_id="tenant-a",
        ) is None

    def test_empty_user_normalized_to_default(self, memory_store):
        """user_id 缺省归一为 default：同参数两次触发复用同一单。"""
        r1 = ensure_approved("send_email", "send", "", {"to": "a@b.c"})
        r2 = ensure_approved("send_email", "send", "", {"to": "a@b.c"})
        assert r1 == r2
        assert len(memory_store.list(status=STATUS_PENDING, limit=10)) == 1

    def test_approval_records_are_tenant_scoped(self, memory_store):
        tenant_a = memory_store.create(
            "send_email", "send", "fp-a", {"to": "a@example.com"},
            "u1", tenant_id="tenant-a",
        )
        tenant_b = memory_store.create(
            "send_email", "send", "fp-b", {"to": "b@example.com"},
            "u2", tenant_id="tenant-b",
        )
        assert [r["id"] for r in memory_store.list(tenant_id="tenant-a")] == [tenant_a["id"]]
        assert memory_store.decide(
            tenant_a["id"], True, "admin", "", tenant_id="tenant-b",
        ) is None
        assert memory_store.decide(
            tenant_a["id"], True, "admin", "", tenant_id="tenant-a",
        )["status"] == STATUS_APPROVED
        assert memory_store.list(tenant_id="tenant-b")[0]["id"] == tenant_b["id"]


@pytest.mark.usefixtures("required_mode")
class TestListToolFilter:
    """list_requests 的 tool 筛选（2026-10-02 邮件通道卡片配套：
    /approvals?tool=email.send 只看邮件发送审批单）"""

    def test_filter_by_tool_name(self, memory_store):
        from backend.security.tool_approval import ensure_approved, list_requests

        ensure_approved("email.send", "send", user_id="u1", detail={"to": "a@x.com"})
        ensure_approved("execute_sql_tool", "update", user_id="u2", detail={"sql": "UPDATE x"})
        ensure_approved("email.send", "send", user_id="u3", detail={"to": "b@x.com"})

        only_email = list_requests(tool="email.send")
        assert len(only_email) == 2
        assert all(r["tool_name"] == "email.send" for r in only_email)
        # 与 status 筛选叠加
        assert list_requests(status="pending", tool="email.send") == only_email
        # 不筛 = 全部
        assert len(list_requests()) == 3

    def test_filter_no_match_returns_empty(self, memory_store):
        from backend.security.tool_approval import ensure_approved, list_requests

        ensure_approved("execute_sql_tool", "update", user_id="u1", detail={"sql": "UPDATE x"})
        assert list_requests(tool="email.send") == []


class TestApprovalStoreRecovery:
    def test_required_durable_store_retries_after_initial_failure(
        self, monkeypatch, clean_store_state,
    ):
        from backend.security.tool_approval import ApprovalStorageUnavailableError

        durable_store = object()
        attempts = 0

        def create_store():
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise RuntimeError("temporary database outage")
            return durable_store

        monkeypatch.setattr(tool_approval, "_PgApprovalStore", create_store)

        with pytest.raises(ApprovalStorageUnavailableError):
            tool_approval.get_store(require_durable=True)
        assert tool_approval.is_degraded()

        assert tool_approval.get_store(require_durable=True) is durable_store
        assert not tool_approval.is_degraded()
        assert attempts == 2

    def test_durable_retry_replaces_memory_fallback_after_recovery(
        self, monkeypatch, clean_store_state,
    ):
        durable_store = object()
        attempts = 0

        def create_store():
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise RuntimeError("temporary database outage")
            return durable_store

        monkeypatch.setattr(tool_approval, "_PgApprovalStore", create_store)

        memory_store = tool_approval.get_store()
        assert isinstance(memory_store, _MemoryApprovalStore)
        assert tool_approval.is_degraded()

        assert tool_approval.get_store(require_durable=True) is durable_store
        assert tool_approval._store is durable_store
        assert not tool_approval.is_degraded()
        assert attempts == 2

    def test_admin_decision_fails_closed_while_store_is_unavailable(
        self, monkeypatch, clean_store_state,
    ):
        from backend.security.tool_approval import ApprovalStorageUnavailableError

        def unavailable_store():
            raise RuntimeError("database unavailable")

        monkeypatch.setattr(tool_approval, "_PgApprovalStore", unavailable_store)
        memory_store = tool_approval.get_store()
        memory_store.create("write_tool", "update", "fp", {}, "user-1")

        with pytest.raises(ApprovalStorageUnavailableError):
            tool_approval.decide_request("memory-only", approve=True)

        assert tool_approval.is_degraded()
        assert memory_store.list(status=STATUS_PENDING)

    def test_runtime_connection_failure_uses_storage_unavailable_error(self):
        from psycopg import OperationalError

        from backend.security.tool_approval import (
            ApprovalStorageUnavailableError,
            _PgApprovalStore,
        )

        class FailingLease:
            def __enter__(self):
                raise OperationalError("database temporarily unavailable")

            def __exit__(self, *_args):
                return False

        class FailingPool:
            def connection(self):
                return FailingLease()

        store = _PgApprovalStore.__new__(_PgApprovalStore)
        store._pool = FailingPool()

        with pytest.raises(ApprovalStorageUnavailableError):
            with store._cursor():
                pytest.fail("unavailable database must not yield a cursor")
