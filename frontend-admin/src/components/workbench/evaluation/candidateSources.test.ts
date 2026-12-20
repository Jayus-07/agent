import { describe, expect, it } from 'vitest'
import type { EvaluationV2Candidate } from '@/api/evaluation'
import { candidateSourceLabel, isTraceCandidate } from './candidateSources'

function candidate(overrides: Partial<EvaluationV2Candidate> = {}): EvaluationV2Candidate {
  return {
    candidate_id: 'candidate-1',
    payload_json: {},
    review_status: 'in_review',
    revision: 1,
    created_by: 'qa-user',
    created_at: '2026-12-11T00:00:00Z',
    ...overrides,
  }
}

describe('评测候选来源展示', () => {
  it('同一条 Trace 候选即使创建方式是手工，也统一显示为失败 Trace', () => {
    const row = candidate({
      source_kind: 'manual',
      payload_json: {
        source_ref: { trace_id: '32fff57bc584' },
        metadata: { source: 'production_trace', trace_status: 'error' },
      },
    })

    expect(isTraceCandidate(row)).toBe(true)
    expect(candidateSourceLabel(row)).toBe('失败 Trace')
  })

  it('没有 Trace 来源的手工候选仍显示为手工新增', () => {
    const row = candidate({ source_kind: 'manual', payload_json: { input: { query: '测试问题' } } })

    expect(isTraceCandidate(row)).toBe(false)
    expect(candidateSourceLabel(row)).toBe('手工新增')
  })
})
