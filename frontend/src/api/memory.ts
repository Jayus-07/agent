/**
 * 记忆 / 会话业务 API
 *
 * 这一层不吞错：失败时抛 ApiError（由 lib/fetcher.ts 抛出），由调用方决定
 * 是展示错误态还是降级。历史教训：这里曾用 catch { return [] } 把 PostgreSQL
 * 认证失败降级成空数组，UI 显示"暂无记录"，真因只能去翻 PG 服务端日志。
 */
import { request } from "@/lib/fetcher";
import type { SQLResultSet, Source } from '@/lib/types'

export interface SessionMeta {
  session_id: string;
  title: string;
  message_count: number;
  created_at: string | null;
  updated_at: string | null;
  /** Agent 工作上下文摘要，JSON 字符串（无上下文时为 null） */
  context_summary?: string | null;
}

export interface SessionPage {
  sessions: SessionMeta[];
  total: number;
  has_more: boolean;
}

export const SESSION_PAGE_SIZE = 10;
const MEMORY_BASE = "/api/memory/agent";

/** GET /memory/agent/sessions — 列出主助手会话 */
export async function listSessions(): Promise<SessionMeta[]> {
  const data = await request<{ sessions: SessionMeta[] }>(`${MEMORY_BASE}/sessions`);
  return data.sessions || [];
}

/** GET /memory/agent/sessions — 分页读取主助手历史会话 */
export async function listSessionsPage(
  limit = SESSION_PAGE_SIZE,
  before?: string,
  beforeSessionId?: string,
): Promise<SessionPage> {
  const params = new URLSearchParams({ limit: String(limit) });
  if (before) params.set("before", before);
  if (beforeSessionId) params.set("before_session_id", beforeSessionId);
  return request<SessionPage>(`${MEMORY_BASE}/sessions?${params.toString()}`);
}

/** 画像记忆条目（memory_records active 行的只读投影） */
export interface ProfileMemory {
  memory_type: string;
  content: string;
  created_at: string | null;
}

/** GET /memory/agent/profile — 列出当前用户的主助手画像记忆（长期记忆，仅本人） */
export async function listProfileMemories(limit = 50): Promise<ProfileMemory[]> {
  const data = await request<{ records: ProfileMemory[] }>(
    `${MEMORY_BASE}/profile?limit=${limit}`,
  );
  return data.records || [];
}

/** GET /memory/agent/sessions/{id} — 获取会话消息 */
type StoredSessionMessage = {
  id?: string | number
  failure_status?: string
  role: string
  content: string
  created_at?: string | null
  sql_results?: SQLResultSet[]
  sources?: Source[]
  answer_status?: string
  confidence?: number
  reply_source?: string
}

export async function getSessionMessages(
  sessionId: string,
): Promise<StoredSessionMessage[]> {
  const data = await request<{ messages: StoredSessionMessage[] }>(
    `${MEMORY_BASE}/sessions/${encodeURIComponent(sessionId)}`,
  );
  return data.messages || [];
}

/** DELETE /memory/agent/sessions/{id} — 删除会话；会话不存在时后端返回 404（抛 ApiError） */
export async function deleteMemorySession(sessionId: string): Promise<boolean> {
  const data = await request<{ ok: boolean }>(`${MEMORY_BASE}/sessions/${encodeURIComponent(sessionId)}`, {
    method: "DELETE",
  });
  return data.ok === true;
}

/** PATCH /memory/agent/sessions/{id} — 重命名会话；会话不存在时后端返回 404（抛 ApiError） */
export async function renameMemorySession(sessionId: string, title: string): Promise<boolean> {
  const data = await request<{ ok: boolean }>(`${MEMORY_BASE}/sessions/${encodeURIComponent(sessionId)}`, {
    method: "PATCH",
    body: JSON.stringify({ title }),
  });
  return data.ok === true;
}
