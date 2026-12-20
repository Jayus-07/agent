/**
 * 可观测性业务 API：traces / metrics / resources / alerts / graph
 *
 * 数据源：FastAPI `/api/observability/*`（见 backend/app/api/routes/observability.py）
 * DTO 映射：后端 `_to_trace_dto` / `_to_span_dto` 已经做了字段名映射
 *   (span_id → id, model str → {name, provider}, 派生 duration_ratio/children/llm_call)，
 *   前端直接使用 TraceRecord/Span 类型即可。
 */
import { request } from "@/lib/fetcher";
import type { TraceFilterOptions, TraceRecord } from "@/types/trace";

// ── CS 灰度质量报告 ───────────────────────────────────

export interface CSVariantSummary {
  total: number;
  route_consistency: number | null;
  route_n?: number;
  fallback_rate: number | null;
  handoff_rate: number | null;
  handoff_by_reason: Record<string, number>;
  p50_ms: number | null;
  p95_ms: number | null;
  avg_ms: number | null;
}

export interface CSQualityReport {
  window_hours: number;
  generated_at: string;
  total_cs_traces: number;
  by_variant: Record<string, CSVariantSummary>;
  alerts: { severity: "warning" | "error"; type: string; message: string }[];
}

/** GET /observability/cs-quality?hours=N — CS 灰度质量聚合报告 */
export async function getCsQualityReport(hours = 24): Promise<CSQualityReport | null> {
  try {
    return await request<CSQualityReport>(`/api/observability/cs-quality?hours=${hours}`);
  } catch {
    return null; // 端点不可用/未升级时静默降级，卡片显示占位
  }
}

// ── Traces ────────────────────────────────────────────

export interface TraceListQuery {
  limit?: number;
  offset?: number;
  workflowName?: string;
  hasTag?: string;
  hasTool?: string;
  source?: string;
  status?: string;
  since?: string;
  until?: string;
  excludeRunning?: boolean;
  model?: string;
  kbId?: string;
  query?: string;
  evalDomain?: 'rag' | 'sql' | 'cs' | 'travel' | 'planner' | 'e2e' | 'agent';
}

export interface TraceListPage {
  traces: TraceRecord[];
  total: number;
  offset: number;
  limit: number;
  has_more: boolean;
  retention_limit: number;
  facets?: TraceFilterOptions;
}

/** GET /observability/traces — 服务端授权、筛选、分页后的 Trace 列表。 */
export async function listTracesPage(options: TraceListQuery = {}): Promise<TraceListPage> {
  const params = new URLSearchParams({
    limit: String(options.limit ?? 50),
    offset: String(options.offset ?? 0),
  });
  const values: Array<[string, string | undefined]> = [
    ["workflow_name", options.workflowName],
    ["has_tag", options.hasTag],
    ["has_tool", options.hasTool],
    ["source", options.source],
    ["status", options.status],
    ["since", options.since],
    ["until", options.until],
    ["model", options.model],
    ["kb_id", options.kbId],
    ["query", options.query],
    ["eval_domain", options.evalDomain],
  ];
  values.forEach(([key, value]) => { if (value) params.set(key, value) });
  if (options.excludeRunning) params.set("exclude_running", "true");
  const data = await request<TraceListPage>(`/api/observability/traces?${params.toString()}`);
  return { ...data, traces: data.traces || [] };
}

/** 兼容旧消费者的最近 N 条列表包装，保留原签名和最多 200 条约束。 */
export async function listTraces(
  limit = 50,
  workflowName?: string,
  hasTag?: string,
  hasTool?: string,
  source?: string,
): Promise<TraceRecord[]> {
  const page = await listTracesPage({ limit, workflowName, hasTag, hasTool, source });
  return page.traces;
}

export interface AuthorizedTraceStats {
  total: number;
  total_24h: number;
  counts: Record<"success" | "failed" | "error" | "degraded" | "partial" | "timeout" | "cancelled" | "rejected" | "unknown", number>;
  running_count: number;
  success_rate: number;
  avg_duration_ms: number;
  p50_duration_ms: number;
  p95_duration_ms: number;
  error_count: number;
  total_cost_usd: number;
  sources: { travel: number; cs: number; ai_assistant: number };
  /** 业务域分布（2026-10-30 P2 收尾）：classify_trace_source 单一事实源，
   *  含空串「其他」桶；errors 只认 error/failed 终态 */
  by_domain: Record<string, { total: number; errors: number }>;
  window_hours: number;
  records_considered: number;
  retention_limit: number;
  observed_at: string;
}

/** GET /observability/traces/stats — 时间窗聚合统计（StatsBar 下沉后端） */
export async function getTraceStats(
  hours = 24,
  workflowName?: string,
): Promise<AuthorizedTraceStats> {
  const params = new URLSearchParams({ hours: String(hours) });
  if (workflowName) params.set("workflow_name", workflowName);
  return await request(`/api/observability/traces/stats?${params.toString()}`);
}

/** GET /observability/traces/active — 当前活跃 trace（answer_preview 为空 = 未完成） */
export async function listActiveTraces(): Promise<TraceRecord[]> {
  try {
    const data = await request<{ traces: TraceRecord[] }>("/api/observability/traces/active");
    return data.traces || [];
  } catch (e) {
    throw new Error(`listActiveTraces failed: ${(e as Error).message}`);
  }
}

/** GET /observability/traces/{id} — 单条 trace 完整详情（包含 spans 树） */
export async function getTraceDetail(id: string): Promise<TraceRecord | null> {
  try {
    return await request<TraceRecord>(`/api/observability/traces/${encodeURIComponent(id)}`);
  } catch (e) {
    // 404 → null（让页面走"不存在"分支）；其它错误抛出
    const status = (e as { status?: number }).status;
    if (status === 404) return null;
    throw e;
  }
}

export interface HealthProbe {
  available?: boolean
  latency_ms?: number
}

export interface SystemHealthSnapshot {
  /** Unix 秒；后端以 15 秒进程内缓存复用同一快照。 */
  collected_at?: number
  db?: HealthProbe & { active_connections?: number; open_tasks?: number }
  redis?: {
    db0?: HealthProbe
    broker?: HealthProbe & { queues?: Record<string, number> }
    result?: HealthProbe
    queues?: Record<string, number>
  }
  worker?: {
    available?: boolean
    online_count?: number
    workers?: { active_tasks?: number }[]
  }
  tasks?: { available?: boolean }
}

export interface DegradationAlertEvent {
  timestamp?: unknown
  level?: unknown
  code?: unknown
}

export interface DegradationAlertsResponse {
  alerts: DegradationAlertEvent[]
  total: number
}

/** GET /observability/alerts — 管理员可见的降级事件日志尾部。 */
export async function getDegradationAlerts(limit = 300): Promise<DegradationAlertsResponse> {
  const data = await request<DegradationAlertsResponse>(
    '/api/observability/alerts?limit=' + String(limit),
  )
  return {
    alerts: Array.isArray(data.alerts) ? data.alerts : [],
    total: Number.isFinite(data.total) ? data.total : 0,
  }
}

export interface SkillHealthEntry {
  name: unknown
  type: unknown
  total: unknown
  success: unknown
  error: unknown
  skipped: unknown
  neutral: unknown
  real_errors: unknown
  retries: unknown
  avg_duration_ms: unknown
  success_rate: unknown
  last_error_kind: unknown
  last_error?: unknown
}

export interface SkillHealthResponse {
  skills: SkillHealthEntry[]
  trace_window: number
}

/** GET /observability/skill-health — 复用既有 Skill/节点聚合统计。 */
export async function getSkillHealth(limit = 300): Promise<SkillHealthResponse> {
  const data = await request<SkillHealthResponse>(
    '/api/observability/skill-health?limit=' + String(limit),
  )
  return {
    skills: Array.isArray(data.skills) ? data.skills : [],
    trace_window: Number.isFinite(data.trace_window) ? data.trace_window : limit,
  }
}
/** GET /observability/system-health — 服务端管理员守卫下的 DB/Redis/Worker/任务只读快照。 */
export function getSystemHealth(): Promise<SystemHealthSnapshot> {
  return request<SystemHealthSnapshot>('/api/observability/system-health')
}

// ── Token 用量看板 ──────────────────────────────────────

export interface TokenUsageTotals {
  /** 费用与计价分类口径；前端只展示版本 2 的费用结果。 */
  cost_classification_version?: number
  requests: number
  calls: number
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  cached_tokens: number
  reasoning_tokens: number
  /** 被价格服务标为未计价的调用数；不把未知成本当作零成本。 */
  unpriced_calls?: number
  /** 历史账本没有计价状态的调用数。 */
  missing_cost_status_calls?: number
  /** 价格表未匹配、只能回退到模型目录估价的调用数。 */
  unverified_price_calls?: number
  price_unknown_calls?: number
  /** 金额未知调用数；不含已单独分类的套餐和本地调用。 */
  unknown_cost_calls?: number
  estimated_calls?: number
  /** 依据可追溯供应商公开价补算的历史调用数。 */
  historically_estimated_calls?: number
  /** 运行时曾使用目录回退价的历史调用数。 */
  registry_fallback_calls?: number
  /** 调用发生时供应商配置为本地计费的次数。 */
  local_cost_calls?: number
  /** 本地调用有记录，但 Token 数为 0 的次数。 */
  local_usage_missing_calls?: number
  /** 订阅套餐的 Token 用量；人民币金额需由套餐 AFP/账单明细补齐。 */
  subscription_cost_calls?: number
  /** 按量精确计价的调用数（与估算、本地、套餐、未知互斥）。 */
  exact_calls?: number
  exact_cost_cny?: number
  estimated_cost_cny?: number
  /** deprecated（Billing V2 前混算语义）：不再作为展示口径 */
  cost_usd: number
  /** 记账本位币（CNY）合计：V2 行取 billed_cost_cny，唯一展示主口径（2026-10-07） */
  cost_cny: number
}

export interface TokenUsageDaily {
  day: string
  calls: number
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  /** deprecated（混算语义） */
  cost_usd: number
  /** 记账本位币（CNY）：唯一展示主口径（2026-10-07） */
  cost_cny: number
  exact_calls?: number
  unknown_cost_calls?: number
  estimated_calls?: number
  historically_estimated_calls?: number
  local_cost_calls?: number
  subscription_cost_calls?: number
  estimated_cost_cny?: number
}

export interface TokenUsageByModel {
  provider: string
  model: string
  calls: number
  requests: number
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  cached_tokens: number
  reasoning_tokens: number
  unpriced_calls?: number
  missing_cost_status_calls?: number
  unverified_price_calls?: number
  price_unknown_calls?: number
  unknown_cost_calls?: number
  estimated_calls?: number
  historically_estimated_calls?: number
  registry_fallback_calls?: number
  local_cost_calls?: number
  local_usage_missing_calls?: number
  subscription_cost_calls?: number
  exact_calls?: number
  exact_cost_cny?: number
  estimated_cost_cny?: number
  /** deprecated（混算语义） */
  cost_usd: number
  /** 记账本位币（CNY）：唯一展示主口径（2026-10-07） */
  cost_cny: number
}

export interface TokensSummary {
  days: number
  totals: TokenUsageTotals
  daily: TokenUsageDaily[]
  models: TokenUsageByModel[]
}

/** GET /observability/tokens/summary?days=N&component=X — Token 用量看板聚合（近 N 天） */
export async function getTokensSummary(days = 7, component?: string): Promise<TokensSummary> {
  const p = new URLSearchParams({ days: String(days) });
  if (component && component !== "all") p.set("component", component);
  return await request<TokensSummary>(`/api/observability/tokens/summary?${p.toString()}`);
}

export interface TokenCallRow {
  ts: string
  trace_id: string
  session_id: string
  component: string  // llm | embedding | rerank
  model: string
  provider: string
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  cached_tokens: number
  reasoning_tokens: number
  /** deprecated：原生 USD 金额（Billing V2），仅审计用 */
  cost_usd: number
  /** 记账本位币（CNY）：唯一展示主口径（2026-10-07） */
  cost_cny?: number | null
  cost_status?: string
  pricing_source?: string
  /** 管理端安全展示口径；旧账本保留原始字段供排查。 */
  cost_display_status?: string
  cost_display_source?: string
  usage_source?: string
  billing_schema_version?: number
  price_version?: string
  duration_ms: number
  finish_reason: string
}

/** GET /observability/tokens/calls — 调用明细（分页，最新在前） */
export async function getTokensCalls(
  days = 7,
  opts: { model?: string; component?: string; limit?: number; offset?: number } = {},
): Promise<{ calls: TokenCallRow[]; total: number }> {
  const p = new URLSearchParams({ days: String(days) });
  if (opts.model) p.set("model", opts.model);
  if (opts.component && opts.component !== "all") p.set("component", opts.component);
  p.set("limit", String(opts.limit ?? 20));
  p.set("offset", String(opts.offset ?? 0));
  return await request(`/api/observability/tokens/calls?${p.toString()}`);
}

// ── 网关安全（APISIX 认证拒绝 / 限流，数据源 Prometheus 只读代理） ──

export interface GatewayAuthReasonRow {
  reason: string
  count: number
}

export interface GatewayAuthCodeRow {
  code: string
  count: number
}

export interface GatewayAuthMetrics {
  available: boolean
  window_hours: number
  error?: string
  total_denied?: number
  denied_by_reason?: GatewayAuthReasonRow[]
  would_deny_by_reason?: GatewayAuthReasonRow[]
  status_codes?: GatewayAuthCodeRow[]
  denied_series?: { ts: number; value: number }[]
}

/** GET /observability/gateway-auth?hours=N — Prometheus 不可达时 available=false（显式降级） */
export async function getGatewayAuthMetrics(hours = 6): Promise<GatewayAuthMetrics> {
  return await request<GatewayAuthMetrics>(`/api/observability/gateway-auth?hours=${hours}`);
}

// ── 网关访问审计明细（APISIX → Redis Streams → ai.gateway_access_logs）──

export interface GatewayAccessLogRow {
  ts: string
  client_ip: string
  user_id: string
  /** auth.users 回显的用户名（user_id 非纯数字时为 null，前端回退显示 user_id） */
  username: string | null
  auth_type: string
  trace_id: string
  method: string
  uri: string
  query: string
  status: number
  bytes: number
  duration_ms: number
  ua: string
}

export interface GatewayAccessLogs {
  available: boolean
  window_hours: number
  error?: string
  total?: number
  logs?: GatewayAccessLogRow[]
}

export interface GatewayAccessLogQuery {
  hours?: number
  userId?: string
  ip?: string
  path?: string
  /** true：仅 4xx/5xx（安全审计默认视角；后端排序恒为异常优先） */
  abnormalOnly?: boolean
  /** true：包含 /health 心跳与 /observability 自引用（默认排除防自膨胀） */
  includeNoise?: boolean
  limit?: number
  offset?: number
}

/** GET /observability/gateway-access-logs — 表未建/PG 不可达时 available=false（显式降级） */
export async function getGatewayAccessLogs(q: GatewayAccessLogQuery): Promise<GatewayAccessLogs> {
  const sp = new URLSearchParams()
  if (q.hours != null) sp.set("hours", String(q.hours))
  if (q.userId) sp.set("user_id", q.userId)
  if (q.ip) sp.set("ip", q.ip)
  if (q.path) sp.set("path", q.path)
  if (q.abnormalOnly) sp.set("abnormal_only", "true")
  if (q.includeNoise) sp.set("include_noise", "true")
  sp.set("limit", String(q.limit ?? 100))
  sp.set("offset", String(q.offset ?? 0))
  return await request<GatewayAccessLogs>(`/api/observability/gateway-access-logs?${sp.toString()}`)
}
