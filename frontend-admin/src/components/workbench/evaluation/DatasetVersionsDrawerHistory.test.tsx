import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { evaluationService, type EvaluationV2Candidate, type EvaluationV2CandidateReviewRecord, type EvaluationV2Dataset } from '@/api/evaluation'
import { DatasetVersionsDrawer } from './DatasetManagementDrawers'

const dataset = {
  dataset_id: 'dataset-rag-synthetic-1',
  dataset_key: 'synthetic_rag_eval_kb_mwdws5xw',
  name: '合成 RAG 验收题集',
  domain: 'rag',
} as EvaluationV2Dataset

const rejectedCandidate = {
  candidate_id: 'candidate-rag-rejected-qa-001',
  source_kind: 'document_synthesized',
  review_status: 'rejected',
  revision: 1,
  promoted_case_id: null,
  promoted_case_revision: null,
  created_by: 'qa-admin',
  created_at: '2026-12-11T00:00:00Z',
  payload_json: {
    input: { query: '采购金额超过一万元的相关要求是什么？' },
    metadata: { dataset_key: dataset.dataset_key },
  },
} as EvaluationV2Candidate

const reviewRecord = {
  annotation_id: 'annotation-reject-001',
  candidate_revision: 1,
  reviewer_id: 'qa-admin',
  verdict: 'rejected',
  changed_fields: {},
  evidence_json: [],
  rationale: '原件哈希缺失，无法确认唯一来源；候选证据混入无关制度段落，暂不纳入正式题集。',
  created_at: '2026-12-11T00:01:00Z',
} as EvaluationV2CandidateReviewRecord

let container: HTMLDivElement
let root: Root

beforeEach(() => {
  ;(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true
})

afterEach(async () => {
  if (root) await act(async () => root.unmount())
  document.body.innerHTML = ''
  vi.restoreAllMocks()
})

async function flushEffects() {
  for (let index = 0; index < 4; index += 1) {
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })
  }
}

it('刷新后可从题集审核历史打开拒绝原因和原始候选修订', async () => {
  vi.spyOn(evaluationService, 'listV2DatasetVersions').mockResolvedValue([])
  vi.spyOn(evaluationService, 'listV2Candidates').mockImplementation(async status => (
    status === 'rejected' ? [rejectedCandidate] : []
  ))
  const readReviews = vi.spyOn(evaluationService, 'listV2CandidateReviews').mockResolvedValue([reviewRecord])

  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)

  await act(async () => {
    root.render(<DatasetVersionsDrawer dataset={dataset} canManage onClose={vi.fn()} onConfigure={vi.fn()} onChanged={vi.fn()} />)
  })
  await flushEffects()

  const openHistory = [...container.querySelectorAll('button')].find(button => button.textContent === '查看审核历史')
  expect(openHistory).toBeDefined()
  await act(async () => { openHistory?.click() })
  await flushEffects()

  expect(container.textContent).toContain('采购金额超过一万元的相关要求是什么？')
  expect(container.textContent).toContain('已拒绝')
  expect(container.textContent).toContain('未生成正式用例修订')

  const openReview = container.querySelector<HTMLButtonElement>(`button[aria-label="查看审核记录 ${rejectedCandidate.candidate_id}"]`)
  expect(openReview).not.toBeNull()
  await act(async () => { openReview?.click() })
  await flushEffects()

  expect(readReviews).toHaveBeenCalledWith(rejectedCandidate.candidate_id)
  expect(container.textContent).toContain('审核时的候选修订：r1')
  expect(container.textContent).toContain(reviewRecord.rationale)
})
