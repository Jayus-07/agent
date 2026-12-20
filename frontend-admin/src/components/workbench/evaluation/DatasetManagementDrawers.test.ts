import { describe, expect, it } from 'vitest'
import type { EvaluationV2Candidate } from '@/api/evaluation'
import { evidenceClaimFromSearchResult, evidenceClaimsForReview, latestApprovedCandidates, ragGeneratedDatasetIdentity, sqlCandidateExpected, upsertEvidenceClaim } from './DatasetManagementDrawers'

function candidate(id: string, caseId: string, caseRevision: number, createdAt: string): EvaluationV2Candidate {
  return {
    candidate_id: id,
    payload_json: { verified_case_revision: caseRevision },
    review_status: 'approved',
    revision: 1,
    promoted_case_id: caseId,
    promoted_case_revision: caseRevision,
    created_by: 'qa-user',
    created_at: createdAt,
  }
}

describe('发布题集版本时选择每个用例的最新审核修订', () => {
  it('同一用例只带入最高修订，不把重复候选发布成重复 case_id', () => {
    const rows = [
      candidate('older', 'case-a', 1, '2026-12-01T00:00:00Z'),
      candidate('case-b', 'case-b', 1, '2026-12-02T00:00:00Z'),
      candidate('newer', 'case-a', 2, '2026-12-03T00:00:00Z'),
    ]

    expect(latestApprovedCandidates(rows).map(item => [item.candidate_id, item.promoted_case_revision])).toEqual([
      ['newer', 2],
      ['case-b', 1],
    ])
  })

  it('跳过尚未转成正式用例修订的候选', () => {
    const draft = { ...candidate('draft', 'case-a', 1, '2026-12-01T00:00:00Z'), promoted_case_id: null }

    expect(latestApprovedCandidates([draft])).toEqual([])
  })
})

describe('RAG 混合生成的题集归属', () => {
  it('同一知识库生成多批时使用稳定题集标识，不同知识库分开归档', () => {
    const first = ragGeneratedDatasetIdentity('kb-rag-test-01')
    const laterBatch = ragGeneratedDatasetIdentity('kb-rag-test-01')
    const otherLibrary = ragGeneratedDatasetIdentity('kb-rag-test-02')

    expect(laterBatch).toEqual(first)
    expect(first.datasetKey).toMatch(/^ragkb_kb-rag-test-01_[0-9a-f]{16}$/)
    expect(first.datasetKey.length).toBeLessThanOrEqual(64)
    expect(first.datasetKey).not.toBe(otherLibrary.datasetKey)
    expect(first.datasetName).toContain('RAG生成候选')
    expect(first.description).toContain('快照')
    expect(first.description).toContain('原文证据')
  })
})

describe('RAG 原文核验证据定位', () => {
  it('将检索返回的片段锚点一起带入核验引用，避免重叠文本无法唯一定位', () => {
    expect(evidenceClaimFromSearchResult({
      kb_id: 'qa-synth-test',
      doc_id: '8ec429fe14',
      doc_version: 'd16caf533f374c98',
      title: '收款说明',
      snippet: '银行最多可能需要 5 天',
      content: '银行最多可能需要 5 天才能入账。',
      score: 10,
      chunk_id: '8ec429fe14_17',
      chunk_index: 17,
    })).toEqual({
      kb_id: 'qa-synth-test',
      doc_id: '8ec429fe14',
      doc_version: 'd16caf533f374c98',
      quote: '银行最多可能需要 5 天才能入账。',
      anchor_id: '8ec429fe14_17',
    })
  })

  it('把稳定锚点继续带到正式审核请求，避免提交时丢失片段定位', () => {
    expect(evidenceClaimsForReview([{
      kb_id: 'qa-synth-test',
      doc_id: '8ec429fe14',
      doc_version: 'd16caf533f374c98',
      quote: '银行最多可能需要 5 天才能入账。',
      anchor_id: '8ec429fe14_17',
    }])).toEqual([{
      kb_id: 'qa-synth-test',
      doc_id: '8ec429fe14',
      doc_version: 'd16caf533f374c98',
      quote: '银行最多可能需要 5 天才能入账。',
      anchor_id: '8ec429fe14_17',
    }])
  })

  it('同文同引文再次从快照检索时，用带版本指纹的结果补齐原始候选引用', () => {
    const original = {
      kb_id: 'rag_eval_kb',
      doc_id: 'UF-03-02',
      doc_version: '',
      quote: '年假申请须经审批。',
    }
    const searched = evidenceClaimFromSearchResult({
      kb_id: 'rag_eval_kb',
      doc_id: 'UF-03-02',
      doc_version: 'generation-6',
      title: 'faq_only.md',
      snippet: '年假申请须经审批。',
      content: '年假申请须经审批。',
      score: 1,
      chunk_id: 'UF-03-02_0',
      chunk_index: 0,
      snapshot_id: 'a'.repeat(24),
      source_file: 'faq_only.md',
      source_content_hash: 'b'.repeat(64),
    })

    expect(upsertEvidenceClaim([original], searched)).toEqual([searched])
    expect(evidenceClaimsForReview(upsertEvidenceClaim([original], searched))[0]).toMatchObject({
      snapshot_id: 'a'.repeat(24),
      source_file: 'faq_only.md',
      source_content_hash: 'b'.repeat(64),
      anchor_id: 'UF-03-02_0',
    })
  })
})

describe('SQL 已核验候选的标准答案展示数据', () => {
  it('优先使用人工核验值，并保留未被覆盖的实际目标表', () => {
    const item = {
      ...candidate('sql', 'sql-case', 1, '2026-12-03T00:00:00Z'),
      payload_json: {
        proposed_facts: [{ gold_sql: 'SELECT 1', expected_tables: ['orders'] }],
        verified_expected: { gold_sql: 'SELECT COUNT(*) FROM orders' },
      },
    }

    expect(sqlCandidateExpected(item)).toEqual({
      goldSql: 'SELECT COUNT(*) FROM orders',
      expectedTables: ['orders'],
    })
  })

  it('缺字段时返回空值供界面明确显示未提供，不编造标准答案', () => {
    expect(sqlCandidateExpected(candidate('sql-empty', 'sql-case', 1, '2026-12-03T00:00:00Z'))).toEqual({
      goldSql: '',
      expectedTables: [],
    })
  })
})
