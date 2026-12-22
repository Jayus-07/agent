import type { EvaluationV2Candidate } from '@/api/evaluation'

const SOURCE_LABELS: Record<string, string> = {
  document_synthesized: '知识库生成',
  import: '文件导入',
  trace: '失败 Trace',
  feedback: '业务反馈',
  manual: '手工新增',
  legacy: '历史迁移',
}

function record(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : {}
}

/** 列表和详情统一识别由 Trace 回流的候选。 */
export function isTraceCandidate(candidate: EvaluationV2Candidate): boolean {
  const payload = record(candidate.payload_json)
  const metadata = record(payload.metadata)
  const sourceRef = record(payload.source_ref)
  return candidate.source_kind === 'trace'
    || metadata.source === 'production_trace'
    || Boolean(sourceRef.trace_id || metadata.trace_id)
}

/** Trace 来源优先于创建方式，避免同一条记录列表与详情显示不一致。 */
export function candidateSourceLabel(candidate: EvaluationV2Candidate): string {
  const kind = isTraceCandidate(candidate) ? 'trace' : candidate.source_kind
  return SOURCE_LABELS[kind || ''] || '来源未标注'
}
