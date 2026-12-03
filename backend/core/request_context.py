"""core/request_context.py — 权威请求上下文（身份字段唯一定义点）

统一上下文重构（2026-09-14）前，请求身份分裂在三套载体：
  - orchestration.request_context.RequestContext（随图状态显式传递）
  - rag.context.RequestContext（contextvars，与上者同名！）
  - tools.session 裸 contextvars
身份字段被迫多处定义（2026-09-14 加 department 时两处 dataclass 各加
一遍 + 写转换管道 + checkpoint 契约测试同步）。重构后：

  - 本模块的 RequestContext 是身份/会话/检索授权字段的唯一定义点；
  - orchestration 经图状态显式传递本类实例（执行链跨多层线程，ContextVar
    不跨线程继承——显式传递是有意设计，见 orchestration.request_context
    模块说明；节点入口 bind_from_state 还原后重新 bind）；
  - bind() 是 orchestration → RAG / tools / proxy 的唯一转换点：除绑定
    tools/proxy/tracer 的 ContextVar 外，把自身注入 RAG contextvars 层
    （rag.context.attach_identity，组合借读非复制）；
  - RAG 运行态（检索过滤/决策中间态）仍在 rag.context.RagRequestState，
    叶子层读取 API 形状不变。

bind 幂等 / stream_sink=None 显式清除陈旧 sink / bind_sink=False 不覆盖
等语义保持不变。
"""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from threading import RLock
from typing import Any, Callable, Iterator


# ── 工具层会话 ContextVar（原 tools.session 定义，收编至此统一由 bind() 写入）──
# 当前会话 ID，由 LangGraph workflow 在每次请求时设置
_current_session_id: ContextVar[str] = ContextVar("session_id", default="multi-agent-default")
# 当前请求用户身份：RequestContext.bind() 时设置，工具层读它做权限校验/审计归属。
# 与 proxy 的 _user_id_var（限流用）分离：工具层不依赖 infra 细节。
_current_user_id: ContextVar[str] = ContextVar("tool_user_id", default="")
# 当前请求租户身份：只接受入口解析后的可信值；空值表示未声明，
# 下游不得将其静默替换成共享租户。
_current_tenant_id: ContextVar[str] = ContextVar("tool_tenant_id", default="")
# 当前请求的可信业务域提示；记忆 Tool 用它过滤 user_domain 记忆，模型参数不可覆盖。
_current_domain_hint: ContextVar[str] = ContextVar("tool_domain_hint", default="")
_current_product_id: ContextVar[str] = ContextVar("product_id", default="internal")
_current_product_source: ContextVar[str] = ContextVar(
    "product_source", default="internal_call"
)
# 客户端幂等键（Idempotency-Key）；未提供时由业务工具从请求体指纹派生。
_current_idempotency_key: ContextVar[str] = ContextVar(
    "tool_idempotency_key", default=""
)
# 用户确认单仅由认证入口写入；模型参数不能直接声明该值。
_current_tool_confirmation_id: ContextVar[str] = ContextVar(
    "tool_confirmation_id", default=""
)
# 图执行的 checkpoint 只保留随机引用，不保存可消费的一次性确认编号。
# 确认编号只在当前进程的在线执行期间通过此表传到 LangGraph 节点线程。
_tool_confirmation_context_lock = RLock()
_active_tool_confirmation_contexts: dict[str, tuple[str, str, str]] = {}
# 当前请求用户部门：检索侧授权（subject_type=employee 时决定可见知识库范围）
_current_department: ContextVar[str] = ContextVar("tool_department", default="")
# 当前请求持有的文档级权限；None 表示可信权限未声明，受限文档拒绝
_current_permissions: ContextVar[tuple[str, ...] | None] = ContextVar(
    "tool_permissions", default=None
)
# 网关验签后的 JWT 角色（图通道随 RequestContext 显式流动；HTTP 依赖用不到；
# Tool/MCP 直调通道经此 ContextVar 传递，授权层推导 permission_codes 用）
_current_roles: ContextVar[tuple[str, ...] | None] = ContextVar(
    "tool_roles", default=None
)
# 当前请求的统一 Tool deadline。Workflow/Skill 的子调用未显式传 deadline 时，
# SafeToolExecutor 从这里继承，避免内部 Provider/Tool 调用越过请求预算。
_current_request_deadline: ContextVar[Any] = ContextVar(
    "request_deadline", default=None
)
# STOP CS-A P0-3：请求级取消信号（threading.Event，由 /chat/abort 的
# stop_event 注入）。ContextVar 载体 = 随 LangGraph copy_context 传播进
# 节点线程与专家线程（THREAD_ISOLATED 亦复制），**不进任何可持久化
# GraphState**——Event 不可序列化，塞进 state 会破坏 checkpoint。
_current_cancel_event: ContextVar[Any] = ContextVar(
    "request_cancel_event", default=None
)


class RequestCancelled(RuntimeError):
    """用户主动中止（/chat/abort）——在取消检查边界抛出。

    stage = 检查点标签（cs_graph_entry / cs_supervisor / cs_expert:<name> /
    cs_reporter / knowledge_rag 等），供 trace.cancel_stage 归因。

    B1-F 语义边界：这是**逻辑取消**——取消检查边界保证不再启动新的下游
    调用，但不等于底层线程或 Provider 调用已停止：已入场的同步调用会自然
    跑完、其结果被丢弃（物理取消传播属后续批次，不在本契约内）。终态出
    口统一为 REQUEST_CANCELLED（SSE 稳定码 / HTTP 499 / trace cancelled）。
    """

    def __init__(self, stage: str = ""):
        super().__init__(f"request cancelled at {stage}" if stage else "request cancelled")
        self.stage = stage


def bind_cancel_event(event: Any) -> None:
    """worker/节点入口绑定当前请求的取消信号（None = 无取消通道）。"""
    _current_cancel_event.set(event)


def is_cancelled() -> bool:
    event = _current_cancel_event.get()
    return event is not None and event.is_set()


def raise_if_cancelled(stage: str) -> None:
    """取消检查边界：已中止 → 抛 RequestCancelled（不启动新的下游调用）。"""
    event = _current_cancel_event.get()
    if event is not None and event.is_set():
        raise RequestCancelled(stage)


def set_session_id(sid: str) -> None:
    _current_session_id.set(sid)


def _get_session_id() -> str:
    return _current_session_id.get()


def get_current_session_id() -> str:
    """当前请求会话 ID（L5 AutoCompact 等需要会话归属的组件读取）。

    无真实请求上下文（测试/后台脚本）返回占位默认值，
    调用方须对 default/multi-agent-default 做守卫。
    """
    return _current_session_id.get()


def set_tool_user_id(user_id: str) -> None:
    _current_user_id.set(user_id or "")


def get_tool_user_id() -> str:
    """当前请求用户 ID；无上下文（MCP 直调/脚本）返回空串。"""
    return _current_user_id.get()


def set_tool_tenant_id(tenant_id: str) -> None:
    _current_tenant_id.set(tenant_id or "")


def get_tool_tenant_id() -> str:
    """当前请求租户 ID；无可信上下文返回空串。"""
    return _current_tenant_id.get()


@contextmanager
def scoped_tool_identity(*, user_id: str, tenant_id: str) -> Iterator[None]:
    """临时绑定评测/后台身份，并在退出时恢复调用线程原有身份。"""
    user_token = _current_user_id.set(user_id or "")
    tenant_token = _current_tenant_id.set(tenant_id or "")
    try:
        yield
    finally:
        _current_tenant_id.reset(tenant_token)
        _current_user_id.reset(user_token)


def set_tool_domain_hint(domain_hint: str) -> None:
    _current_domain_hint.set(domain_hint or "")


def get_tool_domain_hint() -> str:
    """当前可信入口业务域；无上下文时返回空串，由记忆层退回 general。"""
    return _current_domain_hint.get()


def set_product_context(product_id: str, source: str) -> None:
    """绑定由服务端路由确定的产品身份及来源。"""
    _current_product_id.set(product_id or "internal")
    _current_product_source.set(source or "internal_call")


def get_current_product_id() -> str:
    """当前服务端产品身份；没有请求上下文时返回 internal。"""
    return _current_product_id.get()


def get_current_product_source() -> str:
    """当前产品身份的服务端来源类别。"""
    return _current_product_source.get()


@contextmanager
def scoped_product_context(product_id: str) -> Iterator[None]:
    """临时绑定产品身份并在退出时恢复（ADR-0012 第 1 期）。

    供 rag-service 等跨进程入口在请求边界绑定调用方产品（请求体字段经
    服务端校验后传入），使记忆层在独立进程内也能按产品解析命名空间；
    退出精确还原前值，嵌套安全。
    """
    token = _current_product_id.set(product_id or "internal")
    try:
        yield
    finally:
        _current_product_id.reset(token)


def set_tool_idempotency_key(idempotency_key: str) -> None:
    _current_idempotency_key.set(idempotency_key or "")


def get_tool_idempotency_key() -> str:
    """当前请求客户端幂等键；无上下文返回空串。"""
    return _current_idempotency_key.get()


@contextmanager
def scoped_tool_request_controls(
    *, idempotency_key: str = "", confirmation_id: str = "",
) -> Iterator[None]:
    """临时绑定协议请求控制值，并在请求边界恢复此前上下文。

    这些值由客户端提供，不能单独授予执行权限；治理层仍须核对可信身份、
    操作指纹、授权和有效期。
    """
    idempotency_token = _current_idempotency_key.set(idempotency_key or "")
    confirmation_token = _current_tool_confirmation_id.set(
        confirmation_id or "",
    )
    try:
        yield
    finally:
        _current_tool_confirmation_id.reset(confirmation_token)
        _current_idempotency_key.reset(idempotency_token)


def set_tool_confirmation_id(confirmation_id: str) -> None:
    """绑定认证入口传入的用户确认单 ID。"""
    _current_tool_confirmation_id.set(confirmation_id or "")


def get_tool_confirmation_id() -> str:
    """当前请求携带的确认单 ID；未绑定时返回空串。"""
    return _current_tool_confirmation_id.get()


def register_tool_confirmation_context(
    context_ref: str, confirmation_id: str, *, user_id: str, tenant_id: str,
) -> None:
    """登记当前图执行的临时确认编号；不会写入 checkpoint 或数据库。"""
    if not context_ref or not confirmation_id:
        return
    with _tool_confirmation_context_lock:
        _active_tool_confirmation_contexts[context_ref] = (
            confirmation_id, user_id or "", tenant_id or "",
        )


def release_tool_confirmation_context(context_ref: str) -> None:
    """图执行结束后删除临时确认编号。"""
    if not context_ref:
        return
    with _tool_confirmation_context_lock:
        _active_tool_confirmation_contexts.pop(context_ref, None)


def _resolve_tool_confirmation_context(
    context_ref: str, *, user_id: str, tenant_id: str,
) -> str:
    if not context_ref:
        return ""
    with _tool_confirmation_context_lock:
        entry = _active_tool_confirmation_contexts.get(context_ref)
    if entry is None:
        return ""
    confirmation_id, owner_id, owner_tenant = entry
    if owner_id != (user_id or "") or owner_tenant != (tenant_id or ""):
        return ""
    return confirmation_id


@contextmanager
def scoped_tool_confirmation_id(confirmation_id: str) -> Iterator[None]:
    """临时绑定一次确认单，并在请求边界恢复此前值。"""
    token = _current_tool_confirmation_id.set(confirmation_id or "")
    try:
        yield
    finally:
        _current_tool_confirmation_id.reset(token)


def set_tool_department(department: str) -> None:
    _current_department.set(department or "")


def get_tool_department() -> str:
    """当前请求用户部门；无上下文/未声明返回空串。"""
    return _current_department.get()


def set_tool_permissions(permissions: tuple[str, ...] | None) -> None:
    _current_permissions.set(
        None if permissions is None else tuple(sorted(set(permissions)))
    )


def get_tool_permissions() -> tuple[str, ...] | None:
    """当前请求持有的文档级权限；无可信上下文时返回 None。"""
    return _current_permissions.get()


def set_tool_roles(roles: tuple[str, ...] | None) -> None:
    _current_roles.set(None if roles is None else tuple(sorted(set(roles))))


def get_tool_roles() -> tuple[str, ...]:
    """当前请求 JWT 角色；无可信上下文返回空元组（授权层 fail-closed）。"""
    return _current_roles.get() or ()


def get_request_deadline() -> Any:
    """当前可信请求 Deadline；未绑定时返回 None。"""
    return _current_request_deadline.get()


@dataclass
class RequestContext:
    """一次用户请求的权威执行上下文（身份/会话/检索授权字段唯一定义点）。"""

    session_id: str = "default"
    user_id: str = "default"
    tenant_id: str = ""
    idempotency_key: str = ""
    kb_id: str = "default"
    # 员工部门（检索侧授权用）：请求体/网关注头带入；空 = 未声明，
    # RAG 工具按 fail-safe 以 customer 主体检索（对客最严格集合）
    department: str = ""
    # 网关验签后的 JWT 角色（viewer/editor/admin），授权层推导
    # permission_codes/data_scope 的唯一输入；空 = 未声明（无权限点）。
    # 只透传不判定——角色语义唯一权威在 security/authorization.py。
    roles: tuple[str, ...] = ()
    # 数据范围（all/department/self）：入口按 roles 经 widest_data_scope
    # 折算后随状态透传（checkpoint 可序列化）；"" = 未声明 → SQL 等消费方
    # fail-closed 拒绝，不得静默放大为 all。
    data_scope: str = ""
    # 主体类型（customer/employee）：检索授权第一属性，入口解析一次下游只读；
    # "" = 未声明主体 → 授权未启用（旧行为）。图路径由 RAG 工具层按
    # fail-safe 规则推导后经 pipeline.ask 声明（见 tools/rag.py）。
    subject_type: str = ""
    # 请求者持有的**文档级**权限集合（§4 权限范围，2026-09-17）：与 KB 级
    # authorized_kbs 互补的第二层。None = 未声明 → 受限文档 fail-safe 拒绝
    # （general 文档不受影响，存量语料无受限标记则行为完全不变）。
    # 见 backend/rag/permissions.py。
    permissions: tuple[str, ...] | None = None
    # TraceRecord 引用（不注具体类型：避免 observability ← core 导入环）
    trace: Any = None
    # 流式增量回调 sink(text: str) -> None；None = 非流式请求
    stream_sink: Callable[[str], None] | None = None
    # 按请求模型覆盖（空 = 用全局 LLM_MODEL；非法模型名在 bind 时被忽略）
    model: str = ""
    # 请求级 Deadline（在线请求统一预算，tool_runtime 治理用）；
    # None = 无 Deadline（后台任务/测试路径，不做预算约束）
    deadline: Any = None
    # dict 还原形态为 False：不覆盖当前线程已绑定的 sink/trace（防清掉 worker 主上下文）
    bind_sink: bool = True
    # 入口路由域提示，不是 Tool/LLM 参数；隔离域级用户记忆。
    # 放在末尾以保持既有 RequestContext 位置参数顺序兼容。
    domain_hint: str = ""
    product_id: str = "internal"
    product_source: str = "internal_call"
    # 只保存随机引用；实际确认编号仅留在在线图执行器内存中。
    tool_confirmation_ref: str = ""

    def bind(self) -> None:
        """把上下文绑定到当前线程的 ContextVar（节点入口 / worker 入口调用）。

        幂等：重复绑定同值无害；stream_sink=None 会显式清除陈旧 sink，
        防止线程池复用导致的跨请求串味（bind_sink=False 时不覆盖）。
        末尾把自身注入 RAG contextvars 层——orchestration → RAG 身份
        借读的唯一转换点。
        """
        from backend.infra.llm.proxy import (
            set_current_user_id, set_request_model, set_stream_sink,
        )
        from backend.infra.llm.budget import (
            bind_request_budget, clear_request_budget,
        )
        from backend.core.tool_governance.budget import (
            RequestToolBudget, bind_tool_budget, reset_tool_budget,
        )
        from backend.observability.tracer import trace_collector
        from backend.shared.logger import set_log_context
        from backend.rag.context import attach_identity

        if self.trace is not None:
            trace_collector.bind(self.trace)
            trace_id = str(getattr(self.trace, "id", "") or "")
            if trace_id:
                bind_request_budget(
                    trace_id,
                    user_id=self.user_id,
                    tenant_id=self.tenant_id,
                )
                bind_tool_budget(RequestToolBudget())
            else:
                clear_request_budget()
                reset_tool_budget()
        elif self.bind_sink:
            clear_request_budget()
            reset_tool_budget()
        set_session_id(self.session_id)
        set_current_user_id(self.user_id)
        set_tool_user_id(self.user_id)
        set_tool_tenant_id(self.tenant_id)
        set_tool_domain_hint(self.domain_hint)
        set_product_context(self.product_id, self.product_source)
        set_tool_idempotency_key(self.idempotency_key)
        confirmation_id = _resolve_tool_confirmation_context(
            self.tool_confirmation_ref,
            user_id=self.user_id,
            tenant_id=self.tenant_id,
        )
        set_tool_confirmation_id(confirmation_id)
        set_tool_department(self.department)
        set_tool_permissions(self.permissions)
        set_tool_roles(self.roles)
        deadline = self.deadline
        if isinstance(deadline, dict):
            from backend.core.tool_runtime.deadline import RequestDeadline

            deadline = RequestDeadline.from_dict(deadline)
        _current_request_deadline.set(deadline)
        set_log_context(user_id=self.user_id)
        set_request_model(self.model)
        if self.bind_sink:
            set_stream_sink(self.stream_sink)
        attach_identity(self)

    def checkpoint_safe(self) -> dict:
        """checkpointer 序列化安全形态：剔除 trace/sink 等不可序列化对象。"""
        from backend.core.tool_runtime.deadline import RequestDeadline

        safe = {
            "session_id": self.session_id,
            "user_id": self.user_id,
            "tenant_id": self.tenant_id,
            "domain_hint": self.domain_hint,
            "product_id": self.product_id,
            "product_source": self.product_source,
            "idempotency_key": self.idempotency_key,
            "kb_id": self.kb_id,
            "department": self.department,
            "roles": self.roles,
            "data_scope": self.data_scope,
            "subject_type": self.subject_type,
            "permissions": self.permissions,
            "model": self.model,
            # RequestDeadline 是纯数据 dataclass，可序列化；
            # 兼容实例（在线路径）与 dict（checkpoint 还原后再序列化）两种形态
            "deadline": (
                self.deadline.to_dict()
                if isinstance(self.deadline, RequestDeadline) else self.deadline
            ),
        }
        if self.tool_confirmation_ref:
            # 不保存 confirmation_id：进程重启或请求结束后该引用无法还原。
            safe["tool_confirmation_ref"] = self.tool_confirmation_ref
        return safe
