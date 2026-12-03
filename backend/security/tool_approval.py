"""tool_approval.py — 写操作工具审批门（human-in-the-loop）

问题背景:
  send_email / export_csv / data_collection 等工具会
  产生对外副作用（发邮件/写库/改监控列表），但此前 LLM 传参即可直接执行，
  无权限校验、无审批 —— 企业环境不可接受。

方案（审批单模型，不依赖 LangGraph interrupt）:
  1. 写操作工具执行前调用 ensure_approved()；
  2. TOOL_APPROVAL_MODE=auto → 直接放行（仅本地调试）；
  3. 存在 TTL 内已批准的同指纹审批单 → 标记已执行并放行（审批后重试）；
  4. 否则创建 pending 审批单，工具返回待审批提示字符串（不抛异常，
     Planner/Reporter 能自然把"等待审批"转述给用户）。
  管理端: /api/approvals 列表/批准/驳回（app/api/routes/approvals.py）。

指纹（fingerprint）: sha256(tool|action|detail|user_id|tenant_id)。detail 必须只含
稳定字段（不含时间戳），保证"批准后重试相同操作"命中同指纹。身份字段参与指纹 +
consume 按 user_id 过滤双重绑定，防止审批单被其他用户以相同参数消耗（审查 #3）。
注意：指纹掺入身份后，与本改动前创建的旧审批单不再匹配（需重新发起审批；
旧单 TTL 短，影响有限）。

存储: PostgreSQL ai.tool_approval_requests（agent_business 库）。
通用列表查询仍可降级到进程内存；任何用户确认或管理员审批的写操作门在持久库不可用时拒绝，不以内存记录授权副作用。
"""
import hashlib
import json
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from backend.config import TOOL_APPROVAL_MODE, TOOL_APPROVAL_TTL_SECONDS
from backend.shared.logger import logger

STATUS_PENDING = "pending"
STATUS_APPROVED = "approved"
STATUS_REJECTED = "rejected"
STATUS_EXECUTED = "executed"
KIND_ADMIN_APPROVAL = "admin_approval"
KIND_USER_CONFIRMATION = "user_confirmation"


class ApprovalStorageUnavailableError(RuntimeError):
    """持久审批/确认存储不可用；高风险操作必须 fail-closed。"""


# =====================================================
# 审批单存储（PG 主 + 内存降级）
# =====================================================

class _MemoryApprovalStore:
    """进程内存存储 — DB 不可用时的降级实现。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._records: dict[str, dict] = {}

    def create(self, tool_name: str, action: str, fingerprint: str,
               detail: dict, user_id: str, tenant_id: str = "default", *,
               kind: str = KIND_ADMIN_APPROVAL, request_id: str | None = None,
               expires_at: datetime | None = None) -> dict:
        rid = request_id or str(uuid.uuid4())
        rec = {
            "id": rid, "tool_name": tool_name, "action": action,
            "fingerprint": fingerprint, "detail": detail, "user_id": user_id,
            "tenant_id": tenant_id or "default",
            "kind": kind,
            "status": STATUS_PENDING, "reviewer": None, "reason": None,
            "created_at": _now_iso(), "decided_at": None, "executed_at": None,
            "expires_at": expires_at.isoformat() if expires_at else None,
        }
        with self._lock:
            self._records[rid] = rec
        return dict(rec)

    def find_pending_by_fingerprint(
        self, fingerprint: str, kind: str = KIND_ADMIN_APPROVAL,
    ) -> dict | None:
        with self._lock:
            for rec in self._records.values():
                if (rec["fingerprint"] == fingerprint
                        and rec["kind"] == kind
                        and rec["status"] == STATUS_PENDING):
                    return dict(rec)
        return None

    def expire_pending_user_confirmation(self, fingerprint: str) -> None:
        now = datetime.now(timezone.utc)
        with self._lock:
            for rec in self._records.values():
                expiry = rec.get("expires_at")
                if (rec["fingerprint"] == fingerprint
                        and rec["kind"] == KIND_USER_CONFIRMATION
                        and rec["status"] == STATUS_PENDING
                        and expiry and _parse_iso(expiry) <= now):
                    rec["status"] = STATUS_REJECTED
                    rec["reason"] = "confirmation_expired"
                    rec["decided_at"] = _now_iso()

    def consume_approved(self, fingerprint: str, ttl_seconds: int,
                         user_id: str | None = None, *,
                         kind: str = KIND_ADMIN_APPROVAL,
                         tenant_id: str | None = None) -> dict | None:
        """取 TTL 内已批准的同指纹审批单并标记已执行；无则 None。

        user_id 非 None 时强制核对归属（审查 #3：防止跨用户消耗他人审批单）。
        """
        now = datetime.now(timezone.utc)
        with self._lock:
            candidates = [
                r for r in self._records.values()
                if r["fingerprint"] == fingerprint and r["status"] == STATUS_APPROVED
                and r.get("kind", KIND_ADMIN_APPROVAL) == kind
                and (user_id is None or r.get("user_id") == user_id)
                and (tenant_id is None or r.get("tenant_id") == tenant_id)
                and r["decided_at"] and _parse_iso(r["decided_at"])
                and now - _parse_iso(r["decided_at"]) < timedelta(seconds=ttl_seconds)
            ]
            if not candidates:
                return None
            rec = max(candidates, key=lambda r: r["decided_at"])
            rec["status"] = STATUS_EXECUTED
            rec["executed_at"] = _now_iso()
            return dict(rec)

    def decide(self, request_id: str, approve: bool, reviewer: str,
               reason: str, tenant_id: str = "default", *,
               kind: str = KIND_ADMIN_APPROVAL,
               user_id: str | None = None) -> dict | None:
        with self._lock:
            rec = self._records.get(request_id)
            if (rec is None or rec["status"] != STATUS_PENDING
                    or rec.get("tenant_id", "default") != tenant_id
                    or rec.get("kind", KIND_ADMIN_APPROVAL) != kind
                    or (user_id is not None and rec.get("user_id") != user_id)
                    or (rec.get("expires_at")
                        and _parse_iso(rec["expires_at"])
                        <= datetime.now(timezone.utc))):
                return None
            rec["status"] = STATUS_APPROVED if approve else STATUS_REJECTED
            rec["reviewer"] = reviewer
            rec["reason"] = reason
            rec["decided_at"] = _now_iso()
            return dict(rec)

    def list(self, status: str | None = None, limit: int = 50,
             tool: str | None = None, tenant_id: str = "default",
             kind: str = KIND_ADMIN_APPROVAL) -> list[dict]:
        with self._lock:
            recs = [dict(r) for r in self._records.values()]
        recs.sort(key=lambda r: r["created_at"], reverse=True)
        if status:
            recs = [r for r in recs if r["status"] == status]
        if tool:
            recs = [r for r in recs if r.get("tool_name") == tool]
        recs = [r for r in recs if r.get("tenant_id", "default") == tenant_id]
        recs = [r for r in recs if r.get("kind", KIND_ADMIN_APPROVAL) == kind]
        return recs[:limit]

    def get(self, request_id: str) -> dict | None:
        with self._lock:
            rec = self._records.get(request_id)
            return dict(rec) if rec else None

    def consume_user_confirmation(
        self, request_id: str, fingerprint: str, user_id: str, tenant_id: str,
    ) -> bool:
        now = datetime.now(timezone.utc)
        with self._lock:
            rec = self._records.get(request_id)
            if not rec or rec.get("expires_at") is None:
                return False
            if (rec["kind"] != KIND_USER_CONFIRMATION
                    or rec["status"] != STATUS_APPROVED
                    or rec["fingerprint"] != fingerprint
                    or rec["user_id"] != user_id
                    or rec["tenant_id"] != tenant_id
                    or _parse_iso(rec["expires_at"]) <= now):
                return False
            rec["status"] = STATUS_EXECUTED
            rec["executed_at"] = _now_iso()
            return True


class _PgApprovalStore:
    """PostgreSQL 存储（ai.tool_approval_requests，agent_business 库）。"""

    def __init__(self):
        # 审计 P1-1 同病收口（2026-11-03）：本存储是进程级单例 + 长活连接，
        # 裸 psycopg 连接在 PG 重启后死亡且永不重建 → 审批链路整体失效直至
        # 进程重启。改用 psycopg_pool：借出前探活、坏连接自动换新。
        from psycopg_pool import ConnectionPool

        from backend.config.database import BUSINESS_DB_CONFIG
        c = BUSINESS_DB_CONFIG
        # autocommit：审批决策需即时可见（官方建议，同 checkpointer）
        self._pool = ConnectionPool(
            kwargs={
                "host": c["host"], "port": c["port"], "dbname": c["dbname"],
                "user": c["user"], "password": c["password"],
                "autocommit": True,
                # 同 pg_saver（审计 P1-1）：无超时建连在 vpnkit 半开路径
                # 会永久卡死池 worker；快速失败交池自动重试。
                "connect_timeout": 5,
            },
            min_size=1, max_size=4, open=True,
            check=ConnectionPool.check_connection,
        )
        self._ensure_table()

    @contextmanager
    def _cursor(self):
        """借出池连接的游标上下文（调用方用法与裸连接版完全一致）。"""
        from psycopg import InterfaceError, OperationalError
        from psycopg_pool import PoolTimeout

        try:
            with self._pool.connection() as conn:
                with conn.cursor() as cur:
                    yield cur
        except (InterfaceError, OperationalError, PoolTimeout):
            raise ApprovalStorageUnavailableError(
                "持久审批存储暂不可用，高风险操作已拒绝"
            ) from None

    def _ensure_table(self):
        """建表幂等自愈；生产结构以 migrations/007 和 /157 为准。"""
        with self._cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS ai.tool_approval_requests (
                    id UUID PRIMARY KEY,
                    tool_name TEXT NOT NULL,
                    action TEXT NOT NULL DEFAULT '',
                    fingerprint TEXT NOT NULL,
                    detail JSONB NOT NULL DEFAULT '{}'::jsonb,
                    user_id TEXT NOT NULL DEFAULT 'default',
                    tenant_id TEXT NOT NULL DEFAULT 'default',
                    status TEXT NOT NULL DEFAULT 'pending',
                    reviewer TEXT,
                    reason TEXT,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    decided_at TIMESTAMPTZ,
                    executed_at TIMESTAMPTZ
                )
            """)
            cur.execute(
                "ALTER TABLE ai.tool_approval_requests "
                "ADD COLUMN IF NOT EXISTS tenant_id TEXT NOT NULL DEFAULT 'default'"
            )
            cur.execute(
                "ALTER TABLE ai.tool_approval_requests "
                "ADD COLUMN IF NOT EXISTS kind TEXT NOT NULL DEFAULT 'admin_approval'"
            )
            cur.execute(
                "ALTER TABLE ai.tool_approval_requests "
                "ADD COLUMN IF NOT EXISTS expires_at TIMESTAMPTZ"
            )
            cur.execute(
                "UPDATE ai.tool_approval_requests SET tenant_id = 'default' "
                "WHERE tenant_id IS NULL OR tenant_id = ''"
            )
            cur.execute("""
                CREATE INDEX IF NOT EXISTS idx_tool_approval_status
                ON ai.tool_approval_requests(status, created_at DESC)
            """)
            cur.execute("""
                CREATE INDEX IF NOT EXISTS idx_tool_approval_fingerprint
                ON ai.tool_approval_requests(fingerprint)
            """)
            cur.execute("""
                CREATE INDEX IF NOT EXISTS idx_tool_approval_tenant_status
                ON ai.tool_approval_requests(tenant_id, status, created_at DESC)
            """)
            # 同指纹仅一张 pending 单（幂等建单）；partial index，executed/rejected
            # 历史不受限。并发建单冲突由 create() 捕获后复用现有单兜底。
            cur.execute("""
                CREATE UNIQUE INDEX IF NOT EXISTS uq_tool_approval_fingerprint_pending
                ON ai.tool_approval_requests(fingerprint) WHERE status = 'pending'
            """)

    def create(self, tool_name, action, fingerprint, detail, user_id,
               tenant_id="default", *, kind=KIND_ADMIN_APPROVAL,
               request_id=None, expires_at=None) -> dict:
        rid = request_id or str(uuid.uuid4())
        try:
            with self._cursor() as cur:
                cur.execute(
                    """INSERT INTO ai.tool_approval_requests
                       (id, tool_name, action, fingerprint, detail, user_id,
                        tenant_id, kind, expires_at, status, created_at)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now())""",
                    (rid, tool_name, action, fingerprint,
                     json.dumps(detail, ensure_ascii=False), user_id,
                     tenant_id or "default", kind, expires_at, STATUS_PENDING),
                )
        except Exception:
            # 并发下同指纹 pending 已存在（uq_tool_approval_fingerprint_pending）：
            # 复用现有单，不重复建单
            existing = self.find_pending_by_fingerprint(fingerprint, kind=kind)
            if existing is not None:
                return existing
            raise
        return self.get(rid) or {
            "id": rid, "tool_name": tool_name, "action": action,
            "fingerprint": fingerprint, "detail": detail, "user_id": user_id,
            "tenant_id": tenant_id or "default",
            "kind": kind, "expires_at": expires_at,
            "status": STATUS_PENDING, "reviewer": None, "reason": None,
            "created_at": _now_iso(), "decided_at": None, "executed_at": None,
        }

    def get(self, rid: str) -> dict | None:
        with self._cursor() as cur:
            cur.execute("SELECT * FROM ai.tool_approval_requests WHERE id = %s", (rid,))
            row = cur.fetchone()
            # cols 必须在 with 块内读取：块外游标已关闭，description 在
            # 连接池/游标回收场景下为 None（2026-09-13 全量测试暴露；
            # 同文件 find_pending_by_fingerprint 是块内读取的正确写法）
            cols = [d[0] for d in cur.description] if row is not None else []
        if row is None:
            return None
        return _row_to_record(dict(zip(cols, row)))

    def find_pending_by_fingerprint(
        self, fingerprint: str, kind: str = KIND_ADMIN_APPROVAL,
    ) -> dict | None:
        """同指纹 pending 去重：返回最新一条，避免重复审批单。"""
        with self._cursor() as cur:
            cur.execute(
                """SELECT * FROM ai.tool_approval_requests
                   WHERE fingerprint = %s AND status = %s
                     AND kind = %s
                   ORDER BY created_at DESC LIMIT 1""",
                (fingerprint, STATUS_PENDING, kind),
            )
            row = cur.fetchone()
            if row is None:
                return None
            cols = [d[0] for d in cur.description]
        return _row_to_record(dict(zip(cols, row)))

    def expire_pending_user_confirmation(self, fingerprint: str) -> None:
        with self._cursor() as cur:
            cur.execute(
                """UPDATE ai.tool_approval_requests
                   SET status = %s, reason = 'confirmation_expired', decided_at = now()
                   WHERE fingerprint = %s AND kind = %s AND status = %s
                     AND expires_at IS NOT NULL AND expires_at <= now()""",
                (STATUS_REJECTED, fingerprint, KIND_USER_CONFIRMATION, STATUS_PENDING),
            )

    def consume_approved(self, fingerprint: str, ttl_seconds: int,
                         user_id: str | None = None, *,
                         kind: str = KIND_ADMIN_APPROVAL,
                         tenant_id: str | None = None) -> dict | None:
        # 动态拼接：user_id 非 None 时强制核对归属（审查 #3）
        sql = """UPDATE ai.tool_approval_requests
                   SET status = %s, executed_at = now()
                   WHERE id = (
                       SELECT id FROM ai.tool_approval_requests
                       WHERE fingerprint = %s AND status = %s
                         AND decided_at > now() - (%s || ' seconds')::interval
                   """
        params: list = [
            STATUS_EXECUTED, fingerprint, STATUS_APPROVED, str(ttl_seconds), kind,
        ]
        sql += "                         AND kind = %s\n"
        if user_id is not None:
            sql += "                         AND user_id = %s\n"
            params.append(user_id)
        if tenant_id is not None:
            sql += "                         AND tenant_id = %s\n"
            params.append(tenant_id)
        sql += """                       ORDER BY decided_at DESC LIMIT 1
                       FOR UPDATE SKIP LOCKED
                   )
                   RETURNING *"""
        with self._cursor() as cur:
            cur.execute(sql, params)
            row = cur.fetchone()
            if row is None:
                return None
            cols = [d[0] for d in cur.description]
        return _row_to_record(dict(zip(cols, row)))

    def decide(self, request_id: str, approve: bool, reviewer: str,
               reason: str, tenant_id: str = "default", *,
               kind: str = KIND_ADMIN_APPROVAL,
               user_id: str | None = None) -> dict | None:
        sql = """UPDATE ai.tool_approval_requests
                 SET status = %s, reviewer = %s, reason = %s, decided_at = now()
                 WHERE id = %s AND status = %s AND tenant_id = %s AND kind = %s
                   AND (expires_at IS NULL OR expires_at > now())"""
        params: list = [
            STATUS_APPROVED if approve else STATUS_REJECTED,
            reviewer, reason, request_id, STATUS_PENDING, tenant_id or "default", kind,
        ]
        if user_id is not None:
            sql += " AND user_id = %s"
            params.append(user_id)
        sql += " RETURNING *"
        with self._cursor() as cur:
            cur.execute(sql, params)
            row = cur.fetchone()
            if row is None:
                return None
            cols = [d[0] for d in cur.description]
        return _row_to_record(dict(zip(cols, row)))

    def list(self, status: str | None = None, limit: int = 50,
             tool: str | None = None, tenant_id: str = "default",
             kind: str = KIND_ADMIN_APPROVAL) -> list[dict]:
        # 动态 WHERE：status/tool 都是可选筛选，条件顺序与参数顺序对齐
        conds, params = ["tenant_id = %s", "kind = %s"], [
            tenant_id or "default", kind,
        ]
        if status:
            conds.append("status = %s")
            params.append(status)
        if tool:
            conds.append("tool_name = %s")
            params.append(tool)
        where = f"WHERE {' AND '.join(conds)}" if conds else ""
        with self._cursor() as cur:
            cur.execute(
                f"""SELECT * FROM ai.tool_approval_requests {where}
                    ORDER BY created_at DESC LIMIT %s""",
                (*params, limit),
            )
            rows = cur.fetchall()
            cols = [d[0] for d in cur.description]
        return [_row_to_record(dict(zip(cols, r))) for r in rows]

    def consume_user_confirmation(
        self, request_id: str, fingerprint: str, user_id: str, tenant_id: str,
    ) -> bool:
        with self._cursor() as cur:
            cur.execute(
                """UPDATE ai.tool_approval_requests
                   SET status = %s, executed_at = now()
                   WHERE id = %s AND kind = %s AND status = %s
                     AND fingerprint = %s AND user_id = %s AND tenant_id = %s
                     AND expires_at IS NOT NULL AND expires_at > now()
                   RETURNING id""",
                (STATUS_EXECUTED, request_id, KIND_USER_CONFIRMATION,
                 STATUS_APPROVED, fingerprint, user_id, tenant_id),
            )
            return cur.fetchone() is not None


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_iso(s: str) -> datetime:
    return datetime.fromisoformat(s)


def _row_to_record(row: dict) -> dict:
    """PG 行 → API dict（UUID/时间统一字符串，detail 解析 JSON）。"""
    rec = dict(row)
    rec["id"] = str(rec.get("id"))
    for k in ("created_at", "decided_at", "executed_at", "expires_at"):
        if rec.get(k) is not None and not isinstance(rec[k], str):
            rec[k] = rec[k].isoformat()
    if isinstance(rec.get("detail"), str):
        try:
            rec["detail"] = json.loads(rec["detail"])
        except (json.JSONDecodeError, TypeError):
            pass
    return rec


_store = None
_store_lock = threading.Lock()
_store_degraded = False


def get_store(*, require_durable: bool = False):
    """审批存储单例；要求持久化的确认流程在 PG 不可用时直接失败。"""
    global _store, _store_degraded

    def _store_is_ready() -> bool:
        return _store is not None and not (require_durable and _store_degraded)

    if _store_is_ready():
        return _store
    with _store_lock:
        if _store_is_ready():
            return _store
        try:
            pg_store = _PgApprovalStore()
        except Exception as e:
            _store_degraded = True
            if require_durable:
                raise ApprovalStorageUnavailableError(
                    "持久审批存储不可用，高风险操作已拒绝"
                ) from None
            _store = _MemoryApprovalStore()
            logger.warning(f"[ToolApproval] PG 存储初始化失败,降级内存存储: {e}")
            return _store

        was_degraded = _store_degraded
        _store = pg_store
        _store_degraded = False
        if was_degraded:
            logger.info("[ToolApproval] PostgreSQL 存储已恢复")
        else:
            logger.info(
                "[ToolApproval] 存储就绪 (PostgreSQL ai.tool_approval_requests)"
            )
        return _store


def is_degraded() -> bool:
    """存储是否处于内存降级态（供 /health 或审批 API 暴露）。"""
    return _store_degraded


# =====================================================
# 工具层入口：ensure_approved
# =====================================================

def _fingerprint(tool_name: str, action: str, detail: dict,
                 user_id: str = "", tenant_id: str = "") -> str:
    """审批指纹：操作语义 + 发起身份共同决定（审查 #3）。

    身份不参与指纹则用户 B 可用与用户 A 完全相同的参数消耗 A 的审批单
    并执行副作用。user_id/tenant_id 掺入后，同参数不同身份 = 不同指纹。
    """
    canonical = json.dumps(
        {"tool": tool_name, "action": action, "detail": detail,
         "user_id": user_id or "", "tenant_id": tenant_id or ""},
        ensure_ascii=False, sort_keys=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _preview_from_record(record: dict, fallback=None):
    """从审批记录恢复 Prepare 预览，供并发创建时复用已存在记录。"""
    from backend.core.tool_governance.models import OperationPreview

    detail = record.get("detail") or {}
    data = detail.get("preview") if isinstance(detail, dict) else None
    if not isinstance(data, dict):
        return fallback
    try:
        return OperationPreview(
            confirmation_id=str(data["confirmation_id"]),
            capability=str(data["capability"]),
            operation=str(data["operation"]),
            reason=str(data["reason"]),
            target=dict(data.get("target") or {}),
            impact=dict(data.get("impact") or {}),
            preview=dict(data.get("preview") or {}),
            args_hash=str(data["args_hash"]),
            expires_at=float(data["expires_at"]),
            tool_spec_version=int(data["tool_spec_version"]),
        )
    except (KeyError, TypeError, ValueError):
        return fallback


def prepare_user_confirmation(preview, *, user_id: str, tenant_id: str):
    """持久化待确认操作，并按参数指纹复用尚未过期的 Prepare 记录。"""
    uid = str(user_id or "").strip()
    tenant = str(tenant_id or "").strip()
    if not uid or not tenant:
        raise ApprovalStorageUnavailableError("确认操作缺少可信用户或租户身份")
    store = get_store(require_durable=True)
    fingerprint = preview.args_hash
    store.expire_pending_user_confirmation(fingerprint)
    existing = store.find_pending_by_fingerprint(
        fingerprint, kind=KIND_USER_CONFIRMATION,
    )
    if existing is not None:
        return _preview_from_record(existing, fallback=preview)

    expires_at = datetime.fromtimestamp(preview.expires_at, tz=timezone.utc)
    record = store.create(
        preview.capability,
        preview.operation,
        fingerprint,
        {"preview": preview.to_dict()},
        uid,
        tenant_id=tenant,
        kind=KIND_USER_CONFIRMATION,
        request_id=preview.confirmation_id,
        expires_at=expires_at,
    )
    return _preview_from_record(record, fallback=preview)


def confirm_user_request(
    request_id: str, *, user_id: str, tenant_id: str,
) -> dict | None:
    """仅允许发起人确认所属租户内、仍有效的 Prepare 请求。"""
    uid = str(user_id or "").strip()
    tenant = str(tenant_id or "").strip()
    if not uid or not tenant:
        return None
    record = get_store(require_durable=True).decide(
        request_id,
        approve=True,
        reviewer=f"user:{uid}",
        reason="发起用户确认",
        tenant_id=tenant,
        kind=KIND_USER_CONFIRMATION,
        user_id=uid,
    )
    if record is None:
        return None
    return _preview_from_record(record)


def is_user_confirmation_approved(
    request_id: str, fingerprint: str, *, user_id: str, tenant_id: str,
) -> bool:
    """检查确认单的身份、租户、参数指纹和有效期。"""
    record = get_store(require_durable=True).get(request_id)
    if not record:
        return False
    expiry = record.get("expires_at")
    if not expiry:
        return False
    if not isinstance(expiry, str):
        expiry = expiry.isoformat()
    return bool(
        record.get("kind") == KIND_USER_CONFIRMATION
        and record.get("status") == STATUS_APPROVED
        and record.get("fingerprint") == fingerprint
        and record.get("user_id") == user_id
        and record.get("tenant_id") == tenant_id
        and _parse_iso(expiry) > datetime.now(timezone.utc)
    )


def consume_user_confirmation(
    request_id: str, fingerprint: str, *, user_id: str, tenant_id: str,
) -> bool:
    """原子地把一次性用户确认标记为已执行。"""
    return bool(get_store(require_durable=True).consume_user_confirmation(
        request_id, fingerprint, user_id, tenant_id,
    ))


def ensure_approved(tool_name: str, action: str,
                    user_id: str = "", detail: dict | None = None) -> str | None:
    """写操作执行前的审批门。

    Returns:
        None — 放行（auto 模式或命中 TTL 内已批准审批单）；
        str  — 待审批提示（工具直接把它作为返回值，Planner/Reporter 会转述给用户）。
    """
    detail = detail or {}
    uid = user_id or "default"

    def _side_effect_budget_gate() -> None:
        from backend.core.request_context import get_tool_tenant_id
        from backend.infra.llm.quota import enforce_side_effect_budget

        enforce_side_effect_budget(
            user_id=user_id,
            tenant_id=get_tool_tenant_id(),
        )

    if TOOL_APPROVAL_MODE == "auto":
        logger.info(f"[ToolApproval] auto 模式放行: {tool_name}.{action} (user={user_id})")
        _side_effect_budget_gate()
        return None

    from backend.core.request_context import get_tool_tenant_id
    tenant_id = get_tool_tenant_id() or "default"

    fp = _fingerprint(tool_name, action, detail, uid, tenant_id)
    store = get_store(require_durable=True)

    # 1) 审批通过后的重试：消费 TTL 内 approved 单 → 放行（并核对归属）
    consumed = store.consume_approved(
        fp,
        TOOL_APPROVAL_TTL_SECONDS,
        user_id=uid,
        tenant_id=tenant_id,
    )
    if consumed is not None:
        logger.info(f"[ToolApproval] 审批单已批准,放行执行: {tool_name}.{action} "
                    f"(id={consumed['id']}, user={user_id})")
        _side_effect_budget_gate()
        return None

    # 2) 幂等：同指纹 pending 已存在则复用单号，不重复建单
    existing = store.find_pending_by_fingerprint(fp)
    if existing is not None:
        rid = existing["id"]
    else:
        rec = store.create(tool_name, action, fp, detail, uid, tenant_id=tenant_id)
        rid = rec["id"]
        logger.warning(f"[ToolApproval] 写操作待审批: {tool_name}.{action} "
                       f"(id={rid}, user={uid})")

    return (
        f"⏸ 该操作需要人工审批后执行（写操作安全策略）。\n\n"
        f"- 操作: `{tool_name}.{action}`\n"
        f"- 审批单号: `{rid}`\n"
        f"- 详情: {json.dumps(detail, ensure_ascii=False)}\n\n"
        f"管理员在审批管理页（或 `POST /api/approvals/{rid}/approve`）批准后，"
        f"重新发起相同操作即可执行（批准单 {TOOL_APPROVAL_TTL_SECONDS} 秒内有效）。"
    )


def list_requests(status: str | None = None, limit: int = 50,
                  tool: str | None = None,
                  tenant_id: str = "default") -> list[dict]:
    return get_store().list(status, limit, tool=tool, tenant_id=tenant_id)


def decide_request(request_id: str, approve: bool,
                   reviewer: str = "admin", reason: str = "",
                   tenant_id: str = "default") -> dict | None:
    """批准/驳回审批单。返回更新后的单据；单不存在或非 pending 返回 None。"""
    rec = get_store(require_durable=True).decide(
        request_id, approve, reviewer, reason, tenant_id=tenant_id,
    )
    if rec is not None:
        verb = "批准" if approve else "驳回"
        logger.warning(f"[ToolApproval] 审批{verb}: id={request_id} reviewer={reviewer}")
    return rec
