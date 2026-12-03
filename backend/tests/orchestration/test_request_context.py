"""tests/orchestration/test_request_context.py — RequestContext 上下文契约测试

覆盖:
1. dataclass 形态 bind():user_id 透传到工具层 ContextVar 与日志上下文;
   身份借读注入 RAG 运行态（orchestration → RAG 唯一转换点）
2. checkpoint_safe():剔除 trace/sink,保留纯字段
3. dict 还原:get_context_from_state 兼容 checkpointer 安全形态,
   还原后 bind_sink=False(bind 不覆盖当前线程 sink)
"""
import pytest

from backend.orchestration.request_context import (
    RequestContext,
    get_context_from_state,
)


class TestDataclassContext:
    def test_bind_propagates_user_id(self):
        from backend.tools import session as tool_session
        from backend.shared import logger as log_module

        ctx = RequestContext(session_id="s1", user_id="u9", kb_id="k1")
        token = tool_session._current_user_id.set("")  # 隔离其他测试残留
        try:
            ctx.bind()
            assert tool_session.get_tool_user_id() == "u9"
            assert log_module._user_id_ctx.get() == "u9"
        finally:
            tool_session._current_user_id.reset(token)

    def test_bind_propagates_tenant_id(self):
        from backend.tools import session as tool_session

        ctx = RequestContext(session_id="s1", user_id="u9", tenant_id="tenant-9")
        token = tool_session._current_tenant_id.set("")
        try:
            ctx.bind()
            assert tool_session.get_tool_tenant_id() == "tenant-9"
        finally:
            tool_session._current_tenant_id.reset(token)

    def test_bind_propagates_trusted_domain_hint(self):
        from backend.tools import session as tool_session

        ctx = RequestContext(session_id="s1", user_id="u9", domain_hint="travel")
        token = tool_session._current_domain_hint.set("")
        try:
            ctx.bind()
            assert tool_session.get_tool_domain_hint() == "travel"
        finally:
            tool_session._current_domain_hint.reset(token)

    def test_bind_clears_stale_sink(self):
        from backend.infra.llm import proxy

        proxy.set_stream_sink(lambda t: None)
        RequestContext(session_id="s", user_id="u", kb_id="k").bind()
        assert proxy._stream_sink_var.get() is None

    def test_bind_attaches_identity_to_rag_state(self):
        """bind() 把权威实例注入 RAG 运行态（组合借读，非复制）。

        orchestration → RAG 的唯一身份转换点：检索层经
        get_context().identity 读到的必须是 bind 的同一实例。
        """
        from backend.rag.context import get_context

        ctx = RequestContext(session_id="s1", user_id="u1",
                             department="hr", subject_type="employee")
        ctx.bind()
        assert get_context().identity is ctx

    def test_clear_context_resets_borrowed_identity(self):
        """clear_context 重置运行态后，identity 回到全新默认实例，
        不残留上一请求借读的权威实例（防跨请求串味）。"""
        from backend.rag.context import clear_context, get_context

        ctx = RequestContext(department="hr")
        ctx.bind()
        clear_context()
        assert get_context().identity is not ctx
        assert get_context().identity.department == ""


class TestCheckpointSafe:
    def test_checkpoint_safe_strips_objects(self):
        ctx = RequestContext(session_id="s1", user_id="u1", kb_id="k1",
                             trace=object(), stream_sink=lambda t: None)
        safe = ctx.checkpoint_safe()
        # deadline：2026-09-22 Tool 治理新增（None=无 Deadline 的路径，可序列化）
        # roles/data_scope：2026-09-23 SQL 收口 STOP B 新增（规格书 §96
        # 可序列化身份集 user_id/tenant_id/department/roles/data_scope）
        assert safe == {"session_id": "s1", "user_id": "u1",
                        "tenant_id": "",
                        "domain_hint": "",
                        "product_id": "internal",
                        "product_source": "internal_call",
                        "idempotency_key": "",
                        "kb_id": "k1", "department": "",
                        "roles": (), "data_scope": "",
                        "subject_type": "", "permissions": None, "model": "",
                        "deadline": None}
        # 可 JSON 序列化（checkpoint 传输前提）
        import json
        json.dumps(safe, ensure_ascii=False)

    def test_dict_state_round_trip(self):
        ctx = RequestContext(session_id="s1", user_id="u2", kb_id="k2",
                             tenant_id="tenant-2", domain_hint="travel",
                             product_id="agent",
                             product_source="registered_route",
                             idempotency_key="req-2",
                             model="deepseek-chat", trace=object())
        state = {"request_context": ctx.checkpoint_safe()}
        restored = get_context_from_state(state)
        assert isinstance(restored, RequestContext)
        assert restored.session_id == "s1"
        assert restored.user_id == "u2"
        assert restored.tenant_id == "tenant-2"
        assert restored.domain_hint == "travel"
        assert restored.product_id == "agent"
        assert restored.product_source == "registered_route"
        assert restored.idempotency_key == "req-2"
        assert restored.model == "deepseek-chat"
        assert restored.subject_type == ""
        assert restored.trace is None
        assert restored.stream_sink is None
        assert restored.bind_sink is False

    def test_confirmation_id_is_ephemeral_across_checkpoint_restore(self):
        from backend.core.request_context import (
            get_tool_confirmation_id,
            register_tool_confirmation_context,
            release_tool_confirmation_context,
            scoped_tool_confirmation_id,
        )

        ctx = RequestContext(
            user_id="u-confirm", tenant_id="tenant-confirm",
            tool_confirmation_ref="confirmation-context-ref",
        )
        safe = ctx.checkpoint_safe()
        assert safe["tool_confirmation_ref"] == "confirmation-context-ref"
        assert "tool_confirmation_id" not in safe

        restored = get_context_from_state({"request_context": safe})
        register_tool_confirmation_context(
            ctx.tool_confirmation_ref,
            "confirm-once",
            user_id="u-confirm",
            tenant_id="tenant-confirm",
        )
        try:
            with scoped_tool_confirmation_id("stale-value"):
                restored.bind()
                assert get_tool_confirmation_id() == "confirm-once"

            wrong_owner = RequestContext(
                user_id="other-user", tenant_id="tenant-confirm",
                tool_confirmation_ref=ctx.tool_confirmation_ref,
            )
            with scoped_tool_confirmation_id("stale-value"):
                wrong_owner.bind()
                assert get_tool_confirmation_id() == ""
        finally:
            release_tool_confirmation_context(ctx.tool_confirmation_ref)

        with scoped_tool_confirmation_id("stale-value"):
            restored.bind()
            assert get_tool_confirmation_id() == ""

    def test_dict_round_trip_preserves_roles_and_data_scope(self):
        """STOP B：roles/data_scope 随 checkpoint_safe 序列化并可还原
        （SQLSkill 等数据面消费方依赖这两个字段，checkpointer 开启时
        不得在还原路径丢失）。"""
        ctx = RequestContext(session_id="s1", user_id="u3",
                             department="hr", roles=("editor",),
                             data_scope="department")
        state = {"request_context": ctx.checkpoint_safe()}
        restored = get_context_from_state(state)
        assert restored.roles == ("editor",)
        assert restored.data_scope == "department"

    def test_dict_restore_does_not_clear_sink(self):
        """还原形态 bind 不覆盖当前线程已绑定的 sink（防清掉 worker 主上下文）。"""
        from backend.infra.llm import proxy

        state = {"request_context": RequestContext(
            session_id="s", user_id="u", kb_id="k").checkpoint_safe()}
        restored = get_context_from_state(state)
        sentinel = lambda t: None  # noqa: E731
        proxy.set_stream_sink(sentinel)
        try:
            restored.bind()
            assert proxy._stream_sink_var.get() is sentinel
        finally:
            proxy.reset_stream_sink()

    def test_legacy_checkpoint_clears_stale_domain_hint(self):
        """旧 checkpoint 没有域字段时必须清除线程池里的前一请求域。"""
        from backend.core.request_context import _current_domain_hint

        state = {"request_context": {"session_id": "s", "user_id": "u"}}
        restored = get_context_from_state(state)
        token = _current_domain_hint.set("travel")
        try:
            restored.bind()
            assert _current_domain_hint.get() == ""
        finally:
            _current_domain_hint.reset(token)

    def test_dataclass_state_still_supported(self):
        ctx = RequestContext(session_id="s", user_id="u", kb_id="k")
        assert get_context_from_state({"request_context": ctx}) is ctx

    def test_missing_context_returns_none(self):
        assert get_context_from_state({}) is None
        assert get_context_from_state(None) is None
        assert get_context_from_state({"request_context": "garbage"}) is None
