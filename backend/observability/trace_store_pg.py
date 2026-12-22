"""PostgresTraceStore — trace_store 的 PostgreSQL 连接层（2026-09-17 迁移计划 Batch A）。

与 SQLite 版 `TraceStore` 对外接口完全一致（save/save_dict/get/list/list_since），
仅替换连接层与 SQL 方言。PG 为唯一实现（2026-09-17 SQLite 轨删除）。
工厂分发见 `trace_store.py::get_trace_store`。

方言映射（SQLite → PostgreSQL）：
  - `?` 占位符          → `%s`
  - `INSERT OR REPLACE` → `INSERT ... ON CONFLICT (trace_id) DO UPDATE`
  - `json_extract(data, '$.metadata.rejection.rejected')` 回填
                        → 建表即带 rejected 摘要列，无需 JSON1（写入时同源提取）
  - sqlite3 隐式事务    → psycopg2 显式 commit/rollback（每次操作用完即关连接）

时间戳语义：created_at 由应用侧生成，**统一 UTC 文本**（time.gmtime，N-3：
此前 localtime 在容器=UTC、宿主直跑=北京 +8h，同一查询面混两种时区文本，
2026-10-05 实测 124 条 +8h 记录霸占 list 排序头）。list_since 的 cutoff
比较语义不变（同格式文本字典序）；查询面另加 created_at <= now(UTC) 天花板，
存量漂移行不参与排序头。
"""

from __future__ import annotations

import json
import os
import threading
import time
from contextlib import contextmanager
from typing import Any, Iterator

import psycopg2
import psycopg2.extras

from backend.config.database import OBS_DB_PG_CONFIG


def _utc_now_text() -> str:
    """created_at 单一口径：UTC 文本（写入与查询天花板同源）。"""
    return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())


def _utc_ceiling_text() -> str:
    """查询面时间天花板（N-3）：排比 created_at 晚于「现在」的存量漂移行
    （宿主直跑进程曾以本地 +8h 文本写入），不再霸占 ORDER BY 头部。"""
    return _utc_now_text()
from backend.infra.db import engine_for
from backend.observability.trace_store import _MAX_ROWS, TraceStore, _serialize_trace
from backend.shared.pg_identifier import pg_table_name
from backend.shared.logger import logger


class PostgresTraceStore(TraceStore):
    """trace_store 的 PostgreSQL 实现 — TraceStore 子类（isinstance 兼容）。

    db_path 参数保留但被忽略（签名兼容 SQLite 版调用方）；实际连接参数来自
    `OBS_DB_PG_CONFIG`（默认 agent_memory 库）。表名支持 `OBS_DB_PG_TABLE_PREFIX`
    前缀覆盖（测试隔离用）。
    """

    def __init__(self, db_path: str = "data/trace_store.db"):
        self._db_path = db_path  # 兼容保留，PG 模式下无意义
        self._lock = threading.Lock()
        self._table = pg_table_name("OBS_DB_PG_TABLE_PREFIX", "trace_store")
        self._init_db()

    # ---- 连接层（池化：从统一 Engine 借出，close 即归还，不再每操作建 TCP）----

    @contextmanager
    def _conn(self) -> Iterator[Any]:
        conn = engine_for(OBS_DB_PG_CONFIG).raw_connection()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _exec(self, conn: Any, sql: str, params: tuple = ()) -> Any:
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute(sql, params)
        return cur

    def _exec_scalar(self, conn: Any, sql: str, params: tuple = ()) -> Any:
        cur = conn.cursor()
        cur.execute(sql, params)
        return cur

    # ---- 建表（幂等，与 backend/sql/migrations/012_obs_trace_store_pg.sql 一致）----

    def _init_db(self):
        t = self._table
        with self._lock, self._conn() as conn:
            conn.cursor().execute(f"""
                CREATE TABLE IF NOT EXISTS {t} (
                    trace_id      TEXT PRIMARY KEY,
                    data          TEXT NOT NULL,
                    created_at    TEXT NOT NULL,
                    session_id    TEXT DEFAULT '',
                    status        TEXT DEFAULT '',
                    workflow_name TEXT DEFAULT '',
                    rejected      INTEGER DEFAULT 0,
                    duration_ms   INTEGER DEFAULT 0,
                    parent_id     TEXT
                )
            """)
            cur = conn.cursor()
            cur.execute(f"CREATE INDEX IF NOT EXISTS idx_{t}_created ON {t}(created_at DESC)")
            cur.execute(f"CREATE INDEX IF NOT EXISTS idx_{t}_session ON {t}(session_id)")
            cur.execute(f"CREATE INDEX IF NOT EXISTS idx_{t}_status ON {t}(status)")
            cur.execute(f"CREATE INDEX IF NOT EXISTS idx_{t}_rejected ON {t}(rejected)")

    # ---- 写入 ----

    def save(self, trace: Any):
        """持久化一条 trace。trace_id 重复时覆盖更新（语义同 SQLite 版）。"""
        try:
            data = _serialize_trace(trace)
            self.save_dict(data)
        except Exception as e:
            logger.warning(f"[TraceStore-PG] 持久化失败 {getattr(trace, 'id', '?')}: {e}")

    def save_dict(self, data: dict):
        try:
            trace_id = data.get("id", "")
            if not trace_id:
                return
            json_str = json.dumps(data, ensure_ascii=False, default=str)
            # 统一 UTC 文本（N-3）：localtime 在宿主直跑进程是 +8h 本地时间，
            # 与容器 UTC 写入混排导致查询面排序污染；UTC 单一口径 + 查询面
            # 天花板（_utc_ceiling）双防御。
            now = _utc_now_text()
            rejection = (data.get("metadata") or {}).get("rejection") or {}
            rejected_flag = 1 if (rejection.get("rejected")
                                  or data.get("status") == "rejected") else 0

            with self._lock, self._conn() as conn:
                self._exec(
                    conn,
                    f"""INSERT INTO {self._table}
                       (trace_id, data, created_at, session_id, status, workflow_name,
                        rejected, duration_ms, parent_id)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                       ON CONFLICT (trace_id) DO UPDATE SET
                         data = EXCLUDED.data, created_at = EXCLUDED.created_at,
                         session_id = EXCLUDED.session_id, status = EXCLUDED.status,
                         workflow_name = EXCLUDED.workflow_name,
                         rejected = EXCLUDED.rejected, duration_ms = EXCLUDED.duration_ms,
                         parent_id = EXCLUDED.parent_id""",
                    (trace_id, json_str, now,
                     data.get("session_id", ""), data.get("status", ""),
                     data.get("workflow_name", ""), rejected_flag,
                     int(data.get("duration_ms") or 0), data.get("parent_id")),
                )
                # 定期清理旧数据（语义同 SQLite 版 _MAX_ROWS）
                count = self._exec_scalar(
                    conn, f"SELECT COUNT(*) FROM {self._table}").fetchone()[0]
                if count > _MAX_ROWS:
                    conn.cursor().execute(
                        f"DELETE FROM {self._table} WHERE trace_id IN "
                        f"(SELECT trace_id FROM {self._table} "
                        f"ORDER BY created_at ASC LIMIT %s)",
                        (count - _MAX_ROWS + 100,),
                    )
        except Exception as e:
            logger.warning(f"[TraceStore-PG] save_dict 失败 {data.get('id', '?')}: {e}")

    # ---- 查询 ----

    def iter_before(self, cutoff: str, *, limit: int = 5000) -> list[dict]:
        """列出 created_at < cutoff 的 trace（留存清理用），返回含 trace_id 的原始 dict。

        cutoff 格式: "2026-09-05 00:00:00"（本地时间文本，与写入同构）。
        与 list/list_since 不同：本方法服务于清理路径，**不剥离字段、
        不吞行**——JSON 解析失败的行也要参与判定（trace_id 原样返回，
        data 置空 dict 由调用方按非敏感处理）。
        """
        with self._lock, self._conn() as conn:
            rows = self._exec(
                conn,
                f"SELECT trace_id, data, created_at FROM {self._table} "
                f"WHERE created_at < %s ORDER BY created_at ASC LIMIT %s",
                (cutoff, limit),
            ).fetchall()
        out: list[dict] = []
        for r in rows:
            try:
                d = json.loads(r["data"]) if r["data"] else {}
            except Exception:
                d = {}
            d["trace_id"] = r["trace_id"]
            d["_created_at"] = r["created_at"]
            out.append(d)
        return out

    def delete_by_ids(self, trace_ids: list[str]) -> int:
        """按 trace_id 批量删除，返回删除行数（留存清理用；空列表返回 0）。"""
        if not trace_ids:
            return 0
        with self._lock, self._conn() as conn:
            cur = self._exec(
                conn,
                f"DELETE FROM {self._table} WHERE trace_id = ANY(%s)",
                (list(trace_ids),),
            )
            return cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0

    def get(self, trace_id: str) -> dict | None:
        try:
            with self._lock, self._conn() as conn:
                row = self._exec(
                    conn,
                    f"SELECT data FROM {self._table} WHERE trace_id = %s",
                    (trace_id,),
                ).fetchone()
            if row:
                return json.loads(row["data"])
        except Exception as e:
            logger.warning(f"[TraceStore-PG] 读取失败 {trace_id}: {e}")
        return None

    def latest_trace_ids_by_upload(
        self, upload_ids: list[str], tenant_id: str,
    ) -> dict[str, str]:
        """按上传任务标签回查知识索引 Trace，只返回当前租户的 Trace ID。"""
        wanted = list(dict.fromkeys(str(item).strip() for item in upload_ids if item))
        tenant = str(tenant_id or "").strip()
        if not wanted or not tenant:
            return {}
        try:
            with self._lock, self._conn() as conn:
                rows = self._exec(
                    conn,
                    f"""SELECT trace_id,
                               data::jsonb #>> '{{tags,upload_id}}' AS upload_id
                        FROM {self._table}
                        WHERE workflow_name = %s
                          AND data::jsonb #>> '{{tags,tenant_id}}' = %s
                          AND data::jsonb #>> '{{tags,upload_id}}' = ANY(%s)
                        ORDER BY created_at DESC""",
                    ("knowledge_index", tenant, wanted),
                ).fetchall()
            result: dict[str, str] = {}
            for row in rows:
                upload_id = str(row.get("upload_id") or "")
                trace_id = str(row.get("trace_id") or "")
                if upload_id in wanted and trace_id:
                    result.setdefault(upload_id, trace_id)
            return result
        except Exception as e:
            logger.warning("[TraceStore-PG] 上传 Trace 回查失败: %s", e)
            return {}

    def list_children(self, parent_id: str, limit: int = 50,
                      *, tenant_id: str | None = None) -> list[dict]:
        """按既有 parent_id 列查询子 Trace，供详情页恢复跨服务 Trace 关系。

        安全（2026-10-10 管理端/API 主题）：**必须带租户作用域**。子 Trace
        同样含 prompt/answer 与 session 标识，若只按 parent_id 过滤，持有
        任一父 Trace 的调用者就能枚举出其他租户的子 Trace —— 父 Trace 会
        沦为越权发现子 ID 的跳板。tenant_id 为 None 表示调用方未声明租户，
        此时返回空集（不得降级为「不过滤」）。
        """
        if not parent_id:
            return []
        if not tenant_id:
            # 未声明租户 → 不做无作用域查询；上层按不可见处理。
            return []
        try:
            with self._lock, self._conn() as conn:
                rows = self._exec(
                    conn,
                    f"SELECT data FROM {self._table} WHERE parent_id = %s "
                    "ORDER BY created_at DESC LIMIT %s",
                    (parent_id, max(1, min(int(limit), 200))),
                ).fetchall()
            children: list[dict] = []
            for row in rows:
                try:
                    data = json.loads(row["data"]) if row.get("data") else {}
                except Exception:
                    continue
                if not (data.get("id") or data.get("trace_id")):
                    continue
                tags = data.get("tags")
                child_tenant = ""
                if isinstance(tags, dict):
                    child_tenant = str(tags.get("tenant_id") or "").strip()
                # 租户严格相等才返回；跨租户子 Trace 一律不可见。
                if child_tenant != str(tenant_id).strip():
                    continue
                children.append(data)
            return children
        except Exception as e:
            logger.warning(f"[TraceStore-PG] 子 Trace 查询失败 {parent_id}: {e}")
            return []

    def list(self, limit: int = 20) -> list[dict]:
        """最近 N 条 trace 摘要（不包含 spans 详情）。

        N-3：created_at <= UTC 天花板——未来时间戳（时钟漂移脏行）沉底，
        不霸占排序头。
        """
        try:
            with self._lock, self._conn() as conn:
                rows = self._exec(
                    conn,
                    f"SELECT data FROM {self._table} "
                    f"WHERE created_at <= %s ORDER BY created_at DESC LIMIT %s",
                    (_utc_ceiling_text(), limit),
                ).fetchall()
            result = []
            for r in rows:
                try:
                    d = json.loads(r["data"])
                    d.pop("spans", None)
                    result.append(d)
                except Exception:
                    logger.debug("[TraceStore-PG] 行 JSON 解析失败（跳过脏数据）")
            return result
        except Exception as e:
            logger.warning(f"[TraceStore-PG] list 失败: {e}")
            return []

    def list_ids_by_session_id(
        self, session_id: str, *, limit: int = 500,
    ) -> list[str]:
        """按稳定会话 ID 列出 Trace，供客服跨请求生命周期对账。"""
        session = (session_id or "").strip()
        if not session:
            return []
        try:
            with self._lock, self._conn() as conn:
                rows = self._exec(
                    conn,
                    f"SELECT trace_id FROM {self._table} "
                    "WHERE created_at <= %s AND ("
                    "session_id = %s OR COALESCE("
                    "data::jsonb -> 'tags' -> "
                    "'customer_service_session_ids', '[]'::jsonb"
                    ") @> %s::jsonb) "
                    "ORDER BY created_at DESC LIMIT %s",
                    (
                        _utc_ceiling_text(),
                        session,
                        json.dumps([session]),
                        max(1, min(int(limit), _MAX_ROWS)),
                    ),
                ).fetchall()
            return [str(row["trace_id"]) for row in rows]
        except Exception as e:
            logger.warning(
                "[TraceStore-PG] session Trace 查询失败: %s",
                type(e).__name__,
            )
            return []

    def list_with_spans(self, limit: int = 20) -> list[dict]:
        """最近 N 条完整 Trace，一次查询返回 spans，避免逐条 get 的 N+1 查询。"""
        try:
            with self._lock, self._conn() as conn:
                rows = self._exec(
                    conn,
                    f"SELECT data FROM {self._table} "
                    f"WHERE created_at <= %s ORDER BY created_at DESC LIMIT %s",
                    (_utc_ceiling_text(), limit),
                ).fetchall()
            result = []
            for row in rows:
                try:
                    data = json.loads(row["data"])
                except Exception:
                    logger.debug("[TraceStore-PG] 完整 Trace JSON 解析失败（跳过脏数据）")
                    continue
                if isinstance(data, dict):
                    result.append(data)
            return result
        except Exception as e:
            logger.warning(f"[TraceStore-PG] list_with_spans 失败: {e}")
            return []

    def list_since(self, cutoff_iso: str, *, only_rejected: bool = False,
                   limit: int = 1000) -> list[dict]:
        """列出 created_at >= cutoff 的 trace（Evidence Gate 反向驱动用）。

        cutoff_iso 格式: "2026-08-03 12:00:00"（本地时间文本，与写入同构）。
        """
        try:
            sql = (f"SELECT data, created_at FROM {self._table} "
                   f"WHERE created_at >= %s AND created_at <= %s ")
            if only_rejected:
                sql += "AND rejected = 1 "
            sql += f"ORDER BY created_at DESC LIMIT %s"
            with self._lock, self._conn() as conn:
                rows = self._exec(
                    conn, sql, (cutoff_iso, _utc_ceiling_text(), max(limit, 5000))).fetchall()
            result = []
            for r in rows:
                try:
                    d = json.loads(r["data"])
                except Exception:
                    continue
                if only_rejected:
                    # 兼容判定（与 SQLite 版一致）：列缺失时回退 JSON 判定
                    rej = (d.get("metadata") or {}).get("rejection") or {}
                    if not rej.get("rejected") and d.get("status") != "rejected":
                        continue
                d.pop("spans", None)
                result.append(d)
                if len(result) >= limit:
                    break
            return result
        except Exception as e:
            logger.warning(f"[TraceStore-PG] list_since 失败: {e}")
            return []
