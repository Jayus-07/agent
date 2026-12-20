import { describe, expect, it } from 'vitest'
import { evaluationCaseStatus, evaluationEmptyResult, evaluationExecutionStatus, evaluationGateStatus, formatEvaluationGateReason, formatEvaluationRunCost } from './evaluationRunFormatting'

describe('formatEvaluationRunCost', () => {
  it('没有账单归因时显示未归因，不显示 0', () => {
    expect(formatEvaluationRunCost(null, null)).toBe('未归因')
    expect(formatEvaluationRunCost(undefined, undefined)).toBe('未归因')
  })

  it('保留真实零费用和币种', () => {
    expect(formatEvaluationRunCost(0, 'USD')).toBe('0 USD')
    expect(formatEvaluationRunCost('0.12500000', 'CNY')).toBe('0.12500000 CNY')
  })
})


describe('formatEvaluationGateReason', () => {
  it('shows measured and required rates as readable percentages', () => {
    expect(formatEvaluationGateReason({ code: 'min_pass_rate', actual: 0, required: 1 }))
      .toMatch(/0%.*100%/)
  })
  it('does not expose unknown internal fields in the user view', () => {
    expect(formatEvaluationGateReason({ code: 'unknown_internal', debug: 'private SQL' }))
      .not.toMatch(/unknown_internal|private SQL|\{/)
  })
})


describe('evaluation outcome labels', () => {
  it('separates a completed evaluation that missed the threshold from execution failure', () => {
    expect(evaluationExecutionStatus('completed')).toEqual({ text: '执行完成', tone: 'gray' })
    expect(evaluationGateStatus('completed', 'FAIL').text).toBe('不达标')
    expect(evaluationExecutionStatus('failed').text).toBe('执行失败')
    expect(evaluationGateStatus('failed', 'FAIL').text).toBe('尚未判定')
    expect(evaluationGateStatus('completed', 'INVALID').text).toBe('结果无效')
    expect(evaluationExecutionStatus('failed', 'timeout').text).toBe('执行超时')
    expect(evaluationGateStatus('failed', 'INVALID').text).toBe('尚未判定')
  })

  it('distinguishes error, skipped and quality failures, and explains terminal empty results', () => {
    expect(['error', 'skip', 'fail'].map(s => evaluationCaseStatus(s).text))
      .toEqual(['执行失败', '未执行（跳过）', '不达标'])
    expect(evaluationEmptyResult('failed')).not.toContain('自动更新')
    expect(evaluationEmptyResult('failed', 'timeout')).toContain('执行超时')
    expect(evaluationEmptyResult('blocked')).toContain('未开始')
    expect(evaluationEmptyResult('running')).toContain('自动更新')
  })
})
