"""services/task_service.py — 任务持久层（agent_memory 库）。

职责：管理 tasks / agent_checkpoints，并以独立密文表管理短期任务身份委托。
- 连接：psycopg3 直连 MEMORY_DB_CONFIG（与主图 checkpointer 同库同源）
- 建表：ensure_schema() 幂等 DDL（首次调用自动执行，见 tasks/schema.sql）
- 隔离：所有用户维度查询强制 WHERE user_id = %s（禁止跨用户读）

注意：同步阻塞 IO。API 层经 FastAPI 线程池调用无碍；
Worker（Celery prefork）天然同步，直接调用。
"""
from __future__ import annotations

import json
import os
import threading
import uuid
from contextlib import contextmanager, nullcontext
from datetime import datetime
from pathlib import Path

from backend.config.database import DB_CONNECT_TIMEOUT, MEMORY_DB_CONFIG
from backend.models.task import TaskRecord, TaskStatus
from backend.shared.logger import logger

_SCHEMA_PATH = Path(__file__).resolve().parents[1] / "tasks" / "schema.sql"

_schema_lock = threading.Lock()
_schema_ready = False
_SCHEMA_LOCK_NAMESPACE = "agent.task_service.schema"
_SCHEMA_LOCK_KEY = 1

# 审计 P2 批次（2026-11-03）：心跳路径（renew_lease 每 15s/任务）此前每次
# 新建完整 TCP+auth 握手。池化后高频 with 场景走 _pooled_conn()（借出前探活、
# 坏连接自动重建）；_conn() 保留裸连接语义，仅供需要连接所有权的事务场景
# （evaluation/managed_tasks 的显式事务执行器，归还由其自行管理）。
# 池惰性创建（首次调用时）——Celery prefork 下连接不可跨 fork 共享。
# 修复（2026-11-23）：并发上传索引时连接池过小(8)导致心跳线程借连接超时(PoolTimeout)
# 进而触发 sweeper 误杀为 ZOMBIE_RECONCILED。默认池上限提升至 24，借连接超时设为 15s。
_pool = None
_pool_lock = threading.Lock()
_POOL_MAX_SIZE = int(os.getenv("TASK_SERVICE_POOL_MAX_SIZE", "24"))
_POOL_TIMEOUT = float(os.getenv("TASK_SERVICE_POOL_TIMEOUT", "15.0"))


def _dsn() -> str:
    c = MEMORY_DB_CONFIG
    return (f"postgresql://{c['user']}:{c['password']}"
            f"@{c['host']}:{c['port']}/{c['dbname']}")


def _conn():
    import psycopg

    return psycopg.connect(
        _dsn(),
        autocommit=True,
        connect_timeout=DB_CONNECT_TIMEOUT,
    )


def _get_pool():
    global _pool
    if _pool is not None:
        return _pool
    with _pool_lock:
        if _pool is not None:
            return _pool
        from psycopg_pool import ConnectionPool

        c = MEMORY_DB_CONFIG
        _pool = ConnectionPool(
            kwargs={
                "host": c["host"], "port": c["port"], "dbname": c["dbname"],
                "user": c["user"], "password": c["password"],
                "autocommit": True,
                "connect_timeout": DB_CONNECT_TIMEOUT,
            },
            min_size=1, max_size=_POOL_MAX_SIZE, open=True,
            timeout=_POOL_TIMEOUT,
            check=ConnectionPool.check_connection,
        )
        return _pool


@contextmanager
def _pooled_conn():
    """池借还形态（with 场景专用）：借出前探活，坏连接自动换新。"""
    with _get_pool().connection() as conn:
        yield conn


def ensure_schema() -> None:
    """幂等建表；进程锁加 PostgreSQL advisory lock 串行化多实例初始化。"""
    global _schema_ready
    if _schema_ready:
        return
    with _schema_lock:
        if _schema_ready:
            return
        try:
            sql = _SCHEMA_PATH.read_text(encoding="utf-8")
            with _pooled_conn() as conn, conn.cursor() as cur:
                cur.execute(
                    "SELECT pg_advisory_lock(hashtext(%s), %s)",
                    (_SCHEMA_LOCK_NAMESPACE, _SCHEMA_LOCK_KEY),
                )
                try:
                    cur.execute(sql)
                finally:
                    cur.execute(
                        "SELECT pg_advisory_unlock(hashtext(%s), %s)",
                        (_SCHEMA_LOCK_NAMESPACE, _SCHEMA_LOCK_KEY),
                    )
            _schema_ready = True
            logger.info(
                "[TaskService] schema ensured (tasks + checkpoints + delegation)")
        except Exception as e:
            # 建表失败不静默：任务系统不可用必须可见
            logger.error("[TaskService] ensure_schema failed: %s", e)
            raise


# ═══════════════════════════════════════════════════
# 写路径
# ═══════════════════════════════════════════════════

def create_task(user_id: str, query: str, *, tenant_id: str = "default",
                graph_name: str = "main",
                conversation_id: str = "",
                trace_id: str = "",
                biz_type: str = "", biz_id: str = "",
                parent_task_id: str = "",
                extra_input: dict | None = None, connection=None,
                task_id: str | None = None) -> TaskRecord:
    """创建 PENDING 任务并落库。thread_id 全局唯一（checkpoint 定位键）。

    extra_input：执行器重投所需的业务参数（如 rag_index 的索引 kwargs），
    与 query 合并进 input JSONB——resume 时执行器路由依赖它。
    """
    from backend.config.tasks import CELERY_MAX_RETRIES

    ensure_schema()
    task_id = str(uuid.UUID(task_id)) if task_id else str(uuid.uuid4())
    thread_id = f"task-{task_id}"
    input_payload = {"query": query, **(extra_input or {})}
    with (nullcontext(connection) if connection is not None else _conn()) as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO tasks (id, user_id, tenant_id, graph_name,
                               conversation_id, status,
                               input, thread_id, trace_id,
                               biz_type, biz_id, parent_task_id, max_retries)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (task_id, user_id, tenant_id, graph_name,
             conversation_id[:128], TaskStatus.PENDING.value,
             json.dumps(input_payload, ensure_ascii=False, default=str),
             thread_id, trace_id, biz_type, biz_id,
             parent_task_id or None, CELERY_MAX_RETRIES),
        )
    if connection is not None:
        return TaskRecord(id=task_id, user_id=user_id, tenant_id=tenant_id,
                          graph_name=graph_name, input=input_payload,
                          thread_id=thread_id, biz_type=biz_type, biz_id=biz_id,
                          max_retries=CELERY_MAX_RETRIES)
    return get_task(task_id)  # type: ignore[return-value]


def store_task_delegated_credential(
    task_id: str,
    user_id: str,
    tenant_id: str,
    token_cipher: str,
    expires_at: datetime,
) -> None:
    """只为待执行的 Agent 长任务保存身份匹配的加密委托凭证。

    先锁定任务行，使凭证写入与状态迁移串行化；否则并发终态触发器可能
    先于尚未提交的凭证执行，留下无法被触发器清除的密文。
    """
    ensure_schema()
    # 任务连接池启用 autocommit；显式事务让行锁覆盖后续凭证写入。
    with _pooled_conn() as conn, conn.transaction(), conn.cursor() as cur:
        cur.execute(
            """
            SELECT id FROM tasks
            WHERE id = %s AND user_id = %s AND tenant_id = %s
              AND biz_type = 'agent_chat_long' AND status = 'PENDING'
            FOR UPDATE
            """,
            (task_id, user_id, tenant_id),
        )
        if cur.fetchone() is None:
            raise LookupError("任务身份或状态不允许保存委托凭证")

        # 只清该任务的过期凭证，避免在持有任务行锁时批量锁其他任务记录。
        cur.execute(
            "DELETE FROM task_delegated_credentials "
            "WHERE task_id = %s AND expires_at <= now()",
            (task_id,),
        )
        cur.execute(
            """
            INSERT INTO task_delegated_credentials (
                task_id, user_id, tenant_id, token_cipher, expires_at
            ) VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (task_id) DO NOTHING
            """,
            (task_id, user_id, tenant_id, token_cipher, expires_at),
        )
        if cur.rowcount != 1:
            raise LookupError("任务身份或状态不允许保存委托凭证")


def refresh_task_delegated_credential(
    task_id: str,
    user_id: str,
    tenant_id: str,
    token_cipher: str,
    expires_at: datetime,
) -> None:
    """用户本人恢复暂停任务时，替换为当前有效的短期委托密文。

    锁定任务行后再替换，避免与 resume、取消或终态清理并发交错。
    """
    ensure_schema()
    # 任务连接池启用 autocommit；显式事务让行锁覆盖后续凭证刷新。
    with _pooled_conn() as conn, conn.transaction(), conn.cursor() as cur:
        cur.execute(
            """
            SELECT id FROM tasks
            WHERE id = %s AND user_id = %s AND tenant_id = %s
              AND biz_type = 'agent_chat_long'
              AND status IN ('PAUSED', 'WAITING_USER')
            FOR UPDATE
            """,
            (task_id, user_id, tenant_id),
        )
        if cur.fetchone() is None:
            raise LookupError("任务身份或状态不允许更新委托凭证")

        cur.execute(
            """
            INSERT INTO task_delegated_credentials (
                task_id, user_id, tenant_id, token_cipher, expires_at
            ) VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (task_id) DO UPDATE SET
                token_cipher = EXCLUDED.token_cipher,
                expires_at = EXCLUDED.expires_at,
                created_at = now()
            WHERE task_delegated_credentials.user_id = EXCLUDED.user_id
              AND task_delegated_credentials.tenant_id = EXCLUDED.tenant_id
            """,
            (task_id, user_id, tenant_id, token_cipher, expires_at),
        )
        if cur.rowcount != 1:
            raise LookupError("任务身份或状态不允许更新委托凭证")


def get_task_delegated_credential(
    task_id: str,
    user_id: str,
    tenant_id: str,
) -> tuple[str, datetime] | None:
    """读取同用户、同租户且未到期的任务密文；终态任务不可读取。"""
    ensure_schema()
    with _pooled_conn() as conn, conn.cursor() as cur:
        _delete_expired_task_delegated_credentials(cur)
        cur.execute(
            """
            SELECT c.token_cipher, c.expires_at
            FROM task_delegated_credentials c
            JOIN tasks t ON t.id = c.task_id
            WHERE c.task_id = %s AND c.user_id = %s AND c.tenant_id = %s
              AND t.user_id = %s AND t.tenant_id = %s
              AND t.biz_type = 'agent_chat_long'
              AND t.status IN ('PENDING', 'RUNNING', 'PAUSED', 'WAITING_USER')
              AND c.expires_at > now()
            """,
            (task_id, user_id, tenant_id, user_id, tenant_id),
        )
        row = cur.fetchone()
    if row is None:
        return None
    return str(row[0] or ""), row[1]


def _delete_expired_task_delegated_credentials(cursor) -> int:
    cursor.execute(
        "DELETE FROM task_delegated_credentials WHERE expires_at <= now()")
    return max(0, int(cursor.rowcount or 0))


def cleanup_expired_task_delegated_credentials() -> int:
    """定期清除已超过 JWT 有效期的任务委托密文。"""
    ensure_schema()
    with _pooled_conn() as conn, conn.cursor() as cur:
        return _delete_expired_task_delegated_credentials(cur)


def mark_queued(task_id: str, celery_task_id: str, *,
                queue: str) -> None:
    """apply_async 成功后回填：celery id + 队列 + queued_at（排队耗时起点）。

    queue 必传（Step3：值一律来自 QueueRouter 解析结果，本层不设默认——
    tasks.queue 语义 = 本次投递的物理队列快照，非配置源）。
    """
    ensure_schema()
    with _pooled_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE tasks SET celery_task_id = %s, queue = %s, "
            "queued_at = now(), updated_at = now() WHERE id = %s",
            (celery_task_id, queue, task_id),
        )


def try_acquire_lease(task_id: str, *, worker: str | None = None,
                      stale_running_seconds: int | None = None,
                      lease_ttl_seconds: int | None = None) -> str | None:
    """原子抢执行租约（Phase1 Step3 执行权锁：max_concurrent_executor_per_task=1）。

    acks_late + Redis visibility timeout 内未 ack 会重投第二个 Worker；
    若不抢租约，第二个 Worker 会与第一个并发跑同一 thread_id
    （LLM 重复烧钱、step_results 互踩）。

    返回值：认领成功 = 本次执行租约 ``execution_id``（uuid，owner 维度二：
    worker 名 + 租约实例 id，接管/重投时换发新值可审计）；认领失败 = None。

    可认领态 = PENDING（正常入队；FAILED 重试须先显式回 PENDING，见
    agent_tasks.execute_agent_task_impl——状态机禁止 FAILED→RUNNING 直跳）；
    或租约已过期的 RUNNING 行（Phase2 Step1：stale 判定唯一权威 =
    ``lease_expires_at``，由心跳线程续租维持；存量 NULL 行回落 updated_at
    旧口径）。认领时换发新 execution_id 并写入租约窗口。
    """
    ensure_schema()
    if stale_running_seconds is None:
        from backend.config.tasks import CELERY_HARD_TASK_TIMEOUT

        stale_running_seconds = CELERY_HARD_TASK_TIMEOUT + 60
    if lease_ttl_seconds is None:
        from backend.config.tasks import TASK_LEASE_TTL_SECONDS

        lease_ttl_seconds = TASK_LEASE_TTL_SECONDS
    execution_id = uuid.uuid4().hex
    sets = ["status = %s", "updated_at = now()",
            "started_at = COALESCE(started_at, now())",
            "execution_id = %s",
            "lease_heartbeat_at = now()",
            "lease_expires_at = now() + (%s || ' seconds')::interval"]
    args: list = [TaskStatus.RUNNING.value, execution_id,
                  str(int(lease_ttl_seconds))]
    if worker:
        sets.append("worker = %s")
        args.append(worker[:128])
    args.extend([
        task_id,
        TaskStatus.PENDING.value,
        TaskStatus.RUNNING.value, str(int(stale_running_seconds)),
    ])
    with _pooled_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE tasks SET " + ", ".join(sets) + " "
            "WHERE id = %s AND (status = %s OR "
            "(status = %s AND ("
            "(lease_expires_at IS NOT NULL AND lease_expires_at < now()) OR "
            "(lease_expires_at IS NULL AND updated_at < "
            "now() - (%s || ' seconds')::interval))))",
            args,
        )
        won = cur.rowcount > 0
    # 租约事件观测（Phase2-F）：acquire 含 PENDING 认领与 stale 接管；
    # conflict = 已有活跃 owner。单点计数（agent/index 执行入口共用）。
    try:
        from backend.observability.metrics import task_lease_events_total

        task_lease_events_total.labels(
            event="acquire" if won else "conflict").inc()
    except Exception:  # noqa: BLE001 — 观测失败不影响认领
        pass
    return execution_id if won else None


def renew_lease(task_id: str, execution_id: str, *,
                lease_ttl_seconds: int | None = None) -> bool:
    """续租 = 心跳 + fencing 写（Phase2 Step1）。

    仅当 DB 行仍属于本 execution_id 且状态 RUNNING 时续租成功；rowcount=0
    即租约已被接管/过期——心跳线程据此停止续租，executor 据此退出执行。
    续租同时刷新 updated_at（zombie 最终兜底的"活任务"信号）。
    """
    ensure_schema()
    if lease_ttl_seconds is None:
        from backend.config.tasks import TASK_LEASE_TTL_SECONDS

        lease_ttl_seconds = TASK_LEASE_TTL_SECONDS
    with _pooled_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE tasks SET lease_heartbeat_at = now(), "
            "lease_expires_at = now() + (%s || ' seconds')::interval, "
            "updated_at = now() "
            "WHERE id = %s AND execution_id = %s AND status = %s",
            (str(int(lease_ttl_seconds)), task_id, execution_id,
             TaskStatus.RUNNING.value),
        )
        return cur.rowcount > 0


def check_lease_active(task_id: str, execution_id: str) -> bool:
    """fencing 校验（只读）：本 execution 是否仍是任务的活跃执行者。"""
    ensure_schema()
    with _pooled_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM tasks WHERE id = %s AND execution_id = %s "
            "AND status = %s",
            (task_id, execution_id, TaskStatus.RUNNING.value),
        )
        return cur.fetchone() is not None


def mark_cancelled_if_orphaned_running(
    task_id: str,
    *,
    stale_after_seconds: int,
    error_message: str = "管理员撤销：任务无有效执行租约且状态停滞",
) -> bool:
    """仅将长期停滞且没有有效租约的 RUNNING 任务原子置为 CANCELLED。

    活跃任务继续走取消标志，由 Worker 在节点边界收口。本方法仅用于
    管理员取消后，避免 Worker 已退出但任务一直留在 RUNNING 的情况。
    """
    ensure_schema()
    with _pooled_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE tasks SET status = %s, error_message = %s, "
            "error_type = %s, finished_at = now(), updated_at = now(), "
            "duration_ms = CASE WHEN started_at IS NOT NULL "
            "    THEN (EXTRACT(EPOCH FROM (now() - started_at)) * 1000)::int "
            "    ELSE duration_ms END "
            "WHERE id = %s AND status = %s "
            "AND updated_at < now() - (%s || ' seconds')::interval "
            "AND (lease_expires_at IS NULL OR lease_expires_at <= now()) "
            "RETURNING id",
            (TaskStatus.CANCELLED.value, error_message[:2000],
             "ADMIN_FORCE_CANCEL", task_id, TaskStatus.RUNNING.value,
             str(max(1, int(stale_after_seconds))),),
        )
        return cur.fetchone() is not None


def reap_zombie_running(
    *,
    threshold_seconds: int,
    limit: int = 100,
    status: TaskStatus = TaskStatus.FAILED,
    error_message: str = "",
    error_type: str = "ZOMBIE_RECONCILED",
    task_id: str | None = None,
) -> list[str]:
    """原子收尸僵尸 RUNNING 任务（2026-09-21 高并发审查 B5）。

    Worker 崩溃且 broker 消息丢失（无 acks_late 重投）时，任务永久卡
    RUNNING。本函数把 ``updated_at`` 停更超过 ``threshold_seconds`` 的
    RUNNING 行原子置为指定终态（beat reconcile → FAILED 可重试；
    管理端强制撤销 → CANCELLED）。

    竞态安全：单条条件 UPDATE，WHERE 里重新校验 status 与心跳——若
    Worker 恰好恢复心跳（updated_at 刷新）或已自行落终态，该行不计入
    返回，绝不误杀活任务。返回被收尸的 task id 列表。
    """
    ensure_schema()
    where = [
        "t.status = 'RUNNING'",
        "t.updated_at < now() - (%s || ' seconds')::interval",
    ]
    # 占位符顺序 = SQL 中出现顺序：where 阈值 → [task_id] → CTE LIMIT →
    # UPDATE 的 status/error_message/error_type（顺序错了会拿状态串去喂 bigint）
    args: list = [str(int(threshold_seconds))]
    if task_id is not None:
        where.append("t.id = %s")
        args.append(task_id)
    args.append(max(1, int(limit)))  # CTE LIMIT %s
    args.extend([status.value, error_message[:2000], error_type[:128]])
    sql = (
        "WITH stale AS ("
        "  SELECT id FROM tasks t WHERE " + " AND ".join(where) +
        "  LIMIT %s"
        ") "
        "UPDATE tasks t SET status = %s, error_message = %s, error_type = %s, "
        "    finished_at = now(), updated_at = now(), "
        "    duration_ms = CASE WHEN t.started_at IS NOT NULL "
        "        THEN (EXTRACT(EPOCH FROM (now() - t.started_at)) * 1000)::int "
        "        ELSE t.duration_ms END "
        "FROM stale WHERE t.id = stale.id RETURNING t.id"
    )
    with _pooled_conn() as conn, conn.cursor() as cur:
        cur.execute(sql, args)
        rows = cur.fetchall()
    return [str(r[0]) for r in rows]


def update_status(task_id: str, status: TaskStatus, *,
                  error_message: str | None = "",
                  error_type: str | None = None,
                  traceback_text: str | None = None,
                  worker: str | None = None,
                  duration_ms: int | None = None,
                  progress: str | None = None,
                  checkpoint_id: str | None = None,
                  output: dict | None = None,
                  celery_task_id: str | None = None,
                  execution_id: str | None = None,
                  retry_exhausted: bool | None = None) -> None:
    """状态迁移 + 可选字段一并更新（单条 UPDATE，避免多写竞态）。

    Phase1 状态机收口：写入前按 ``TaskStatus._legal_transitions`` 白名单
    校验 DB 当前态 → 目标态，非法跳转抛 ``IllegalTaskTransition``（终态
    SUCCESS/CANCELLED 完全封闭，FAILED→RUNNING 禁止——重试须先显式回
    PENDING）。校验与写入之间用 ``WHERE status = <校验时快照>`` 条件更新
    关闭并发窗口：并发写者抢先变更状态时 rowcount=0，按最新状态重新判定。

    Phase2 Step1 执行期 fencing：``execution_id`` 传入时（executor 全部
    执行期写必须传）WHERE 追加 ``AND execution_id = %s``——租约已被接管
    时 rowcount=0 直接抛 ``TaskLeaseLost``，不做并发重判（旧 owner 对
    TaskState 无任何写权）。fencing 写只对 RUNNING 快照行有效：快照已
    离开 RUNNING（控制面终态先落地等）或跳转非法，同样抛
    ``TaskLeaseLost``——失权是首要事实，状态机非法跳转只对仍持权的
    writer 有诊断意义。

    Phase2 Step2 错误口径：``error_message=None`` 表示**不改写**既有错误
    字段（signals retry/failure 兜底不再清掉分类器写入的错误信息）；显式
    ``""`` 仍清空。进入 SUCCESS 时统一清掉上一次尝试残留的错误类型、堆栈和
    耗尽标记，避免管理员重试成功后任务仍显示为失败。非成功状态下
    ``error_type=None`` 与 ``traceback_text=None`` 表示不改写，传值则覆写。
    ``retry_exhausted`` 仅终态 FAILED 携带。

    时间戳自动治理：
    - RUNNING → started_at（COALESCE 保留首次启动，重试不覆盖）
    - 终态 → finished_at，且 started_at 非空时自动计算 duration_ms
    """
    from backend.models.task import IllegalTaskTransition, TaskLeaseLost

    ensure_schema()
    with _pooled_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT status FROM tasks WHERE id = %s", (task_id,))
        row = cur.fetchone()
        if row is None:
            raise LookupError(f"task not found: {task_id}")
        try:
            current = TaskStatus(row[0])
        except ValueError:
            raise ValueError(
                f"task {task_id} 存量状态值非法: {row[0]!r}（状态机拒绝写入）")

        if execution_id is not None and (
                current is not TaskStatus.RUNNING
                or not current.can_transition_to(status)):
            # fencing 写只对 RUNNING 快照行有效（租约语义 = RUNNING 期的
            # 执行权；executor/impl 的全部合法 fenced 写都满足）。快照已
            # 离开 RUNNING（控制面终态先落地 / 已被新 owner 接管）或跳转
            # 非法时，一律按 TaskLeaseLost 退出——旧 Worker 的所有
            # except/finally 兜底路径只捕获本异常，据此统一静默放弃，
            # 不产生二次异常噪声；同时封死 FAILED→FAILED 自转换被失权
            # writer 复用覆盖 error 字段的口子。状态机仍由下方
            # WHERE status=快照 原子保证。
            raise TaskLeaseLost(task_id, execution_id)
        if execution_id is None and not current.can_transition_to(status):
            raise IllegalTaskTransition(task_id, current, status)

        sets = ["status = %s", "updated_at = now()"]
        args: list = [status.value]
        if error_message is not None or status == TaskStatus.SUCCESS:
            sets.append("error_message = %s")
            args.append(error_message or "")
        if error_type is not None or status == TaskStatus.SUCCESS:
            sets.append("error_type = %s")
            args.append(error_type[:128] if status != TaskStatus.SUCCESS and error_type else "")
        if traceback_text is not None or status == TaskStatus.SUCCESS:
            sets.append("traceback = %s")
            args.append(traceback_text[:20000] if status != TaskStatus.SUCCESS and traceback_text else "")
        if worker is not None:
            sets.append("worker = %s")
            args.append(worker[:128])
        if duration_ms is not None:
            sets.append("duration_ms = %s")
            args.append(int(duration_ms))
        if progress is not None:
            sets.append("progress = %s")
            args.append(progress[:500])
        if checkpoint_id is not None:
            sets.append("checkpoint_id = %s")
            args.append(checkpoint_id)
        if output is not None:
            sets.append("output = %s")
            args.append(json.dumps(output, ensure_ascii=False, default=str))
        if celery_task_id is not None:
            sets.append("celery_task_id = %s")
            args.append(celery_task_id)
        if retry_exhausted is not None or status == TaskStatus.SUCCESS:
            sets.append("retry_exhausted = %s")
            args.append(bool(retry_exhausted) if status != TaskStatus.SUCCESS else False)
        if status == TaskStatus.RUNNING:
            sets.append("started_at = COALESCE(started_at, now())")
        if status.is_terminal():
            sets.append("finished_at = now()")
            # 未显式给耗时时自动补算（执行段耗时，不含排队）
            if duration_ms is None:
                sets.append("duration_ms = CASE WHEN started_at IS NOT NULL THEN "
                            "(EXTRACT(EPOCH FROM (now() - started_at)) * 1000)::int "
                            "ELSE duration_ms END")
        if execution_id is not None:
            # fencing 写：不与"并发写者抢先"重判兼容——租约不属于自己就是丢了
            args.extend([task_id, current.value, execution_id])
            cur.execute(
                f"UPDATE tasks SET {', '.join(sets)} "
                f"WHERE id = %s AND status = %s AND execution_id = %s", args)
            if cur.rowcount == 0:
                _record_fenced_write("status", "fenced")
                raise TaskLeaseLost(task_id, execution_id)
            _record_fenced_write("status", "accepted")
            return

        args.extend([task_id, current.value])
        cur.execute(
            f"UPDATE tasks SET {', '.join(sets)} "
            f"WHERE id = %s AND status = %s", args)
        if cur.rowcount == 0:
            # 并发写者在校验后抢先变更了状态：按最新状态重判（正常重试一次）
            cur.execute("SELECT status FROM tasks WHERE id = %s", (task_id,))
            latest = cur.fetchone()
            latest_status = TaskStatus(latest[0]) if latest else None
            if latest_status is None or not latest_status.can_transition_to(status):
                raise IllegalTaskTransition(
                    task_id, latest_status or current, status)
            # 重判通过后必须以 latest_status 为 CAS 期望值重发（2026-09-23
            # P1-5 修复：此前复用首次快照 current.value——而走到这里恰恰
            # 说明状态已不等于快照，重试必然 0 行且无人检查，终态写被
            # 静默丢弃，任务卡 PENDING 被重投重跑）。
            args[-1] = latest_status.value
            cur.execute(
                f"UPDATE tasks SET {', '.join(sets)} "
                f"WHERE id = %s AND status = %s", args)
            if cur.rowcount == 0:
                # 二次 CAS 仍被抢占：重判最多一次（防无限循环），绝不静默
                # 成功——按既有并发冲突语义上抛，由调用方按失败处理。
                logger.warning(
                    "[TaskService] %s update_status 二次 CAS 仍被抢占"
                    "（%s → %s），放弃本次写入",
                    task_id, latest_status.value, status.value)
                raise IllegalTaskTransition(task_id, latest_status, status)


def update_progress(task_id: str, node_name: str, progress: str = "",
                    checkpoint_id: str | None = None,
                    *, execution_id: str | None = None) -> bool:
    """节点级进度更新（Worker 每个节点边界调用）。

    checkpoint_id：Phase1 Step2 起执行器传 LangGraph 真实 checkpoint id；
    None 时回落旧口径（= thread_id 占位，仅表达"该 thread 至少有 checkpoint"）。

    Phase2 Step1：execution_id 传入时为 fencing 写（executor 必传）——
    租约被接管的旧 Worker 在此被拒绝，返回 False；调用方必须停止执行。
    """
    ensure_schema()
    if execution_id is not None:
        with _pooled_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "UPDATE tasks SET current_node = %s, progress = %s, "
                "checkpoint_id = COALESCE(%s, thread_id), updated_at = now() "
                "WHERE id = %s AND execution_id = %s AND status = %s",
                (node_name, progress[:500], checkpoint_id, task_id,
                 execution_id, TaskStatus.RUNNING.value),
            )
            _record_fenced_write("progress",
                                 "accepted" if cur.rowcount > 0 else "fenced")
            return cur.rowcount > 0
    with _pooled_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE tasks SET current_node = %s, progress = %s, "
            "checkpoint_id = COALESCE(%s, thread_id), updated_at = now() "
            "WHERE id = %s",
            (node_name, progress[:500], checkpoint_id, task_id),
        )
    return True


def mark_paused_if_pending(task_id: str, *, progress: str = "队列内暂停") -> bool:
    """队列内暂停：仅当任务仍为 PENDING（未被 Worker 拾取）时原子落 PAUSED。

    Phase1 Step4 特化路径（原生条件 SQL，与状态机白名单 PENDING→PAUSED
    一致，登记为第四条例外通道）：调用方（task_manager.pause_task）在
    rowcount=0（已被拾取变 RUNNING）时必须回落 Redis 标志路径——不能靠
    update_status 的并发重判直写，否则会把正在跑的 Worker 直接标成 PAUSED
    而它无从感知。返回是否落库成功。
    """
    ensure_schema()
    with _pooled_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE tasks SET status = %s, progress = %s, updated_at = now() "
            "WHERE id = %s AND status = %s",
            (TaskStatus.PAUSED.value, progress[:500], task_id,
             TaskStatus.PENDING.value),
        )
        return cur.rowcount > 0


def claim_for_resume(task_id: str, expected: TaskStatus) -> bool:
    """resume 原子认领：仅当状态仍为 expected 时落 PENDING（回队标记）。

    Phase1 Step5：并发/重复 resume 的仲裁点——两个客户端同时 resume 同一
    任务，条件 UPDATE 只有一个 rowcount=1，败者不得重复入队（执行权由
    Worker 租约最终仲裁，本认领消除重复消息）。expected→PENDING 均为
    状态机白名单合法跳转（PAUSED/WAITING_USER/FAILED→PENDING）。
    """
    ensure_schema()
    with _pooled_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE tasks SET status = %s, updated_at = now() "
            "WHERE id = %s AND status = %s",
            (TaskStatus.PENDING.value, task_id, expected.value),
        )
        return cur.rowcount > 0


def release_lease_for_defer(task_id: str, execution_id: str, *,
                            not_before_seconds: float | None = None) -> bool:
    """admission defer 专用：释放刚认领的租约回 PENDING（Phase2 Step4）。

    状态机例外通道（原生条件 SQL，与 try_acquire_lease 的 stale 接管、
    revert_recovery_claim 同类，登记于 Step4 验收报告）：RUNNING→PENDING
    仅在"租约仍属于本次 execution 且尚未执行任何节点"时发生——任务没跑
    过任何原子操作，回到队列语义与 initial PENDING 等价，消息层由调用方
    countdown 重投。不做并发重判：租约已被接管（rowcount=0）说明已有新
    owner 在跑，调用方不得再动这行。

    Phase3 STOP B：not_before_seconds 非空时同条 UPDATE 写
    dispatch_not_before_at（= countdown 重投窗口）——PENDING recovery
    sweeper 的 durable 排除证据，防止 intentional defer 被当作 orphan
    提前重投。与租约释放同条 SQL 保证原子。
    """
    ensure_schema()
    with _pooled_conn() as conn, conn.cursor() as cur:
        if not_before_seconds:
            cur.execute(
                "UPDATE tasks SET status = %s, execution_id = '', "
                "lease_heartbeat_at = NULL, lease_expires_at = NULL, "
                "dispatch_not_before_at = now() + "
                "(%s || ' seconds')::interval, "
                "updated_at = now() "
                "WHERE id = %s AND execution_id = %s AND status = %s",
                (TaskStatus.PENDING.value, str(float(not_before_seconds)),
                 task_id, execution_id, TaskStatus.RUNNING.value),
            )
        else:
            cur.execute(
                "UPDATE tasks SET status = %s, execution_id = '', "
                "lease_heartbeat_at = NULL, lease_expires_at = NULL, "
                "updated_at = now() "
                "WHERE id = %s AND execution_id = %s AND status = %s",
                (TaskStatus.PENDING.value, task_id, execution_id,
                 TaskStatus.RUNNING.value),
            )
        return cur.rowcount > 0


def _record_fenced_write(operation: str, result: str) -> None:
    """fencing 写观测（Phase2-F）：低基数 operation/result，best-effort。"""
    try:
        from backend.observability.metrics import task_fenced_write_total

        task_fenced_write_total.labels(operation=operation,
                                       result=result).inc()
    except Exception:  # noqa: BLE001 — 观测失败不影响任务（§34 best-effort）
        pass


def set_trace_id(task_id: str, trace_id: str) -> None:
    """回填任务↔trace 关联（Phase2-F）：tasks.trace_id = 本次执行 trace。

    控制面字段写（不带 execution_id fencing）：takeover 后新 owner 的
    trace 覆盖旧值即期望行为——列语义=最新一次执行的 trace 关联，历史
    execution 的 trace 经 trace.tags["task_id"] / session_id 反查。
    """
    ensure_schema()
    with _pooled_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE tasks SET trace_id = %s, updated_at = now() "
            "WHERE id = %s",
            (str(trace_id)[:64], task_id),
        )


def mark_cancelled_if_status(task_id: str, expected: TaskStatus, *,
                             progress: str = "已取消",
                             error_message: str = "用户取消") -> bool:
    """按预期状态原子落 CANCELLED（Phase1 Step6 队列内/暂停态取消）。

    第五条例外通道（原生条件 SQL，与状态机白名单一致：PENDING/PAUSED/
    WAITING_USER→CANCELLED；FAILED 仅允许仍可自动重试的任务走此通道）。
    FAILED 还需在同一 SQL CAS 中核验未耗尽、重试计数及可重试错误类型，
    防止刚耗尽的任务被覆盖为取消。竞态回落由调用方负责——不得经 update_status
    的并发重判直写：把刚被拾取的 RUNNING 行直标 CANCELLED 会让在跑的
    Worker 无从感知（它必须经 Redis 标志在节点边界自行停下）。
    竞态失败（rowcount=0）= 状态已变，调用方应重读后走标志路径。
    终态字段对齐 update_status：finished_at + duration 补算。
    """
    if expected not in (TaskStatus.PENDING, TaskStatus.PAUSED, TaskStatus.WAITING_USER, TaskStatus.FAILED):
        raise ValueError("运行中的任务必须通过控制标志在边界取消")
    retry_guard = ""
    retry_args = ()
    if expected == TaskStatus.FAILED:
        from backend.tasks.error_taxonomy import _RETRYABLE_TYPES

        # 同一状态下重试可能刚刚耗尽，CAS 必须同时核验重试字段。
        retry_guard = " AND retry_exhausted = false AND retry_count < max_retries AND error_type = ANY(%s)"
        retry_args = (list(_RETRYABLE_TYPES),)
    ensure_schema()
    with _pooled_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE tasks SET status = %s, progress = %s, error_message = %s, "
            "finished_at = now(), updated_at = now(), "
            "duration_ms = CASE WHEN started_at IS NOT NULL THEN "
            "(EXTRACT(EPOCH FROM (now() - started_at)) * 1000)::int "
            "ELSE duration_ms END "
            "WHERE id = %s AND status = %s" + retry_guard,
            (TaskStatus.CANCELLED.value, progress[:500],
             error_message[:2000], task_id, expected.value) + retry_args,
        )
        return cur.rowcount > 0


def increment_retry(task_id: str) -> int:
    """重试计数 +1，返回新值（Celery self.request.retries 的 DB 侧镜像）。"""
    ensure_schema()
    with _pooled_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE tasks SET retry_count = retry_count + 1, updated_at = now() "
            "WHERE id = %s RETURNING retry_count", (task_id,))
        row = cur.fetchone()
    return int(row[0]) if row else 0


def append_checkpoint(task_id: str, node_name: str, state: dict, *,
                      execution_id: str | None = None) -> bool:
    """节点执行完成 → 追加 agent_checkpoints 历史（节点输出快照）。

    Phase2 Step1：execution_id 传入时为 fencing 写——INSERT..SELECT 与
    tasks 行的 execution_id/status 原子绑定，租约被接管的旧 Worker 无法
    追加"幽灵 checkpoint"，返回 False。
    """
    ensure_schema()
    payload = json.dumps(state, ensure_ascii=False, default=str)
    if execution_id is not None:
        with _pooled_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "INSERT INTO agent_checkpoints (task_id, node_name, state_json) "
                "SELECT %s, %s, %s FROM tasks "
                "WHERE tasks.id = %s AND tasks.execution_id = %s "
                "AND tasks.status = %s",
                (task_id, node_name, payload, task_id, execution_id,
                 TaskStatus.RUNNING.value),
            )
            _record_fenced_write("checkpoint",
                                 "accepted" if cur.rowcount > 0 else "fenced")
            return cur.rowcount > 0
    with _pooled_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO agent_checkpoints (task_id, node_name, state_json) "
            "VALUES (%s, %s, %s)",
            (task_id, node_name, payload),
        )
    return True


# ═══════════════════════════════════════════════════
# Stale Recovery（Phase2 Step1：租约过期自动恢复）
# 判定唯一权威 = lease_expires_at（心跳续租维持）；
# lease_expires_at IS NULL 的存量 RUNNING 行回落 updated_at 旧口径。
# ═══════════════════════════════════════════════════

def find_stale_executions(*, grace_seconds: int,
                          legacy_threshold_seconds: int,
                          limit: int = 50,
                          max_age_seconds: int | None = None) -> list[str]:
    """发现租约已过期的 RUNNING 任务（sweeper 扫描入口）。

    grace：比租约过期多等一个宽限，避免与一次在途续租竞态。
    max_age：自动恢复时效上限——updated_at 停更超过该窗口的行不参与
    自动恢复（远古垃圾行交给 zombie 收尸，防止复活旧任务）。
    """
    from backend.config.tasks import TASK_RECOVERY_MAX_AGE_SECONDS

    if max_age_seconds is None:
        max_age_seconds = TASK_RECOVERY_MAX_AGE_SECONDS
    ensure_schema()
    with _pooled_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM tasks WHERE status = %s AND updated_at > "
            "now() - (%s || ' seconds')::interval AND ("
            "(lease_expires_at IS NOT NULL AND lease_expires_at < "
            "now() - (%s || ' seconds')::interval) OR "
            "(lease_expires_at IS NULL AND updated_at < "
            "now() - (%s || ' seconds')::interval)) "
            "ORDER BY lease_expires_at NULLS FIRST, updated_at LIMIT %s",
            (TaskStatus.RUNNING.value, str(int(max_age_seconds)),
             str(int(grace_seconds)),
             str(int(legacy_threshold_seconds)), max(1, int(limit))),
        )
        return [str(r[0]) for r in cur.fetchall()]


def claim_stale_for_recovery(task_id: str, *, grace_seconds: int,
                             legacy_threshold_seconds: int,
                             max_recoveries: int,
                             max_age_seconds: int | None = None) -> bool:
    """原子认领 stale 执行做恢复：RUNNING→PENDING（回队标记）+ 计数。

    幂等仲裁点：同一 stale execution 被多个 sweeper 并发扫描，条件 UPDATE
    只有一个 rowcount=1——**同一 stale execution 只能成功触发一次 recovery**
    （重复 recovery 防线）。恢复次数超上限时认领失败，由
    fail_recovered_task 终态收口；时效超上限（max_age）同样不认领。
    """
    from backend.config.tasks import TASK_RECOVERY_MAX_AGE_SECONDS

    if max_age_seconds is None:
        max_age_seconds = TASK_RECOVERY_MAX_AGE_SECONDS
    ensure_schema()
    with _pooled_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE tasks SET status = %s, recovery_count = recovery_count + 1, "
            "updated_at = now() WHERE id = %s AND status = %s AND updated_at > "
            "now() - (%s || ' seconds')::interval AND ("
            "(lease_expires_at IS NOT NULL AND lease_expires_at < "
            "now() - (%s || ' seconds')::interval) OR "
            "(lease_expires_at IS NULL AND updated_at < "
            "now() - (%s || ' seconds')::interval)) "
            "AND recovery_count < %s",
            (TaskStatus.PENDING.value, task_id, TaskStatus.RUNNING.value,
             str(int(max_age_seconds)), str(int(grace_seconds)),
             str(int(legacy_threshold_seconds)),
             int(max_recoveries)),
        )
        return cur.rowcount > 0


def revert_recovery_claim(task_id: str) -> bool:
    """恢复重投失败回滚：PENDING→RUNNING（租约字段维持过期值，下轮 sweep 重试）。

    注意不清 lease_expires_at——保持"stale"语义，否则任务会以新鲜租约
    假象卡 RUNNING 永远不被再次恢复。
    """
    ensure_schema()
    with _pooled_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE tasks SET status = %s, updated_at = now() "
            "WHERE id = %s AND status = %s",
            (TaskStatus.RUNNING.value, task_id, TaskStatus.PENDING.value),
        )
        return cur.rowcount > 0


def fail_recovered_task(task_id: str, *, grace_seconds: int,
                        legacy_threshold_seconds: int, message: str) -> bool:
    """自动恢复次数耗尽的终态收口：stale RUNNING → FAILED(ZOMBIE_RECONCILED)。

    zombie reconcile 的执行体（sweeper 视角）：只在"stale 且
    recovery_count 已达上限"时落 FAILED，可恢复任务永远先走 recovery。
    """
    from backend.config.tasks import TASK_MAX_LEASE_RECOVERIES

    ensure_schema()
    with _pooled_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE tasks SET status = %s, error_type = 'ZOMBIE_RECONCILED', "
            "error_message = %s, finished_at = now(), updated_at = now(), "
            "duration_ms = CASE WHEN started_at IS NOT NULL THEN "
            "(EXTRACT(EPOCH FROM (now() - started_at)) * 1000)::int "
            "ELSE duration_ms END "
            "WHERE id = %s AND status = %s AND ("
            "(lease_expires_at IS NOT NULL AND lease_expires_at < "
            "now() - (%s || ' seconds')::interval) OR "
            "(lease_expires_at IS NULL AND updated_at < "
            "now() - (%s || ' seconds')::interval)) "
            "AND recovery_count >= %s",
            (TaskStatus.FAILED.value, message[:2000], task_id,
             TaskStatus.RUNNING.value, str(int(grace_seconds)),
             str(int(legacy_threshold_seconds)), int(TASK_MAX_LEASE_RECOVERIES)),
        )
        return cur.rowcount > 0


# ═══════════════════════════════════════════════════
# PENDING Recovery Accelerator（Phase3 STOP B：delivery recovery）
# 与 stale execution recovery（上方 RUNNING 域）严格分层：
# 本组只处理 status='PENDING' 的派发丢失，全部条件 SQL/CAS，
# 不改状态机、不触碰租约/admission/RetryPolicy budget。
# ═══════════════════════════════════════════════════

def expire_abandoned_pending_without_dispatch(*, max_age_seconds: int,
                                               limit: int = 50) -> list[str]:
    """收口超龄且从未入队、从未开始执行的 PENDING 任务。

    只有同时缺少 Celery 回执、queued_at、started_at 和执行租约时才会命中。
    这些行不再自动重放：标为 CANCELLED 后，即使迟到消息到达，Worker 也会
    按终态短路。保留完整任务记录，并给出专用错误类型供管理端识别。
    """
    ensure_schema()
    age = max(int(max_age_seconds), 1)
    batch_size = max(1, min(int(limit), 500))
    message = "超过自动恢复期限且没有入队回执，系统已停止自动执行；请重新提交任务。"
    with _pooled_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "WITH candidates AS ("
            "SELECT id FROM tasks WHERE status = %s "
            "AND COALESCE(celery_task_id, '') = '' AND queued_at IS NULL "
            "AND started_at IS NULL AND COALESCE(execution_id, '') = '' "
            "AND lease_heartbeat_at IS NULL AND lease_expires_at IS NULL "
            "AND created_at <= now() - (%s || ' seconds')::interval "
            "AND updated_at <= now() - (%s || ' seconds')::interval "
            "AND (dispatch_not_before_at IS NULL OR dispatch_not_before_at <= now()) "
            "ORDER BY updated_at, id LIMIT %s FOR UPDATE SKIP LOCKED) "
            "UPDATE tasks AS task SET status = %s, "
            "error_type = 'PENDING_DELIVERY_EXPIRED', error_message = %s, "
            "progress = '系统已收口：任务超时且无入队回执', "
            "finished_at = now(), updated_at = now() "
            "FROM candidates WHERE task.id = candidates.id AND task.status = %s "
            "AND COALESCE(task.celery_task_id, '') = '' AND task.queued_at IS NULL "
            "AND task.started_at IS NULL AND COALESCE(task.execution_id, '') = '' "
            "AND task.lease_heartbeat_at IS NULL AND task.lease_expires_at IS NULL "
            "RETURNING task.id",
            (TaskStatus.PENDING.value, str(age), str(age), batch_size,
             TaskStatus.CANCELLED.value, message, TaskStatus.PENDING.value),
        )
        return [str(row[0]) for row in cur.fetchall()]


def find_stale_pending(*, threshold_seconds: int,
                       cooldown_seconds: int = 0,
                       max_age_seconds: int | None = None,
                       limit: int = 50,
                       max_recovery_count: int | None = None) -> list[str]:
    """stale PENDING 候选查询（只读，认领权在 claim CAS）。

    候选条件（全部在 SQL 内判定，禁止 Python 侧二次过滤产生 TOCTOU）：
    - status = PENDING（terminal/PAUSED/WAITING_USER/FAILED/RUNNING 一律不看）
    - 无未到期的 intentional delay：dispatch_not_before_at IS NULL 或已过期
      （admission defer 的 countdown 重投窗口由该列 durable 排除）
    - 停滞判定（STOP B §25 eligible_at 语义）：无 recovery 历史时按
      COALESCE(queued_at, created_at) 等 threshold；有 recovery 历史
      （pending_recovery_last_at 非空）时按 last_at 等 cooldown——
      首次发现阈值与失败冷却两个语义不混用
    - 时效上限：updated_at > now() - max_age（不复活远古行，与 RUNNING
      sweep 的 TASK_RECOVERY_MAX_AGE_SECONDS 同语义）
    - 计数上限：pending_recovery_count < max_recovery_count（None = 不过滤，
      供超限收口路径复用同一查询）
    """
    from backend.config.tasks import TASK_RECOVERY_MAX_AGE_SECONDS

    if max_age_seconds is None:
        max_age_seconds = TASK_RECOVERY_MAX_AGE_SECONDS
    count_cap = (2 ** 31 - 1) if max_recovery_count is None else int(max_recovery_count)
    ensure_schema()
    with _pooled_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM tasks WHERE status = %s "
            "AND (dispatch_not_before_at IS NULL OR dispatch_not_before_at <= now()) "
            "AND (CASE WHEN pending_recovery_last_at IS NOT NULL THEN "
            "pending_recovery_last_at <= now() - (%s || ' seconds')::interval "
            "ELSE COALESCE(queued_at, created_at) "
            "<= now() - (%s || ' seconds')::interval END) "
            "AND updated_at > now() - (%s || ' seconds')::interval "
            "AND pending_recovery_count < %s "
            "ORDER BY COALESCE(pending_recovery_last_at, queued_at, created_at) "
            "LIMIT %s",
            (TaskStatus.PENDING.value, str(int(cooldown_seconds)),
             str(int(threshold_seconds)),
             str(int(max_age_seconds)), count_cap, int(limit)),
        )
        return [str(r[0]) for r in cur.fetchall()]


def claim_stale_pending_for_recovery(
        task_id: str, *, threshold_seconds: int,
        cooldown_seconds: int, max_recovery_count: int,
        max_age_seconds: int | None = None) -> dict | None:
    """PENDING delivery recovery 原子认领（CAS，唯一仲裁点）。

    条件 UPDATE + RETURNING：同一 stale PENDING 被多个 sweeper/重复 scan
    并发发现时，只有一个 rowcount=1——本轮 recovery claim 唯一，重复
    republish 在认领层被消灭（不依赖 broker introspection）。写入
    pending_recovery_last_at=now() 同时承担两个语义：
    - 失败冷却：publish 失败后 cooldown 内不再 eligible（下轮 scan 自然跳过）
    - 阈值基准推进：重投成功后若消息再次丢失，从本次起重新计阈值

    判定条件与 find_stale_pending 完全一致（claim 是同一判定的原子化），
    另加 pending_recovery_last_at 冷却项。返回认领到的行快照（workflow/
    queue/celery_task_id/pending_recovery_count），rowcount=0 返回 None。
    """
    from backend.config.tasks import TASK_RECOVERY_MAX_AGE_SECONDS

    if max_age_seconds is None:
        max_age_seconds = TASK_RECOVERY_MAX_AGE_SECONDS
    ensure_schema()
    with _pooled_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE tasks SET pending_recovery_last_at = now(), "
            "pending_recovery_count = pending_recovery_count + 1, "
            "updated_at = now() "
            "WHERE id = %s AND status = %s "
            "AND (dispatch_not_before_at IS NULL OR dispatch_not_before_at <= now()) "
            "AND (CASE WHEN pending_recovery_last_at IS NOT NULL THEN "
            "pending_recovery_last_at <= now() - (%s || ' seconds')::interval "
            "ELSE COALESCE(queued_at, created_at) "
            "<= now() - (%s || ' seconds')::interval END) "
            "AND updated_at > now() - (%s || ' seconds')::interval "
            "AND pending_recovery_count < %s "
            "RETURNING id, graph_name, queue, celery_task_id, "
            "pending_recovery_count",
            (task_id, TaskStatus.PENDING.value,
             str(int(cooldown_seconds)), str(int(threshold_seconds)),
             str(int(max_age_seconds)), int(max_recovery_count)),
        )
        row = cur.fetchone()
        if row is None:
            return None
        return {"id": str(row[0]), "workflow": str(row[1]),
                "queue": str(row[2]), "celery_task_id": str(row[3]),
                "pending_recovery_count": int(row[4])}


def fail_stale_pending_delivery(task_id: str, *, message: str,
                                max_recovery_count: int,
                                threshold_seconds: int,
                                max_age_seconds: int | None = None) -> bool:
    """delivery recovery 计数超限的终态收口：stale PENDING → FAILED。

    与 fail_recovered_task（RUNNING 域）同型：只在"停滞超阈值且
    pending_recovery_count 已达上限"时落 FAILED(delivery_recovery_
    exhausted)，可恢复任务永远先走 recovery 重投。FAILED 是可恢复终态
    （管理端 retry 通道 + broker visibility 重投到达时 FAILED→PENDING
    显式回队复活），不是死信。
    """
    from backend.config.tasks import TASK_RECOVERY_MAX_AGE_SECONDS

    if max_age_seconds is None:
        max_age_seconds = TASK_RECOVERY_MAX_AGE_SECONDS
    ensure_schema()
    with _pooled_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE tasks SET status = %s, "
            "error_type = 'DELIVERY_RECOVERY_EXHAUSTED', "
            "error_message = %s, finished_at = now(), updated_at = now(), "
            "duration_ms = CASE WHEN started_at IS NOT NULL THEN "
            "(EXTRACT(EPOCH FROM (now() - started_at)) * 1000)::int "
            "ELSE duration_ms END "
            "WHERE id = %s AND status = %s "
            "AND (dispatch_not_before_at IS NULL OR dispatch_not_before_at <= now()) "
            "AND COALESCE(pending_recovery_last_at, queued_at, created_at) "
            "<= now() - (%s || ' seconds')::interval "
            "AND updated_at > now() - (%s || ' seconds')::interval "
            "AND pending_recovery_count >= %s",
            (TaskStatus.FAILED.value, message[:2000], task_id,
             TaskStatus.PENDING.value, str(int(threshold_seconds)),
             str(int(max_age_seconds)), int(max_recovery_count)),
        )
        return cur.rowcount > 0


# ═══════════════════════════════════════════════════
# 读路径（用户隔离强制）
# ═══════════════════════════════════════════════════

def get_task(task_id: str) -> TaskRecord | None:
    """按 id 读取（内部/Worker 用；API 层必须走 get_task_for_user）。"""
    ensure_schema()
    with _pooled_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM tasks WHERE id = %s", (task_id,))
        row = cur.fetchone()
        if not row:
            return None
        cols = [d.name for d in cur.description]
    return TaskRecord.from_row(dict(zip(cols, row)))


def get_task_for_user(task_id: str, user_id: str,
                      tenant_id: str = "") -> TaskRecord | None:
    """用户维度读取：user_id 不匹配返回 None（API 层转 403/404）。

    tenant_id 传入时追加租户过滤（多租户部署开启）。
    """
    ensure_schema()
    sql = "SELECT * FROM tasks WHERE id = %s AND user_id = %s"
    args: list = [task_id, user_id]
    if tenant_id:
        sql += " AND tenant_id = %s"
        args.append(tenant_id)
    with _pooled_conn() as conn, conn.cursor() as cur:
        cur.execute(sql, args)
        row = cur.fetchone()
        if not row:
            return None
        cols = [d.name for d in cur.description]
    return TaskRecord.from_row(dict(zip(cols, row)))


def get_latest_biz_task(biz_type: str, biz_id: str) -> TaskRecord | None:
    """按业务键取最近一条任务行（重索引活动任务 join 的唯一判重出口）。

    内部/管理面用；调用方自行按 status 判定是否 active（PENDING/RUNNING）。
    """
    ensure_schema()
    with _pooled_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT * FROM tasks WHERE biz_type = %s AND biz_id = %s "
            "ORDER BY created_at DESC LIMIT 1",
            (biz_type, biz_id))
        row = cur.fetchone()
        if not row:
            return None
        cols = [d.name for d in cur.description]
    return TaskRecord.from_row(dict(zip(cols, row)))


def list_tasks_for_user(user_id: str, *, tenant_id: str = "",
                        status: str = "", limit: int = 20,
                        biz_type: str = "", conversation_id: str = "",
                        offset: int = 0) -> list[TaskRecord]:
    """用户任务历史（created_at 倒序）。"""
    ensure_schema()
    sql = "SELECT * FROM tasks WHERE user_id = %s"
    args: list = [user_id]
    if tenant_id:
        sql += " AND tenant_id = %s"
        args.append(tenant_id)
    if status:
        sql += " AND status = %s"
        args.append(status)
    if biz_type:
        sql += " AND biz_type = %s"
        args.append(biz_type)
    if conversation_id:
        sql += " AND conversation_id = %s"
        args.append(conversation_id)
    sql += " ORDER BY created_at DESC LIMIT %s OFFSET %s"
    args.append(max(1, min(int(limit), 100)))
    args.append(max(0, int(offset)))
    with _pooled_conn() as conn, conn.cursor() as cur:
        cur.execute(sql, args)
        rows = cur.fetchall()
        cols = [d.name for d in cur.description]
    return [TaskRecord.from_row(dict(zip(cols, r))) for r in rows]


def get_user_input(task_id: str) -> str:
    """读取最近一次 resume API 注入的用户输入（__user_input__ checkpoint 行）。

    读取即消费（删除该行），避免下次重试重复注入。
    """
    ensure_schema()
    with _pooled_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT state_json->>'user_input' FROM agent_checkpoints "
            "WHERE task_id = %s AND node_name = '__user_input__' "
            "ORDER BY id DESC LIMIT 1", (task_id,))
        row = cur.fetchone()
        if not row or not row[0]:
            return ""
        cur.execute(
            "DELETE FROM agent_checkpoints "
            "WHERE task_id = %s AND node_name = '__user_input__'", (task_id,))
        return str(row[0])


def list_checkpoints(task_id: str, user_id: str) -> list[dict]:
    """任务节点 checkpoint 历史（先校验归属再返回）。"""
    owner = get_task_for_user(task_id, user_id)
    if owner is None:
        return []
    ensure_schema()
    with _pooled_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id, node_name, state_json, created_at "
            "FROM agent_checkpoints WHERE task_id = %s ORDER BY id", (task_id,))
        rows = cur.fetchall()
        cols = [d.name for d in cur.description]
    return [dict(zip(cols, r)) for r in rows]


# ═══════════════════════════════════════════════════
# 管理端查询（跨用户，调用方必须已过管理员闸）
# ═══════════════════════════════════════════════════

def list_tasks_admin(
    *,
    status: str = "",
    graph_name: str = "",
    queue: str = "",
    worker: str = "",
    user_id: str = "",
    tenant_id: str = "",
    biz_type: str = "",
    biz_id: str = "",
    trace_id: str = "",
    retries_gt: int | None = None,
    hours: float = 24 * 7,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[TaskRecord], int]:
    """管理员全局任务列表（多条件 AND，created_at 倒序，返回 (records, total)）。"""
    ensure_schema()
    where = ["t.created_at >= now() - (%s || ' hours')::interval"]
    args: list = [float(hours)]
    if status:
        where.append("t.status = %s")
        args.append(status)
    if graph_name:
        where.append("t.graph_name = %s")
        args.append(graph_name)
    if queue:
        where.append("t.queue = %s")
        args.append(queue)
    if worker:
        where.append("t.worker ILIKE %s")
        args.append(f"%{worker}%")
    if user_id:
        where.append("t.user_id = %s")
        args.append(user_id)
    if tenant_id:
        where.append("t.tenant_id = %s")
        args.append(tenant_id)
    if biz_type:
        where.append("t.biz_type = %s")
        args.append(biz_type)
    if biz_id:
        where.append("t.biz_id = %s")
        args.append(biz_id)
    if trace_id:
        where.append("t.trace_id = %s")
        args.append(trace_id)
    if retries_gt is not None:
        where.append("t.retry_count > %s")
        args.append(int(retries_gt))
    where_sql = " AND ".join(where)
    with _pooled_conn() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT count(*) FROM tasks t WHERE {where_sql}", args)
        total = int(cur.fetchone()[0])  # type: ignore[index]
        cur.execute(
            f"SELECT t.* FROM tasks t WHERE {where_sql} "
            "ORDER BY t.created_at DESC LIMIT %s OFFSET %s",
            [*args, max(1, min(int(limit), 200)), max(0, int(offset))],
        )
        rows = cur.fetchall()
        cols = [d.name for d in cur.description]
    records = [TaskRecord.from_row(dict(zip(cols, r))) for r in rows]
    return records, total


def stats_tasks(*, hours: float = 24) -> dict:
    """任务统计：窗口内各状态计数 / 成功率 / 失败率 / 平均与 P95 耗时 / 重试任务数。"""
    ensure_schema()
    with _pooled_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT status, count(*) AS n,
                   percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_ms) AS p95,
                   avg(duration_ms) AS avg_ms
            FROM tasks
            WHERE created_at >= now() - (%s || ' hours')::interval
            GROUP BY status
            """,
            (float(hours),),
        )
        rows = cur.fetchall()
        by_status = {r[0]: {"count": int(r[1]),
                            "p95_duration_ms": int(r[2]) if r[2] is not None else None,
                            "avg_duration_ms": int(r[3]) if r[3] is not None else None}
                     for r in rows}
        cur.execute(
            "SELECT count(*) FROM tasks WHERE created_at >= "
            "now() - (%s || ' hours')::interval AND retry_count > 0",
            (float(hours),),
        )
        retried = int(cur.fetchone()[0])  # type: ignore[index]
    total = sum(v["count"] for v in by_status.values())
    success = by_status.get("SUCCESS", {}).get("count", 0)
    failed = by_status.get("FAILED", {}).get("count", 0)
    finished = success + failed
    p95 = [v["p95_duration_ms"] for v in by_status.values() if v["p95_duration_ms"] is not None]
    return {
        "window_hours": hours,
        "total": total,
        "by_status": by_status,
        "success_rate": round(success / finished, 4) if finished else None,
        "failure_rate": round(failed / finished, 4) if finished else None,
        "p95_duration_ms": max(p95) if p95 else None,
        "retried_count": retried,
    }


def list_checkpoints_admin(task_id: str) -> list[dict]:
    """管理员视角节点 checkpoint 历史（不做 user 归属校验，闸在上层）。"""
    ensure_schema()
    with _pooled_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id, node_name, state_json, created_at "
            "FROM agent_checkpoints WHERE task_id = %s ORDER BY id", (task_id,))
        rows = cur.fetchall()
        cols = [d.name for d in cur.description]
    return [dict(zip(cols, r)) for r in rows]
