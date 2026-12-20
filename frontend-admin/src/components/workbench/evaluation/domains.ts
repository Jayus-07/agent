/**
 * 评测域定义与归堆规则（唯一事实源）。
 *
 * 评测中心按域组织发起与历史记录；域映射不做数据库迁移，前端按
 * prompt_key 前缀 / 记录 module 字段归堆（评测中心改造批次 1）。
 * evaluation.* 等评测器 Prompt 是工具类 key，与其余未登记业务 key
 * 一起归编排智能体（agent）域兜底。
 */

export type EvalDomain = 'rag' | 'sql' | 'cs' | 'travel' | 'planner' | 'e2e' | 'agent'
export type DomainFilter = EvalDomain | 'all'
export const ALL_DOMAIN: DomainFilter = 'all'

export const EVAL_DOMAINS: ReadonlyArray<{ key: EvalDomain; label: string }> = [
  { key: 'rag', label: 'RAG' },
  { key: 'sql', label: 'SQL' },
  { key: 'cs', label: '客服' },
  { key: 'travel', label: '旅游' },
  { key: 'planner', label: 'Planner / Tool' },
  { key: 'e2e', label: '企业助手 E2E' },
  { key: 'agent', label: '历史兼容资产' },
]

/**
 * 评测中心模块导航：知识问答（RAG）、SQL、客服、旅游四个日常模块。
 * Planner / Tool 与企业助手 E2E 已按产品决定移除入口；其类型保留用于
 * 历史记录归堆（domainLabel/traceToDomain），不作为可进入的模块。
 */
export const EVAL_MODULES = EVAL_DOMAINS.filter(item => !['agent', 'planner', 'e2e'].includes(item.key))

/** 历史记录/Trace 归堆仍认识的域；planner、e2e 仅用于归堆，不在导航出现。 */
export const NAV_HIDDEN_DOMAINS: ReadonlyArray<EvalDomain> = ['planner', 'e2e']

const DOMAIN_LABELS = Object.fromEntries(
  EVAL_DOMAINS.map(item => [item.key, item.label]),
) as Record<EvalDomain, string>

export function domainLabel(domain: EvalDomain): string {
  return DOMAIN_LABELS[domain]
}

const PREFIX_RULES: ReadonlyArray<{ prefix: string; domain: EvalDomain }> = [
  { prefix: 'rag.', domain: 'rag' },
  { prefix: 'sql.', domain: 'sql' },
  { prefix: 'customer_service.', domain: 'cs' },
  { prefix: 'travel.', domain: 'travel' },
  { prefix: 'planner.', domain: 'planner' },
  { prefix: 'router.tool_selector', domain: 'planner' },
  { prefix: 'tool.', domain: 'planner' },
  { prefix: 'e2e.', domain: 'e2e' },
]

/** 被测 prompt_key → 域；评测器与其余业务 key 归编排智能体域兜底。 */
export function promptKeyToDomain(key: string | null | undefined): EvalDomain {
  const value = (key || '').trim()
  if (!value) return 'agent'
  const hit = PREFIX_RULES.find(rule => value.startsWith(rule.prefix))
  return hit ? hit.domain : 'agent'
}

const MODULE_RULES: ReadonlyArray<{ module: string; domain: EvalDomain }> = [
  { module: 'rag', domain: 'rag' },
  { module: 'sql', domain: 'sql' },
  { module: 'cs', domain: 'cs' },
  { module: 'customer_service', domain: 'cs' },
  { module: 'travel', domain: 'travel' },
  { module: 'travel-provider', domain: 'travel' },
  { module: 'planner', domain: 'planner' },
  { module: 'tool', domain: 'planner' },
  { module: 'e2e', domain: 'e2e' },
]

/** 记录 module（CLI 台账 / V2 方案）→ 域；未知值归编排智能体域兜底。 */
export function moduleToDomain(module: string | null | undefined): EvalDomain {
  const value = (module || '').trim()
  if (!value) return 'agent'
  const hit = MODULE_RULES.find(rule => value === rule.module)
  return hit ? hit.domain : 'agent'
}

/** URL ?domain= 参数合法性校验。 */
export function isDomainFilter(value: string | null | undefined): value is DomainFilter {
  if (value === ALL_DOMAIN) return true
  return EVAL_DOMAINS.some(item => item.key === value)
}
