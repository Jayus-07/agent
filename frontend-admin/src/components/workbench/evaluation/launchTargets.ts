/**
 * 一页发起的评测对象与执行方式语义（唯一事实源）。
 *
 * 对象 = V2 Runner 实际登记的模块（backend/evaluation_v2/capabilities.py），
 * 不虚构未实现的产品 Agent；方式说明按 runner 代码事实区分「检索调用 /
 * 生成调用 / 在线判分」，不冒充模型质量。
 */

export interface LaunchTarget {
  id: string
  label: string
  /** 是否支持选择在线方式；非 RAG 只能离线规则校验。 */
  onlineCapable: boolean
  /** 固定方式说明（非在线对象展示）。 */
  fixedModeText: string
}

export const EVAL_LAUNCH_TARGETS: readonly LaunchTarget[] = [
  { id: 'rag', label: 'RAG 检索问答', onlineCapable: true, fixedModeText: '' },
  {
    id: 'sql',
    label: 'SQL 数据查询',
    onlineCapable: false,
    fixedModeText: '离线规则校验（不调用模型：按已发布 Golden 规则断言，产出契约通过/失败与审计留痕；不是模型生成质量评分）',
  },
  {
    id: 'cs',
    label: '客服对话',
    onlineCapable: false,
    fixedModeText: '离线规则校验（不调用模型：按已发布 Golden 契约断言路由与话术规则；不代表线上客服生成质量）',
  },
  {
    id: 'travel',
    label: '旅游行程',
    onlineCapable: false,
    fixedModeText: '离线模拟评测（不调用真实地图供应商与付费出站；按离线 Golden 断言行程规划契约）',
  },
  {
    id: 'travel-provider',
    label: '旅游供应商',
    onlineCapable: false,
    fixedModeText: '离线模拟评测（不调用真实供应商：按离线 Golden 断言 Provider 状态契约）',
  },
  {
    id: 'e2e',
    label: '端到端工作流',
    onlineCapable: false,
    fixedModeText: '离线规则校验（不调用模型：按已发布 Golden 断言工作流路由与终态）',
  },
]

export function launchTargetLabel(id: string): string {
  return EVAL_LAUNCH_TARGETS.find(item => item.id === id)?.label || '未登记对象'
}

export function launchTarget(id: string): LaunchTarget | undefined {
  return EVAL_LAUNCH_TARGETS.find(item => item.id === id)
}

/** RAG 方式选项：检索/生成/在线判分三层调用如实区分；默认离线，在线必须显式选择。 */
export const RAG_LAUNCH_MODES: ReadonlyArray<{ value: string; label: string }> = [
  { value: 'offline', label: '离线（不启用在线判分）' },
  { value: 'semantic', label: '在线 · 自研指标判分（显式选择）' },
  { value: 'ragas', label: '在线 · RAGAS 判分（显式选择）' },
  { value: 'self+ragas', label: '在线 · 自研 + RAGAS 判分（显式选择）' },
]

export const RAG_MODE_CALL_NOTE =
  '调用说明：检索链路必用本地嵌入/重排模型（离线也如此）；本方案含答案生成绑定，会逐题调用生成模型作答；' +
  '只有显式选择的在线方式才会额外启用在线判分，不会自动切换或回退在线。'

/** SQL 等离线对象的固定语义：契约校验不是质量评测（Runner 对这些模块的裁决恒为 INVALID 留痕）。 */
export const CONTRACT_NOTE =
  '门禁语义：契约校验运行的服务端裁决为「留痕（INVALID = 非质量评测）」，用于验证对象按规则执行，不给出质量分。'
