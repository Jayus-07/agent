export function formatEvaluationRunCost(
  amount: number | string | null | undefined,
  currency: string | null | undefined,
): string {
  if (amount === null || amount === undefined) return '未归因'
  return `${amount} ${currency?.trim() || '币种未知'}`
}


function percent(value: unknown): string | null {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 && value <= 1
    ? new Intl.NumberFormat('zh-CN', { style: 'percent', maximumFractionDigits: 1 }).format(value)
    : null
}

export function formatEvaluationGateReason(value: unknown): string {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) {
    return '此项原因未提供可显示的说明。'
  }
  const reason = value as Record<string, unknown>
  if (reason.code === 'min_pass_rate') {
    const actual = percent(reason.actual)
    const required = percent(reason.required)
    return actual && required ? `通过率为 ${actual}，未达到要求的 ${required}。` : '通过率未达到该方案的门槛。'
  }
  if (reason.code === 'minimum_valid_samples') {
    return '有效用例数量不足，请检查数据集和本轮执行结果。'
  }
  if (reason.code === 'security_hard_veto') {
    return '有安全用例未通过，请查看逐题结果。'
  }
  if (reason.code === 'incomplete_results' || reason.code === 'invalid_run') {
    return '本轮结果不完整，不能用于发布判断。请检查逐题结果。'
  }
  return '该条件未通过，请查看逐题结果。'
}


type OutcomeBadge = { text: string; tone: 'good' | 'bad' | 'warn' | 'blue' | 'gray' }

export function evaluationExecutionStatus(status: string, invalidReason?: string | null): OutcomeBadge {
  switch (status) {
    case 'completed': return { text: '执行完成', tone: 'gray' }
    case 'failed': return invalidReason === 'timeout'
      ? { text: '执行超时', tone: 'warn' }
      : { text: '执行失败', tone: 'bad' }
    case 'cancelled': return { text: '已取消', tone: 'gray' }
    case 'blocked': return { text: '未执行（已阻断）', tone: 'warn' }
    case 'queued': return { text: '排队中', tone: 'blue' }
    case 'preparing': return { text: '准备中', tone: 'blue' }
    case 'running': return { text: '运行中', tone: 'blue' }
    case 'aggregating': return { text: '汇总中', tone: 'blue' }
    default: return { text: '状态待确认', tone: 'gray' }
  }
}

export function evaluationGateStatus(jobStatus: string, verdict?: string | null): OutcomeBadge {
  if (jobStatus !== 'completed') return { text: '尚未判定', tone: 'gray' }
  if (verdict === 'PASS') return { text: '达标', tone: 'good' }
  if (verdict === 'FAIL') return { text: '不达标', tone: 'bad' }
  if (verdict === 'INVALID') return { text: '结果无效', tone: 'warn' }
  return { text: '尚未判定', tone: 'gray' }
}

export function evaluationCaseStatus(status: string): OutcomeBadge {
  switch (status) {
    case 'pass': return { text: '达标', tone: 'good' }
    case 'fail': return { text: '不达标', tone: 'bad' }
    case 'error': return { text: '执行失败', tone: 'warn' }
    case 'skip': return { text: '未执行（跳过）', tone: 'gray' }
    default: return { text: '状态待确认', tone: 'gray' }
  }
}

export function evaluationEmptyResult(jobStatus: string, invalidReason?: string | null): string {
  switch (jobStatus) {
    case 'failed': return invalidReason === 'timeout'
      ? '运行执行超时。超时前没有已完成题目；这次没有最终质量裁决。'
      : '运行在生成逐题结果前失败。返回执行记录可重试；这次没有有效的质量结论。'
    case 'cancelled': return '运行已取消，没有生成逐题结果。'
    case 'blocked': return '运行未开始，没有生成逐题结果。请先检查方案和运行条件。'
    case 'completed': return '本次执行已结束，但没有逐题结果可查看。'
    default: return '尚未产出逐题结果，运行期间会自动更新。'
  }
}
