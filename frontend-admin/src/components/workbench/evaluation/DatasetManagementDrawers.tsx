'use client'

import { useEffect, useMemo, useState } from 'react'
import { AlertTriangle, ArrowDownToLine, Check, FileCheck2, Plus, RotateCcw, Sparkles, Upload } from 'lucide-react'
import {
  evaluationService,
  type EvaluationV2Candidate,
  type EvaluationV2CandidateReviewRecord,
  type EvaluationV2Dataset,
  type EvaluationV2DatasetVersion,
  type EvaluationV2EvidenceClaim,
  type EvaluationV2EvaluatorVersion,
  type ProjectDatasetSource,
} from '@/api/evaluation'
import { createIdempotencyKey } from '@/api/client'
import { evaluationAssets, type EvaluationTask, type ImportManifest, type RagasQueryCounts, type RagasQueryType } from '@/api/evaluation-assets'
import { listKbAuthority, type KbAuthorityItem } from '@/api/knowledge'
import { atLeast } from '@/lib/auth'
import { EVAL_MODULES, moduleToDomain, type DomainFilter } from './domains'
import { candidateSourceLabel, isTraceCandidate } from './candidateSources'
import { Badge, Card, ctl, ctlGhost, ctlPrimary, Drawer, Empty, Pagination, StatusBadge, TableWrap, Td, Th, timeShort } from './proto/evalUi'

const QUERY_TYPES: RagasQueryType[] = ['single_hop_specific', 'multi_hop_abstract', 'multi_hop_specific']
const QUERY_LABELS: Record<RagasQueryType, string> = {
  single_hop_specific: '单跳具体',
  multi_hop_abstract: '多跳抽象',
  multi_hop_specific: '多跳具体',
}
const QUERY_HINTS: Record<RagasQueryType, string> = {
  single_hop_specific: '答案可由一段证据直接支持',
  multi_hop_abstract: '跨多段原文归纳主题',
  multi_hop_specific: '组合多段事实回答具体问题',
}
const QUALITY_CHECKS = [
  ['question_clear_and_non_duplicate', '问题清楚且没有重复'],
  ['answer_facts_supported', '答案中的事实有原文支持'],
  ['required_facts_complete', '必需事实足以判断答案'],
  ['evidence_covers_answer', '证据覆盖答案的关键事实'],
  ['query_type_matches_reasoning', '题型与实际推理步骤一致'],
] as const
type QualityCheckKey = typeof QUALITY_CHECKS[number][0]
type EvidenceClaim = {
  kb_id?: string
  doc_id?: string
  doc_version?: string
  quote?: string
  anchor_id?: string
  snapshot_id?: string
  source_file?: string
  source_content_hash?: string
}
type EvidenceSearchItem = {
  doc_id: string
  doc_version?: string
  title: string
  snippet: string
  content: string
  score: number
  kb_id: string
  chunk_id?: string
  chunk_index?: number
  snapshot_id?: string
  source_file?: string
  source_content_hash?: string
}

export function evidenceClaimFromSearchResult(item: EvidenceSearchItem): EvidenceClaim {
  return {
    kb_id: item.kb_id,
    doc_id: item.doc_id,
    doc_version: String(item.doc_version || ''),
    quote: item.content || item.snippet,
    anchor_id: item.chunk_id,
    snapshot_id: item.snapshot_id,
    source_file: item.source_file,
    source_content_hash: item.source_content_hash,
  }
}

export function evidenceClaimsForReview(items: EvidenceClaim[]): EvaluationV2EvidenceClaim[] {
  return items.map(item => ({
    kb_id: String(item.kb_id || ''),
    doc_id: String(item.doc_id || ''),
    doc_version: String(item.doc_version || ''),
    quote: String(item.quote || ''),
    ...(item.anchor_id ? { anchor_id: item.anchor_id } : {}),
    ...(item.snapshot_id ? { snapshot_id: item.snapshot_id } : {}),
    ...(item.source_file ? { source_file: item.source_file } : {}),
    ...(item.source_content_hash ? { source_content_hash: item.source_content_hash } : {}),
  }))
}

export function upsertEvidenceClaim(items: EvidenceClaim[], claim: EvidenceClaim): EvidenceClaim[] {
  const matchingIndex = items.findIndex(item => item.doc_id === claim.doc_id && item.quote === claim.quote)
  if (matchingIndex < 0) return [...items, claim]
  return items.map((item, index) => index === matchingIndex ? claim : item)
}

type CandidateReviewState = {
  behavior: 'answer' | 'refuse'
  refusalReason: 'no_evidence' | 'permission_denied'
  reference: string
  facts: string
  expectedJson: string
  goldSql: string
  expectedTables: string
  shouldReject: boolean
  expectedStatus: string
  rationale: string
  checks: Partial<Record<QualityCheckKey, boolean>>
  bindings: Record<number, number[]>
  snapshotId: string
}
type BatchProgress = {
  key: string
  kbName: string
  datasetKey: string
  datasetName: string
  datasetDescription: string
  index: number
  total: number
  count: number
  status: string
  taskId?: string
  progress?: string
  error?: string
}

function splitList(value: string): string[] {
  return value.split(/[\n,，]/).map(item => item.trim()).filter(Boolean)
}

function presetCounts(total: number): RagasQueryCounts {
  if (total === 10) return { single_hop_specific: 5, multi_hop_abstract: 3, multi_hop_specific: 2 }
  if (total === 20) return { single_hop_specific: 10, multi_hop_abstract: 5, multi_hop_specific: 5 }
  return { single_hop_specific: 3, multi_hop_abstract: 1, multi_hop_specific: 1 }
}

function sumCounts(counts: RagasQueryCounts): number {
  return QUERY_TYPES.reduce((sum, type) => sum + counts[type], 0)
}

function distributeCounts(kbIds: string[], counts: RagasQueryCounts): Map<string, RagasQueryCounts> {
  const result = new Map(kbIds.map(id => [id, { single_hop_specific: 0, multi_hop_abstract: 0, multi_hop_specific: 0 }]))
  let cursor = 0
  for (const type of QUERY_TYPES) {
    const base = Math.floor(counts[type] / Math.max(1, kbIds.length))
    let remaining = counts[type] % Math.max(1, kbIds.length)
    kbIds.forEach(id => { result.get(id)![type] = base })
    while (remaining > 0 && kbIds.length) {
      const id = kbIds[cursor % kbIds.length]
      result.get(id)![type] += 1
      cursor += 1
      remaining -= 1
    }
  }
  return result
}

function splitBatches(counts: RagasQueryCounts): RagasQueryCounts[] {
  const remaining = { ...counts }
  const result: RagasQueryCounts[] = []
  while (sumCounts(remaining) > 0) {
    const batch: RagasQueryCounts = { single_hop_specific: 0, multi_hop_abstract: 0, multi_hop_specific: 0 }
    for (const type of QUERY_TYPES) {
      const add = Math.min(remaining[type], 5 - sumCounts(batch))
      batch[type] += add
      remaining[type] -= add
      if (sumCounts(batch) === 5) break
    }
    result.push(batch)
  }
  return result
}

function nextMinorVersion(version?: string): string {
  const match = /^(\d+)\.(\d+)\.(\d+)$/.exec(version || '')
  return match ? `${match[1]}.${Number(match[2]) + 1}.0` : '1.0.0'
}

function candidatePayload(candidate: EvaluationV2Candidate): Record<string, any> {
  return (candidate.payload_json || {}) as Record<string, any>
}

export function sqlCandidateExpected(candidate: EvaluationV2Candidate): { goldSql: string; expectedTables: string[] } {
  const payload = candidatePayload(candidate)
  const proposed = Array.isArray(payload.proposed_facts) ? payload.proposed_facts[0] : null
  const verified = payload.verified_expected && typeof payload.verified_expected === 'object'
    ? payload.verified_expected
    : null
  const expected = { ...(proposed || {}), ...(verified || {}) } as Record<string, unknown>
  return {
    goldSql: typeof expected.gold_sql === 'string' ? expected.gold_sql : '',
    expectedTables: Array.isArray(expected.expected_tables)
      ? expected.expected_tables.filter((item): item is string => typeof item === 'string' && item.trim().length > 0)
      : [],
  }
}

/** 同一知识库的生成结果归到稳定题集；换批次不再新建空壳题集。 */
export function ragGeneratedDatasetIdentity(kbId: string): { datasetKey: string; datasetName: string; description: string } {
  const normalized = kbId.trim()
  const slug = normalized.toLowerCase().replace(/[^a-z0-9_-]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 40) || 'kb'
  let hashA = 0x811c9dc5
  let hashB = 0x9e3779b9
  for (let index = 0; index < normalized.length; index += 1) {
    const code = normalized.charCodeAt(index)
    hashA = Math.imul(hashA ^ code, 0x01000193)
    hashB = Math.imul(hashB ^ (code + index), 0x85ebca6b)
  }
  const suffix = `${(hashA >>> 0).toString(16).padStart(8, '0')}${(hashB >>> 0).toString(16).padStart(8, '0')}`
  return {
    datasetKey: `ragkb_${slug}_${suffix}`,
    datasetName: `RAG生成候选 · ${slug} · ${suffix.slice(0, 6)}`,
    description: `知识库标识 ${kbId} 的 Ragas 混合生成候选集。各题保留自己的知识库、快照、原文证据和生成任务来源。`,
  }
}

export function CreateDatasetDialog({ domain, initialKey = '', initialName = '', initialDescription = '', onClose, onCreated }: {
  domain: DomainFilter
  initialKey?: string
  initialName?: string
  initialDescription?: string
  onClose: () => void
  onCreated: (dataset: EvaluationV2Dataset) => void
}) {
  const [key, setKey] = useState(initialKey)
  const [name, setName] = useState(initialName)
  const [module, setModule] = useState<Exclude<DomainFilter, 'all' | 'agent'>>(domain !== 'all' && domain !== 'agent' ? domain : 'rag')
  const [description, setDescription] = useState(initialDescription)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const submit = async () => {
    if (!key.trim() || !name.trim()) return
    setBusy(true); setError('')
    try {
      const dataset = await evaluationService.createV2Dataset({ dataset_key: key.trim(), name: name.trim(), domain: module, description: description.trim() })
      onCreated(dataset)
    } catch (cause) { setError(cause instanceof Error ? cause.message : '新建题集失败') }
    finally { setBusy(false) }
  }
  return <Drawer open title="新建管理端题集" subtitle="先建题集，再导入或生成候选；空题集不能直接运行。" onClose={onClose} footer={<div className="flex justify-end gap-2"><button type="button" className={ctl} disabled={busy} onClick={onClose}>取消</button><button type="button" className={ctlPrimary} disabled={busy || !key.trim() || !name.trim()} onClick={() => void submit()}>{busy ? '创建中…' : '创建题集'}</button></div>}>
    <div className="space-y-4">
      <label className="block space-y-1 text-xs text-text-secondary">题集名称<input aria-label="题集名称" value={name} onChange={event => setName(event.target.value)} maxLength={160} className={`${ctl} w-full`} placeholder="例如：企业制度 RAG 验收集" /></label>
      <label className="block space-y-1 text-xs text-text-secondary">唯一标识<input aria-label="唯一标识" value={key} onChange={event => setKey(event.target.value)} maxLength={64} className={`${ctl} w-full font-mono`} placeholder="例如：rag-enterprise-core" /></label>
      {domain === 'all' && <label className="block space-y-1 text-xs text-text-secondary">所属模块<select aria-label="题集模块" value={module} onChange={event => setModule(event.target.value as Exclude<DomainFilter, 'all' | 'agent'>)} className={`${ctl} w-full`}>{EVAL_MODULES.map(item => <option key={item.key} value={item.key}>{item.label}</option>)}</select></label>}
      <label className="block space-y-1 text-xs text-text-secondary">用途说明<textarea aria-label="用途说明" value={description} onChange={event => setDescription(event.target.value)} maxLength={2000} rows={3} className={`${ctl} w-full`} placeholder="说明资料范围、题目覆盖面或验收用途" /></label>
      {error && <p role="alert" className="rounded-md border border-red-200 bg-red-50 p-2.5 text-xs text-red-800">{error}</p>}
    </div>
  </Drawer>
}

export function ImportDatasetDialog({ domain, datasets, initialDatasetId = '', initialFile = null, projectSource: initialProjectSource = null, onClose, onImported }: {
  domain: DomainFilter
  datasets: EvaluationV2Dataset[]
  initialDatasetId?: string
  initialFile?: File | null
  projectSource?: ProjectDatasetSource | null
  onClose: () => void
  onImported: (result: { candidate_count: number }) => void
}) {
  const [datasetId, setDatasetId] = useState(initialDatasetId)
  const [file, setFile] = useState<File | null>(initialFile)
  const [projectSource, setProjectSource] = useState<ProjectDatasetSource | null>(initialProjectSource)
  const [preview, setPreview] = useState<Awaited<ReturnType<typeof evaluationService.previewV2Import>> | null>(null)
  const [skipErrors, setSkipErrors] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const targets = datasets.filter(item => domain === 'all' || moduleToDomain(item.domain) === domain)
  const selectedDataset = targets.find(item => item.dataset_id === datasetId) || null
  const validCount = preview?.valid_count ?? Math.max(0, (preview?.case_count || 0) - (preview?.errors.length || 0))
  const schema = selectedDataset?.domain === 'rag' ? 'rag-eval/1.0' : 'evaluation-v2/1.0'
  const manifest: ImportManifest | null = selectedDataset ? {
    schema_version: schema,
    dataset_key: selectedDataset.dataset_key,
    name: selectedDataset.name,
    version: projectSource?.version || '1.0.0',
    module: selectedDataset.domain,
  } : null

  const validate = async () => {
    if (!file || !manifest) return
    setBusy(true); setError(''); setPreview(null)
    try { setPreview(await evaluationService.previewV2Import(file, manifest)) }
    catch (cause) { setError(cause instanceof Error ? cause.message : '文件预检失败') }
    finally { setBusy(false) }
  }

  const importCandidates = async () => {
    if (!file || !manifest || !preview || (!preview.valid && !(skipErrors && validCount > 0))) return
    setBusy(true); setError('')
    try {
      const result = await evaluationService.importV2Candidates(file, manifest, createIdempotencyKey(), { skipErrors: !preview.valid && skipErrors })
      onImported(result)
    } catch (cause) { setError(cause instanceof Error ? cause.message : '导入候选失败') }
    finally { setBusy(false) }
  }

  return <Drawer open title="导入题集候选" subtitle="先检查文件，再提交到所选题集的待核验队列；导入不会直接发布。" onClose={onClose} width="max-w-3xl" footer={<div className="flex flex-wrap justify-between gap-2"><button type="button" className={ctlGhost} disabled={busy} onClick={() => void evaluationService.downloadImportTemplate(selectedDataset?.domain || (domain === 'all' ? 'rag' : domain), selectedDataset?.domain === 'rag' || domain === 'rag' ? 'jsonl' : 'csv')}>下载对应模板</button><div className="flex gap-2"><button type="button" className={ctl} disabled={busy} onClick={onClose}>关闭</button>{!preview ? <button type="button" className={ctlPrimary} disabled={busy || !datasetId || !file} onClick={() => void validate()}>{busy ? '检查中…' : '检查文件'}</button> : <button type="button" className={ctlPrimary} disabled={busy || !preview || (!preview.valid && !(skipErrors && validCount > 0))} onClick={() => void importCandidates()}>{busy ? '导入中…' : '导入到待核验'}</button>}</div></div>}>
    <div className="space-y-4">
      {targets.length === 0 ? <div className="rounded-md border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">当前模块还没有管理端题集，请先新建题集，再导入用例。</div> : <label className="block space-y-1 text-xs text-text-secondary">导入到哪个管理端题集<select aria-label="导入目标题集" value={datasetId} onChange={event => { setDatasetId(event.target.value); setPreview(null) }} className={`${ctl} w-full`}><option value="">选择一个题集</option>{targets.map(item => <option key={item.dataset_id} value={item.dataset_id}>{item.name} · {item.dataset_key}</option>)}</select></label>}
      {projectSource && file?.name === projectSource.filename && <p className="rounded-md border border-accent/20 bg-accent/5 p-2.5 text-[11px] leading-5 text-text-secondary">来源：仓库项目题集 {projectSource.dataset_id} v{projectSource.version} · {file.name}<br />内容指纹：<span className="break-all font-mono">{projectSource.content_hash}</span><br />题目会先进入待核验候选，人工核对后才能发布运行。</p>}
      <label className="block space-y-1 text-xs text-text-secondary">{file ? `题集文件 · ${file.name}` : '题集文件'}<input aria-label="选择题集文件" type="file" accept=".jsonl,.csv,.json" onChange={event => { setFile(event.target.files?.[0] || null); setProjectSource(null); setPreview(null); setError('') }} className="block w-full rounded-md border border-border-subtle bg-surface-base px-3 py-2 text-xs text-text-secondary file:mr-3 file:rounded file:border-0 file:bg-bg-elevated file:px-2 file:py-1" /></label>
      <p className="text-[11px] leading-5 text-text-muted">文件里的问题、标准结果和证据会保留为候选材料。正式版本号由后续发布操作生成，不沿用导入文件里的版本号。</p>
      {preview && <section className="space-y-3 rounded-lg border border-border-subtle p-3" aria-label="导入预检结果">
        <div className="flex flex-wrap items-center gap-2"><Badge text={preview.valid ? '预检通过' : '发现错误'} tone={preview.valid ? 'good' : 'warn'} /><span className="text-xs text-text-secondary">解析 {preview.case_count} 条 · 合法 {validCount} 条 · 重复提醒 {preview.duplicates || 0} 条</span></div>
        <p className="text-[11px] text-text-muted">预检尚未写入候选。确认导入后才会创建待核验记录。</p>
        {preview.errors.length > 0 && <>
          <TableWrap minWidth={520}><thead className="bg-bg-elevated"><tr><Th>行号</Th><Th>字段</Th><Th>问题</Th></tr></thead><tbody className="divide-y divide-border-subtle">{preview.errors.slice(0, 20).map((item, index) => <tr key={`${item.line}:${item.field}:${index}`}><Td>{item.line}</Td><Td>{item.field}</Td><Td>{item.message}</Td></tr>)}</tbody></TableWrap>
          {preview.errors.length > 20 && <p className="text-[10px] text-text-muted">另有 {preview.errors.length - 20} 条错误未展开。</p>}
          {!preview.valid && validCount > 0 && <label className="flex items-start gap-2 text-xs text-text-secondary"><input type="checkbox" checked={skipErrors} onChange={event => setSkipErrors(event.target.checked)} /><span>我确认只导入 {validCount} 条合法行，跳过其余错误行。</span></label>}
        </>}
      </section>}
      {error && <p role="alert" className="rounded-md border border-red-200 bg-red-50 p-2.5 text-xs text-red-800">{error}</p>}
    </div>
  </Drawer>
}

export function GenerateRagasDialog({ onClose, onFinished }: { onClose: () => void; onFinished: () => void }) {
  const [libraries, setLibraries] = useState<KbAuthorityItem[]>([])
  const [targetDatasets, setTargetDatasets] = useState<EvaluationV2Dataset[]>([])
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set())
  const [search, setSearch] = useState('')
  const [counts, setCounts] = useState<RagasQueryCounts>(() => presetCounts(5))
  const [targetDatasetId, setTargetDatasetId] = useState('')
  const [batches, setBatches] = useState<BatchProgress[]>([])
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [finished, setFinished] = useState(false)

  useEffect(() => {
    let active = true
    Promise.all([listKbAuthority(), evaluationService.listV2Datasets(200)]).then(([result, datasets]) => {
      if (!active) return
      setLibraries(result.knowledge_bases.filter(item => item.active && item.audience === 'test' && !item.alias_for && !item.deprecated && item.doc_count > 0))
      const ragDatasets = datasets.filter(item => item.status === 'active' && item.domain === 'rag')
      setTargetDatasets(ragDatasets)
      const manualPools = ragDatasets.filter(item => item.name === 'RAG 人工错题集')
      setTargetDatasetId(manualPools.length === 1 ? manualPools[0].dataset_id : '')
    }).catch(cause => { if (active) setError(cause instanceof Error ? cause.message : '读取评测知识库或目标题集失败') })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [])

  const visibleLibraries = libraries.filter(item => `${item.name} ${item.kb_id}`.toLowerCase().includes(search.trim().toLowerCase()))
  const selectedLibraries = libraries.filter(item => selectedIds.has(item.kb_id))
  const selectedTargetDataset = targetDatasets.find(item => item.dataset_id === targetDatasetId)
  const allocations = useMemo(() => distributeCounts(selectedLibraries.map(item => item.kb_id), counts), [selectedLibraries, counts])
  const total = sumCounts(counts)
  const multiHopCount = counts.multi_hop_abstract + counts.multi_hop_specific
  const canAllocate = Boolean(selectedTargetDataset) && total > 0 && total <= 20 && selectedLibraries.length > 0 && selectedLibraries.length <= multiHopCount
  const plannedTaskCount = selectedLibraries.reduce((sum, item) => {
    const amount = sumCounts(allocations.get(item.kb_id) || { single_hop_specific: 0, multi_hop_abstract: 0, multi_hop_specific: 0 })
    return sum + Math.ceil(amount / 5)
  }, 0)

  const runGeneration = async () => {
    if (busy || !canAllocate || !selectedTargetDataset) return
    setBusy(true); setError(''); setFinished(false)
    const plan = selectedLibraries.flatMap(library => {
      const libraryCounts = allocations.get(library.kb_id) || presetCounts(5)
      const libraryTotal = sumCounts(libraryCounts)
      if (!libraryTotal) return []
      const chunks = splitBatches(libraryCounts)
      return chunks.map((chunk, index) => ({
        key: `${library.kb_id}:${index + 1}`, kbName: library.name, datasetKey: selectedTargetDataset.dataset_key, datasetName: selectedTargetDataset.name, datasetDescription: selectedTargetDataset.description,
        index: index + 1, total: chunks.length, count: sumCounts(chunk), queryCounts: chunk,
        datasetQueryCounts: libraryCounts, status: '等待提交',
      }))
    })
    setBatches(plan)

    const update = (key: string, patch: Partial<BatchProgress>) => setBatches(current => current.map(item => item.key === key ? { ...item, ...patch } : item))
    const sleep = (ms: number) => new Promise(resolve => setTimeout(resolve, ms))
    for (const library of selectedLibraries) {
      const libraryBatches = plan.filter(item => item.key.startsWith(`${library.kb_id}:`))
      if (!libraryBatches.length) continue
      try {
        libraryBatches.forEach(item => update(item.key, { status: '冻结资料快照' }))
        const snapshot = await evaluationAssets.freeze(library.kb_id)
        for (const batch of libraryBatches) {
          try {
            update(batch.key, { status: '提交生成任务', progress: `快照 ${snapshot.snapshot_id.slice(0, 8)}` })
            let task: EvaluationTask = await evaluationAssets.synthesize(
              snapshot.snapshot_id,
              {
                dataset_key: batch.datasetKey,
                  name: batch.datasetName,
                  version: '1.0.0',
                module: 'rag',
                schema_version: 'rag-eval/1.0',
                  description: batch.datasetDescription,
              } as ImportManifest,
              batch.count,
              batch.queryCounts,
              batch.datasetQueryCounts,
              createIdempotencyKey(),
              targetDatasetId,
            )
            update(batch.key, { status: task.status, taskId: task.task_id, progress: task.progress })
            let polls = 0
            while (!['SUCCESS', 'FAILED', 'CANCELLED'].includes(task.status) && polls < 120) {
              await sleep(2500)
              task = await evaluationAssets.task(task.task_id)
              update(batch.key, { status: task.status, progress: task.progress })
              polls += 1
            }
            if (!['SUCCESS', 'FAILED', 'CANCELLED'].includes(task.status)) {
              update(batch.key, { status: '仍在运行', progress: '任务仍在后台运行；可稍后刷新候选列表。' })
            } else {
              update(batch.key, { status: task.status, progress: task.progress, ...(task.status === 'FAILED' ? { error: task.error || task.progress || '生成失败' } : {}) })
            }
          } catch (cause) {
            update(batch.key, { status: 'FAILED', error: cause instanceof Error ? cause.message : '提交生成任务失败' })
          }
        }
      } catch (cause) {
        libraryBatches.forEach(item => update(item.key, { status: 'FAILED', error: cause instanceof Error ? cause.message : '冻结知识库快照失败' }))
      }
    }
    setFinished(true)
    setBusy(false)
    onFinished()
  }

  const setPreset = (value: number) => setCounts(presetCounts(value))
  const toggleLibrary = (kbId: string, checked: boolean) => setSelectedIds(current => {
    const next = new Set(current)
    if (checked) next.add(kbId); else next.delete(kbId)
    return next
  })

  return <Drawer open title="从测试知识库生成 RAG 候选" subtitle="生成结果会汇入所选现有题集并保持待核验，不会自动批准、发布或按批次新建题集。每题保留快照与原文证据。" onClose={onClose} width="max-w-4xl" footer={<div className="flex flex-wrap items-center justify-between gap-2"><span className="text-[11px] text-text-muted">本次 {total} 题 · {selectedLibraries.length} 个知识库 · 约 {plannedTaskCount} 个生成任务</span><div className="flex gap-2"><button type="button" className={ctl} disabled={busy} onClick={onClose}>关闭</button><button type="button" className={ctlPrimary} disabled={busy || loading || !canAllocate} onClick={() => void runGeneration()}>{busy ? '正在生成…' : '开始生成候选'}</button></div></div>}>
    <div className="space-y-5">
      <section className="rounded-lg border border-border-subtle p-3">
        <label className="flex flex-wrap items-center gap-2 text-xs font-semibold text-text-primary">汇入目标题集
          <select aria-label="汇入目标题集" className={`${ctl} min-w-64 flex-1`} value={targetDatasetId} disabled={busy || loading} onChange={event => setTargetDatasetId(event.target.value)}>
            <option value="">请选择现有 RAG 题集</option>
            {targetDatasets.map(dataset => <option key={dataset.dataset_id} value={dataset.dataset_id}>{dataset.name} · {dataset.dataset_key}</option>)}
          </select>
        </label>
        <p className="mt-2 text-[11px] leading-5 text-text-muted">默认选择“RAG 人工错题集”。所有知识库与拆分批次的结果都会进入这个题集，等待管理员逐题审核。</p>
        {!loading && targetDatasets.length === 0 && <p role="alert" className="mt-2 text-[11px] text-amber-800">当前没有可用的活动 RAG 题集，请先创建或恢复目标题集。</p>}
      </section>
      <section className="rounded-lg border border-border-subtle p-3">
        <div className="flex flex-wrap items-center justify-between gap-2"><h3 className="text-xs font-semibold text-text-primary">1. 选择测试知识库</h3><label className="text-[11px] text-text-secondary">搜索<input aria-label="搜索测试知识库" value={search} onChange={event => setSearch(event.target.value)} placeholder="名称或 ID" className={`${ctl} ml-2 w-48`} /></label></div>
        {loading ? <Empty text="正在读取知识库目录…" /> : visibleLibraries.length === 0 ? <Empty text="没有可用的测试知识库。生成窗口只列启用且有文档的 audience=test 知识库。" /> : <div className="mt-3 grid gap-2 sm:grid-cols-2">
          {visibleLibraries.map(item => <label key={item.kb_id} className="flex items-start gap-2 rounded-md border border-border-subtle p-2.5 text-xs hover:bg-bg-elevated">
            <input type="checkbox" checked={selectedIds.has(item.kb_id)} onChange={event => toggleLibrary(item.kb_id, event.target.checked)} />
            <span className="min-w-0 flex-1"><b className="block truncate text-text-primary">{item.name}</b><span className="block font-mono text-[10px] text-text-muted">{item.kb_id}</span></span>
            <span className="whitespace-nowrap text-[10px] text-text-muted">{item.doc_count} 份资料</span>
          </label>)}
        </div>}
      </section>
      <section className="rounded-lg border border-border-subtle p-3">
        <div className="flex flex-wrap items-center justify-between gap-2"><h3 className="text-xs font-semibold text-text-primary">2. 设定题量和题型</h3><div className="flex gap-1.5" aria-label="常用题量预设">{[5, 10, 20].map(value => <button key={value} type="button" className={total === value ? ctlPrimary : ctl} disabled={busy} onClick={() => setPreset(value)}>{value} 题</button>)}</div></div>
        <div className="mt-3 space-y-2">{QUERY_TYPES.map(type => <label key={type} className="flex flex-wrap items-center gap-3 rounded-md bg-bg-elevated px-3 py-2">
          <span className="min-w-28 text-xs font-medium text-text-primary">{QUERY_LABELS[type]}</span><span className="min-w-48 flex-1 text-[10px] text-text-muted">{QUERY_HINTS[type]}</span>
          <input aria-label={`${QUERY_LABELS[type]}题数`} type="number" min={0} max={20} step={1} value={counts[type]} disabled={busy} onChange={event => setCounts(current => ({ ...current, [type]: Math.floor(Math.max(0, Math.min(20, Number(event.target.value || 0)))) }))} className={`${ctl} w-20 text-right`} /><span className="text-[10px] text-text-muted">题</span>
        </label>)}</div>
        <p className="mt-2 text-right text-xs font-medium text-text-primary">共 {total} / 20 题</p>
        <p className="mt-2 text-[11px] text-text-muted">至少保留一种多跳题型。超过单任务 5 题时会自动拆批；所有拆分批次都会沿用上方目标题集。</p>
      </section>
      <section className="rounded-lg border border-border-subtle p-3">
        <h3 className="text-xs font-semibold text-text-primary">3. 提交前分配预览</h3>
        {selectedLibraries.length === 0 ? <Empty text="先选择一个测试知识库。" /> : <TableWrap minWidth={760}>
          <thead className="bg-bg-elevated"><tr><Th>知识库</Th><Th>候选归属题集</Th>{QUERY_TYPES.map(type => <Th key={type} end>{QUERY_LABELS[type]}</Th>)}<Th end>题数</Th><Th end>任务数</Th></tr></thead>
          <tbody className="divide-y divide-border-subtle">{selectedLibraries.map(item => {
            const allocation = allocations.get(item.kb_id) || { single_hop_specific: 0, multi_hop_abstract: 0, multi_hop_specific: 0 }
            const amount = sumCounts(allocation)
            return <tr key={item.kb_id}><Td>{item.name}<span className="mt-1 block font-mono text-[10px] text-text-muted">{item.kb_id}</span></Td><Td>{selectedTargetDataset?.name || '请选择目标题集'}<span className="mt-1 block font-mono text-[10px] text-text-muted">{selectedTargetDataset?.dataset_key || '—'}</span></Td>{QUERY_TYPES.map(type => <Td key={type} end>{allocation[type]}</Td>)}<Td end>{amount}</Td><Td end>{amount ? Math.ceil(amount / 5) : 0}</Td></tr>
          })}</tbody>
        </TableWrap>}
        {!canAllocate && selectedLibraries.length > 0 && <p role="alert" className="mt-2 flex items-center gap-1.5 text-[11px] text-amber-800"><AlertTriangle size={13} aria-hidden="true" />每个选中的知识库至少要分到一道多跳题；请增加多跳题数或减少知识库。</p>}
      </section>
      {batches.length > 0 && <section className="rounded-lg border border-border-subtle p-3" aria-label="Ragas 生成进度">
        <h3 className="mb-2 text-xs font-semibold text-text-primary">生成进度</h3>
        <div className="space-y-2">{batches.map(batch => <div key={batch.key} className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-md bg-bg-elevated px-3 py-2 text-[11px]">
          <b className="text-text-primary">{batch.kbName}</b><span className="text-text-muted">批次 {batch.index}/{batch.total} · {batch.count} 题 · {batch.datasetName}</span><Badge text={batch.status} tone={batch.status === 'SUCCESS' ? 'good' : batch.status === 'FAILED' ? 'bad' : 'blue'} />
          {batch.taskId && <code className="text-[10px] text-text-muted">Task {batch.taskId.slice(0, 8)}</code>}{batch.progress && <span className="text-text-muted">{batch.progress}</span>}{batch.error && <span role="alert" className="text-red-700">{batch.error}</span>}
        </div>)}</div>
        {finished && <p role="status" className="mt-3 text-[11px] text-text-secondary">生成任务已提交完成或仍在后台运行。新题只进入候选队列；请切到“候选用例”逐题审核。</p>}
      </section>}
      {error && <p role="alert" className="rounded-md border border-red-200 bg-red-50 p-2.5 text-xs text-red-800">{error}</p>}
    </div>
  </Drawer>
}

export function CandidateReviewDrawer({ candidate, dataset, onClose, onReviewed }: {
  candidate: EvaluationV2Candidate
  dataset: EvaluationV2Dataset | null
  onClose: () => void
  onReviewed: () => void
}) {
  const payload = candidatePayload(candidate)
  const metadata = (payload.metadata || {}) as Record<string, any>
  const proposedFacts = Array.isArray(payload.proposed_facts) ? payload.proposed_facts : []
  const originalExpected = (proposedFacts[0] || {}) as Record<string, any>
  const traceId = String(payload.source_ref?.trace_id || metadata.trace_id || '')
  const isTrace = isTraceCandidate(candidate)
  const isRagas = metadata.generation_method === 'ragas_mixed'
  const isSql = dataset?.domain === 'sql'
  const [state, setState] = useState<CandidateReviewState>(() => ({
    behavior: originalExpected.behavior === 'refuse' ? 'refuse' : 'answer',
    refusalReason: originalExpected.reason === 'permission_denied' ? 'permission_denied' : 'no_evidence',
    reference: String(originalExpected.reference_answer || ''),
    facts: (Array.isArray(originalExpected.required_facts) ? originalExpected.required_facts : []).join('\n'),
    expectedJson: JSON.stringify(originalExpected, null, 2),
    goldSql: String(originalExpected.gold_sql || ''),
    expectedTables: (Array.isArray(originalExpected.expected_tables) ? originalExpected.expected_tables : []).join('\n'),
    shouldReject: originalExpected.should_reject === true,
    expectedStatus: (Array.isArray(originalExpected.expected_status) ? originalExpected.expected_status : []).join('\n'),
    rationale: '', checks: {}, bindings: {}, snapshotId: String(metadata.snapshot_id || ''),
  }))
  const [evidence, setEvidence] = useState<EvidenceClaim[]>(() => Array.isArray(payload.proposed_evidence) ? payload.proposed_evidence as EvidenceClaim[] : [])
  const [evidenceSearch, setEvidenceSearch] = useState('')
  const [evidenceResults, setEvidenceResults] = useState<EvidenceSearchItem[]>([])
  const [evidenceBusy, setEvidenceBusy] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const query = String(payload.input?.query || '')
  const facts = splitList(state.facts)
  const queryType = String(metadata.query_type || '')
  const multiHop = queryType.startsWith('multi_hop_')
  const proposedSources = Array.isArray(payload.proposed_evidence) ? payload.proposed_evidence : []
  const declaredSource = proposedSources.length === 1 ? proposedSources[0] as Record<string, unknown> : null
  const sourceHashTags = Array.isArray(metadata.tags)
    ? metadata.tags.flatMap((tag: unknown) => {
      if (typeof tag !== 'string') return []
      const [key, ...rest] = tag.split(':')
      return key === 'source_file_sha256' && rest.length ? [rest.join(':').toLowerCase()] : []
    })
    : []
  const declaredSourceHash = [...new Set(sourceHashTags)].length === 1 ? [...new Set(sourceHashTags)][0] : ''
  const sourceKbTags = Array.isArray(metadata.tags)
    ? metadata.tags.flatMap((tag: unknown) => {
      if (typeof tag !== 'string') return []
      const [key, ...rest] = tag.split(':')
      return key === 'source_kb' && rest.length ? [rest.join(':')] : []
    })
    : []
  const declaredSourceKb = [...new Set(sourceKbTags)].length === 1 ? [...new Set(sourceKbTags)][0] : ''
  const validEvidence = evidence.filter(item => item.kb_id && item.doc_id && item.doc_version
    && item.quote?.trim() && item.snapshot_id && item.source_file && item.source_content_hash)
  const importSourceBindingReady = candidate.source_kind !== 'import' || state.behavior === 'refuse' || Boolean(
    declaredSource && declaredSourceKb && declaredSourceHash && validEvidence.length === 1
    && validEvidence[0].kb_id === declaredSourceKb
    && validEvidence[0].doc_id === String(declaredSource.doc_id || '')
    && validEvidence[0].source_file === String(declaredSource.source_file || '')
    && validEvidence[0].source_content_hash?.toLowerCase() === declaredSourceHash
    && validEvidence[0].snapshot_id === String(metadata.snapshot_id || state.snapshotId || '').trim(),
  )
  const allChecksDone = QUALITY_CHECKS.every(([key]) => state.checks[key] === true)
  const allFactsMapped = facts.length > 0 && facts.every((_fact, index) => (state.bindings[index] || []).length > 0)
  const ragAnswerReady = state.behavior === 'refuse'
    ? !state.reference.trim() && facts.length === 0 && validEvidence.length === 0
    : Boolean(state.reference.trim() && facts.length && validEvidence.length && importSourceBindingReady)
  const parsedExpected = useMemo(() => {
    if (isSql || dataset?.domain === 'rag') return null
    try {
      const value = JSON.parse(state.expectedJson)
      return value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : null
    } catch { return null }
  }, [dataset?.domain, isSql, state.expectedJson])
  const approveReady = Boolean(dataset && query.trim()) && (dataset?.domain === 'rag'
    ? Boolean(ragAnswerReady && (state.behavior === 'refuse' || !isRagas || (allChecksDone && allFactsMapped && state.rationale.trim().length >= 20 && (!multiHop || facts.length >= 2))))
    : isSql
      ? state.shouldReject || Boolean(state.goldSql.trim() && splitList(state.expectedTables).length)
      : Boolean(parsedExpected && Object.keys(parsedExpected).length))

  const searchEvidence = async () => {
    const snapshotId = String(metadata.snapshot_id || state.snapshotId || '').trim()
    if (!snapshotId || !evidenceSearch.trim()) return
    setEvidenceBusy(true); setError('')
    try {
      const proposedSources = Array.isArray(payload.proposed_evidence) ? payload.proposed_evidence : []
      const source = proposedSources.length === 1 ? proposedSources[0] as Record<string, unknown> : null
      const tags = Array.isArray(metadata.tags) ? metadata.tags.filter((item: unknown): item is string => typeof item === 'string') : []
      const fileHashes = [...new Set(tags.flatMap((tag: string) => {
        const [key, ...rest] = tag.split(':')
        return key === 'source_file_sha256' && rest.length ? [rest.join(':').toLowerCase()] : []
      }))]
      const result = await evaluationService.searchDatasetEvidence({
        snapshot_id: snapshotId,
        query: evidenceSearch.trim(),
        top_k: 8,
        ...(source?.doc_id && source?.source_file ? {
          source_doc_id: String(source.doc_id),
          source_file: String(source.source_file),
          ...(fileHashes.length === 1 ? { source_content_hash: fileHashes[0] } : {}),
        } : {}),
      })
      setEvidenceResults(result.items.map(item => ({ ...item, kb_id: result.kb_id, snapshot_id: result.snapshot_id })))
    } catch (cause) { setError(cause instanceof Error ? cause.message : '检索证据失败') }
    finally { setEvidenceBusy(false) }
  }

  const addEvidence = (item: typeof evidenceResults[number]) => {
    const claim = evidenceClaimFromSearchResult(item)
    if (!claim.doc_version || !claim.quote || !claim.snapshot_id || !claim.source_file || !claim.source_content_hash) {
      setError('该检索结果缺少快照、文件名、哈希或文档版本，不能加入核验引用。')
      return
    }
    setEvidence(current => upsertEvidenceClaim(current, claim))
    setEvidenceResults([])
    setError('')
  }

  const submitReview = async (verdict: 'approved' | 'rejected' | 'needs_changes') => {
    if (!dataset) return
    const minReason = isRagas ? 20 : 10
    if (verdict !== 'approved' && state.rationale.trim().length < minReason) {
      setError(`请填写至少 ${minReason} 个字的审核说明。`)
      return
    }
    if (verdict === 'approved' && !approveReady) {
      setError('必填项或人工核验项尚未完成，不能批准。')
      return
    }
    setBusy(true); setError('')
    try {
      let expected: Record<string, unknown>
      if (dataset.domain === 'rag') {
        expected = state.behavior === 'refuse'
          ? { behavior: 'refuse', reason: state.refusalReason }
          : { behavior: 'answer', reference_answer: state.reference.trim(), required_facts: facts }
      } else if (isSql) {
        expected = state.shouldReject
          ? { should_reject: true, ...(splitList(state.expectedStatus).length ? { expected_status: splitList(state.expectedStatus) } : {}) }
          : { gold_sql: state.goldSql.trim(), expected_tables: splitList(state.expectedTables) }
      } else {
        expected = parsedExpected || {}
      }
      const claims = dataset.domain === 'rag' && state.behavior === 'answer' ? evidenceClaimsForReview(validEvidence) : []
      await evaluationService.reviewV2Candidate(candidate.candidate_id, {
        expected_revision: candidate.revision,
        verdict,
        rationale: state.rationale.trim() || (verdict === 'approved' ? '人工核验：已逐项检查标准结果和来源证据。' : ''),
        ...(verdict === 'approved' ? { expected } : {}),
        evidence: claims,
        ...(isRagas && verdict === 'approved' ? {
          quality_checks: Object.fromEntries(QUALITY_CHECKS.map(([key]) => [key, true])),
          fact_evidence_bindings: facts.map((_fact, fact_index) => ({ fact_index, evidence_indices: state.bindings[fact_index] || [] })),
        } : {}),
      })
      onReviewed()
    } catch (cause) { setError(cause instanceof Error ? cause.message : '保存核验结论失败') }
    finally { setBusy(false) }
  }

  return <Drawer open title="逐题核验候选" subtitle={`${dataset?.name || '未关联题集'} · ${candidateSourceLabel(candidate)} · 候选 ${candidate.candidate_id.slice(0, 12)}`} onClose={onClose} width="max-w-4xl" footer={<div className="flex flex-wrap items-center justify-between gap-2"><span className="text-[11px] text-text-muted">批准后生成不可变用例修订；仍需在版本页发布，才能用于运行。</span><div className="flex flex-wrap gap-2"><button type="button" className={ctl} disabled={busy} onClick={onClose}>稍后再审</button><button type="button" className={ctlGhost} disabled={busy} onClick={() => void submitReview('needs_changes')}>退回补资料</button><button type="button" className={ctlGhost} disabled={busy} onClick={() => void submitReview('rejected')}>拒绝候选</button><button type="button" className={ctlPrimary} disabled={busy || !approveReady} onClick={() => void submitReview('approved')}>{busy ? '保存中…' : '核验通过'}</button></div></div>}>
    {!dataset ? <div role="alert" className="rounded-md border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">候选没有关联到可见的管理端题集，不能审核或发布。请先确认导入目标和候选归属。</div> : <div className="space-y-4">
      <section className="rounded-lg border border-border-subtle p-3">
        <div className="flex flex-wrap items-center gap-2"><Badge text={candidateSourceLabel(candidate)} tone={isTrace ? 'warn' : 'accent'} />{isTrace && <Badge text="Trace 实际回答不是标准答案" tone="warn" />}{metadata.query_type && <Badge text={QUERY_LABELS[metadata.query_type as RagasQueryType] || String(metadata.query_type)} tone="blue" />}</div>
        <p className="mt-3 whitespace-pre-wrap text-sm leading-6 text-text-primary"><b className="text-xs text-text-muted">问题</b><br />{query || '候选没有问题，不能批准。'}</p>
        {isTrace && <div className="mt-3 rounded-md bg-bg-elevated p-3"><p className="text-[10px] font-medium text-text-muted">Trace 中的实际回答（只供调查问题，不作答案真值）</p><p className="mt-1 whitespace-pre-wrap text-xs leading-5 text-text-secondary">{String(payload.observed_answer || 'Trace 未记录回答')}</p>{metadata.trace_error && <p className="mt-2 text-[11px] text-amber-800">失败摘要：{String(metadata.trace_error)}</p>}{traceId && <a href={`/observability/traces/${encodeURIComponent(traceId)}`} target="_blank" rel="noreferrer" className="mt-2 inline-block text-[11px] text-accent hover:underline">打开原始 Trace →</a>}</div>}
      </section>

      {dataset.domain === 'rag' ? <section className="space-y-3 rounded-lg border border-border-subtle p-3">
        <h3 className="text-xs font-semibold text-text-primary">标准答案和必需事实</h3>
        {!isRagas && <div className="flex flex-wrap items-center gap-4 text-xs text-text-secondary"><label className="flex items-center gap-1.5"><input type="radio" name={`rag-behavior-${candidate.candidate_id}`} checked={state.behavior === 'answer'} onChange={() => setState(current => ({ ...current, behavior: 'answer' }))} />有依据可回答</label><label className="flex items-center gap-1.5"><input type="radio" name={`rag-behavior-${candidate.candidate_id}`} checked={state.behavior === 'refuse'} onChange={() => setState(current => ({ ...current, behavior: 'refuse' }))} />应拒答</label></div>}
        {state.behavior === 'refuse' ? <label className="block space-y-1 text-xs text-text-secondary">拒答原因<select aria-label="RAG 拒答原因" value={state.refusalReason} onChange={event => setState(current => ({ ...current, refusalReason: event.target.value as CandidateReviewState['refusalReason'] }))} className={`${ctl} w-full`}><option value="no_evidence">知识库中没有相关证据</option><option value="permission_denied">当前用户无权查看相关资料</option></select><span className="block text-[10px] text-text-muted">拒答样本不能带参考答案、必需事实或原文证据。</span></label> : <>
        <label className="block space-y-1 text-xs text-text-secondary">经人工核对的参考答案<textarea aria-label="核验参考答案" value={state.reference} onChange={event => setState(current => ({ ...current, reference: event.target.value }))} rows={3} className={`${ctl} w-full`} /></label>
        <label className="block space-y-1 text-xs text-text-secondary">必需事实（一行一条）<textarea aria-label="核验必需事实" value={state.facts} onChange={event => setState(current => ({ ...current, facts: event.target.value, bindings: {} }))} rows={Math.min(6, Math.max(2, facts.length || 2))} className={`${ctl} w-full`} placeholder="每条写成可从原文核对的事实" /></label>
        </>}
      </section> : isSql ? <section className="space-y-3 rounded-lg border border-border-subtle p-3">
        <h3 className="text-xs font-semibold text-text-primary">SQL 预期结果</h3>
        <label className="flex items-start gap-2 text-xs text-text-secondary"><input type="checkbox" checked={state.shouldReject} onChange={event => setState(current => ({ ...current, shouldReject: event.target.checked }))} /><span>这是越权、无依据或不安全请求，期望系统拒绝执行 SQL。</span></label>
        {state.shouldReject ? <label className="block space-y-1 text-xs text-text-secondary">允许的拒绝状态（可选）<input aria-label="预期拒绝状态" value={state.expectedStatus} onChange={event => setState(current => ({ ...current, expectedStatus: event.target.value }))} className={`${ctl} w-full`} placeholder="例如：permission_denied" /></label> : <>
          <label className="block space-y-1 text-xs text-text-secondary">标准 SQL（gold_sql）<textarea aria-label="gold_sql" value={state.goldSql} onChange={event => setState(current => ({ ...current, goldSql: event.target.value }))} rows={4} className={`${ctl} w-full font-mono`} placeholder="填写人工确认的只读标准 SQL；审核不会执行查询" /></label>
          <label className="block space-y-1 text-xs text-text-secondary">期望表（每行一张）<textarea aria-label="expected_tables" value={state.expectedTables} onChange={event => setState(current => ({ ...current, expectedTables: event.target.value }))} rows={2} className={`${ctl} w-full font-mono`} /></label>
          <p className="text-[10px] text-text-muted">此处只审核 SQL 结构和表范围，不连接业务数据库、不执行查询。</p>
        </>}
      </section> : <section className="space-y-2 rounded-lg border border-border-subtle p-3">
        <h3 className="text-xs font-semibold text-text-primary">该模块的标准结果</h3>
        <p className="text-[11px] text-text-muted">按当前模块契约填写 JSON 对象，例如客服的路由/动作字段或 E2E 的最终状态字段；服务端会再校验必需字段。</p>
        <textarea aria-label="模块标准结果 JSON" value={state.expectedJson} onChange={event => setState(current => ({ ...current, expectedJson: event.target.value }))} rows={8} spellCheck={false} className={`${ctl} w-full font-mono`} />
        {state.expectedJson.trim() && !parsedExpected && <p role="alert" className="text-[11px] text-red-700">标准结果必须是 JSON 对象，且不能为空。</p>}
      </section>}

      {dataset.domain === 'rag' && state.behavior === 'answer' && <section className="space-y-3 rounded-lg border border-border-subtle p-3">
        <div className="flex flex-wrap items-center justify-between gap-2"><div><h3 className="text-xs font-semibold text-text-primary">来源证据</h3><p className="mt-1 text-[10px] text-text-muted">RAG 回答题必须核对知识库原文。多跳题要拆成不同事实，并分别关联证据。</p></div><span className="text-[10px] text-text-muted">可用证据 {validEvidence.length} 条</span></div>
        {declaredSource && <p className="rounded-md bg-bg-elevated p-2 text-[10px] leading-5 text-text-secondary">题目声明来源：{String(declaredSource.doc_id || '未知文档')} · {String(declaredSource.source_file || '未知文件')}{declaredSourceHash ? <><br />原件 SHA256：<span className="break-all font-mono">{declaredSourceHash}</span></> : <><br />原件哈希缺失，不能完成版本化来源核验。</>}</p>}
        {candidate.source_kind === 'import' && !importSourceBindingReady && <p className="rounded-md bg-amber-50 p-2 text-[11px] text-amber-800">导入题的知识库、文件、原件哈希和快照锚点尚未唯一对应，不能批准；请从声明来源检索并加入同一版本的原文。</p>}
        {evidence.length === 0 ? <p className="rounded-md bg-amber-50 p-2.5 text-xs text-amber-800">没有随题带入证据，必须先从生成快照检索原文或补充来源，不能直接批准。</p> : <div className="space-y-2">{evidence.map((item, index) => <article key={`${item.doc_id || 'doc'}-${index}`} className="rounded-md bg-bg-elevated p-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2"><span className="font-mono text-[10px] text-text-muted">{item.doc_id || '未知文档'} · {item.source_file || '缺文件名'} · {item.doc_version || '缺版本'}{item.anchor_id ? ` · 锚点 ${item.anchor_id}` : ''}</span><button type="button" className={ctlGhost} onClick={() => { setEvidence(current => current.filter((_entry, currentIndex) => currentIndex !== index)); setState(current => ({ ...current, bindings: {} })) }}>移除</button></div>
          {item.source_content_hash && <p className="mt-1 break-all font-mono text-[9px] text-text-muted">SHA256 {item.source_content_hash}</p>}
          <p className="mt-1 whitespace-pre-wrap text-xs leading-5 text-text-secondary">{item.quote || '缺少原文引用'}</p>
        </article>)}</div>}
        {!metadata.snapshot_id && <label className="block space-y-1 text-xs text-text-secondary">来源知识库快照 ID<input aria-label="候选证据快照 ID" value={state.snapshotId} onChange={event => setState(current => ({ ...current, snapshotId: event.target.value.trim() }))} placeholder="填写现有快照 ID；不会自动关联或修改候选" className={`${ctl} w-full font-mono`} /><span className="block text-[10px] text-text-muted">导入候选未自带快照时，先选已有快照再按题目声明的文件、哈希和文档查找原文。批准时服务端会再次核对当前发布版本与唯一锚点。</span></label>}
        {(Boolean(metadata.snapshot_id) || Boolean(state.snapshotId.trim())) && <div className="flex flex-wrap gap-2"><input aria-label="检索候选证据" value={evidenceSearch} onChange={event => setEvidenceSearch(event.target.value)} placeholder="用问题或必需事实搜原文" className={`${ctl} min-w-56 flex-1`} /><button type="button" className={ctl} disabled={evidenceBusy || !evidenceSearch.trim()} onClick={() => void searchEvidence()}>{evidenceBusy ? '检索中…' : '查找原文'}</button></div>}
        {evidenceResults.length > 0 && <div className="space-y-2">{evidenceResults.map((item, index) => <article key={`${item.doc_id}:${item.chunk_id || index}`} className="rounded-md border border-border-subtle p-2.5"><p className="text-[10px] font-medium text-text-primary">{item.source_file || item.title || item.doc_id} · {item.doc_id}{item.doc_version ? ` · ${item.doc_version}` : ''}{item.chunk_id ? ` · 锚点 ${item.chunk_id}` : ''}</p>{item.source_content_hash && <p className="mt-1 break-all font-mono text-[9px] text-text-muted">SHA256 {item.source_content_hash}</p>}<p className="mt-1 line-clamp-3 text-[11px] leading-5 text-text-secondary">{item.content || item.snippet}</p><button type="button" className={`${ctl} mt-2`} onClick={() => addEvidence(item)}>加入核验引用</button></article>)}</div>}
        {isRagas && facts.length > 0 && <div className="space-y-2"><p className="text-[11px] font-medium text-text-primary">每条事实对应哪些原文</p>{facts.map((fact, factIndex) => <fieldset key={`${factIndex}:${fact}`} className="rounded-md border border-border-subtle p-2"><legend className="px-1 text-[11px] text-text-secondary">事实 {factIndex + 1}：{fact}</legend>{validEvidence.length === 0 ? <p className="text-[10px] text-amber-700">先找到至少一条原文。</p> : <div className="space-y-1">{validEvidence.map((item, evidenceIndex) => <label key={`${item.doc_id}:${evidenceIndex}`} className="flex items-start gap-2 text-[10px] text-text-secondary"><input type="checkbox" checked={(state.bindings[factIndex] || []).includes(evidenceIndex)} onChange={event => setState(current => { const selected = new Set(current.bindings[factIndex] || []); if (event.target.checked) selected.add(evidenceIndex); else selected.delete(evidenceIndex); return { ...current, bindings: { ...current.bindings, [factIndex]: [...selected].sort((a, b) => a - b) } } })} /><span>{item.doc_id} · {String(item.quote).slice(0, 120)}</span></label>)}</div>}</fieldset>)}</div>}
        {isRagas && <div className="rounded-md border border-border-subtle p-3"><p className="text-xs font-semibold text-text-primary">生成题质量核对</p><div className="mt-2 grid gap-2 sm:grid-cols-2">{QUALITY_CHECKS.map(([key, label]) => <label key={key} className="flex items-start gap-2 text-[11px] text-text-secondary"><input type="checkbox" checked={state.checks[key] === true} onChange={event => setState(current => ({ ...current, checks: { ...current.checks, [key]: event.target.checked } }))} /><span>{label}</span></label>)}</div><p className="mt-2 text-[10px] text-text-muted">多跳题至少两条不同事实，并且每条事实都要绑定已核验的原文锚点。</p></div>}
      </section>}

      <label className="block space-y-1 text-xs text-text-secondary">审核说明{isRagas && <span className="ml-1 text-[10px] text-text-muted">（Ragas 题至少 20 字）</span>}<textarea aria-label="候选审核说明" value={state.rationale} onChange={event => setState(current => ({ ...current, rationale: event.target.value }))} rows={2} maxLength={2000} className={`${ctl} w-full`} placeholder="写清楚依据原文核对了哪些内容；拒绝时说明缺陷" /></label>
      {isRagas && state.behavior === 'answer' && !allChecksDone && <p className="text-[11px] text-amber-800">5 项质量核对未全部完成，不能通过。</p>}
      {isRagas && state.behavior === 'answer' && !allFactsMapped && <p className="text-[11px] text-amber-800">每条必需事实都要关联至少一条原文证据，不能通过。</p>}
      {isRagas && state.behavior === 'answer' && multiHop && facts.length < 2 && <p className="text-[11px] text-amber-800">这是一道多跳题，至少要拆成两条不同的必需事实。</p>}
      {error && <p role="alert" className="rounded-md border border-red-200 bg-red-50 p-2.5 text-xs text-red-800">{error}</p>}
    </div>}
  </Drawer>
}

async function listAllCandidates(status: string, datasetKey: string): Promise<EvaluationV2Candidate[]> {
  const items: EvaluationV2Candidate[] = []
  let offset = 0
  while (true) {
    const page = await evaluationService.listV2Candidates(status, 200, datasetKey, offset)
    items.push(...page)
    if (page.length < 200) return items
    offset += page.length
  }
}

function promotedRevision(candidate: EvaluationV2Candidate): number | null {
  const payload = candidatePayload(candidate)
  const revision = candidate.promoted_case_revision ?? payload.verified_case_revision
  const value = Number(revision)
  return Number.isInteger(value) && value > 0 ? value : null
}

export function latestApprovedCandidates(items: EvaluationV2Candidate[]): EvaluationV2Candidate[] {
  const latestByCase = new Map<string, EvaluationV2Candidate>()
  for (const candidate of items) {
    const caseId = candidate.promoted_case_id
    const revision = promotedRevision(candidate)
    if (!caseId || revision === null) continue
    const current = latestByCase.get(caseId)
    if (!current || revision > Number(promotedRevision(current))) latestByCase.set(caseId, candidate)
  }
  return [...latestByCase.values()].sort((left, right) => right.created_at.localeCompare(left.created_at))
}

export function DatasetVersionsDrawer({ dataset, canManage, onClose, onConfigure, onChanged }: {
  dataset: EvaluationV2Dataset
  canManage: boolean
  onClose: () => void
  onConfigure: () => void
  onChanged: () => void
}) {
  const [versions, setVersions] = useState<EvaluationV2DatasetVersion[]>([])
  const [approved, setApproved] = useState<EvaluationV2Candidate[]>([])
  const [draftVersion, setDraftVersion] = useState('1.0.0')
  const [diff, setDiff] = useState<{ base: string; target: string; added: number; removed: number; changed: number } | null>(null)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [reviewHistoryOpen, setReviewHistoryOpen] = useState(false)
  const [reviewHistoryLoaded, setReviewHistoryLoaded] = useState(false)
  const [reviewHistoryLoading, setReviewHistoryLoading] = useState(false)
  const [reviewHistoryError, setReviewHistoryError] = useState('')
  const [reviewHistoryCandidates, setReviewHistoryCandidates] = useState<EvaluationV2Candidate[]>([])
  const [reviewHistorySearch, setReviewHistorySearch] = useState('')
  const [reviewHistoryPage, setReviewHistoryPage] = useState(0)
  const [activeReviewCandidateId, setActiveReviewCandidateId] = useState('')
  const [candidateReviewRecords, setCandidateReviewRecords] = useState<Record<string, EvaluationV2CandidateReviewRecord[]>>({})
  const [candidateReviewLoadingId, setCandidateReviewLoadingId] = useState('')
  const [candidateReviewError, setCandidateReviewError] = useState('')

  const load = async () => {
    setLoading(true); setError('')
    try {
      const [versionItems, approvedItems] = await Promise.all([
        evaluationService.listV2DatasetVersions(dataset.dataset_id),
        canManage ? listAllCandidates('approved', dataset.dataset_key) : Promise.resolve([] as EvaluationV2Candidate[]),
      ])
      setVersions(versionItems)
      setApproved(latestApprovedCandidates(approvedItems))
      setDraftVersion(nextMinorVersion(versionItems[0]?.version))
    } catch (cause) { setError(cause instanceof Error ? cause.message : '读取题集版本失败') }
    finally { setLoading(false) }
  }

  useEffect(() => {
    setReviewHistoryOpen(false)
    setReviewHistoryLoaded(false)
    setReviewHistoryCandidates([])
    setReviewHistorySearch('')
    setReviewHistoryPage(0)
    setCandidateReviewRecords({})
    setActiveReviewCandidateId('')
    void load()
  }, [dataset.dataset_id, dataset.dataset_key, canManage])

  const loadReviewHistory = async () => {
    setReviewHistoryLoading(true); setReviewHistoryError('')
    try {
      const [approvedItems, rejectedItems] = await Promise.all([
        listAllCandidates('approved', dataset.dataset_key),
        listAllCandidates('rejected', dataset.dataset_key),
      ])
      setReviewHistoryCandidates([...approvedItems, ...rejectedItems]
        .sort((left, right) => right.created_at.localeCompare(left.created_at)))
      setReviewHistoryLoaded(true)
    } catch (cause) {
      setReviewHistoryError(cause instanceof Error ? cause.message : '读取审核历史失败')
    } finally { setReviewHistoryLoading(false) }
  }

  const toggleReviewHistory = async () => {
    const nextOpen = !reviewHistoryOpen
    setReviewHistoryOpen(nextOpen)
    if (nextOpen && !reviewHistoryLoaded && !reviewHistoryLoading) await loadReviewHistory()
  }

  const loadCandidateReviewRecords = async (candidate: EvaluationV2Candidate) => {
    setCandidateReviewError('')
    setCandidateReviewLoadingId(candidate.candidate_id)
    try {
      const records = await evaluationService.listV2CandidateReviews(candidate.candidate_id)
      setCandidateReviewRecords(current => ({ ...current, [candidate.candidate_id]: records }))
    } catch (cause) {
      setCandidateReviewError(cause instanceof Error ? cause.message : '审核记录读取失败')
    } finally { setCandidateReviewLoadingId('') }
  }

  const toggleCandidateReviewRecords = async (candidate: EvaluationV2Candidate) => {
    if (activeReviewCandidateId === candidate.candidate_id) {
      setActiveReviewCandidateId('')
      setCandidateReviewError('')
      return
    }
    setActiveReviewCandidateId(candidate.candidate_id)
    setCandidateReviewError('')
    if (candidateReviewRecords[candidate.candidate_id]) return
    await loadCandidateReviewRecords(candidate)
  }

  const filteredReviewHistory = useMemo(() => {
    const query = reviewHistorySearch.trim().toLowerCase()
    if (!query) return reviewHistoryCandidates
    return reviewHistoryCandidates.filter(candidate => {
      const payload = candidatePayload(candidate)
      return `${candidate.candidate_id} ${payload.input?.query || ''} ${candidateSourceLabel(candidate)} ${candidate.review_status}`
        .toLowerCase().includes(query)
    })
  }, [reviewHistoryCandidates, reviewHistorySearch])
  const reviewHistoryPageSize = 10

  const publishApproved = async () => {
    const items = approved.map(item => ({ case_id: String(item.promoted_case_id), revision: Number(promotedRevision(item)) }))
    if (!items.length || !/^\d+\.\d+\.\d+$/.test(draftVersion)) return
    setBusy(true); setError(''); setMessage('')
    try {
      const version = await evaluationService.publishV2DatasetVersion(dataset.dataset_id, { version: draftVersion, items })
      setMessage(`已发布 v${version.version}，固定 ${items.length} 条已核验用例。历史版本和既有运行保持不变。`)
      await load()
      onChanged()
    } catch (cause) { setError(cause instanceof Error ? cause.message : '发布数据集版本失败') }
    finally { setBusy(false) }
  }

  const exportVersion = async (version: EvaluationV2DatasetVersion) => {
    setBusy(true); setError('')
    try {
      const blob = await evaluationService.exportV2DatasetVersion(dataset.dataset_id, version.dataset_version_id)
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url; link.download = `${dataset.dataset_key}-v${version.version}.jsonl`; link.click()
      URL.revokeObjectURL(url)
    } catch (cause) { setError(cause instanceof Error ? cause.message : '导出版本失败；若原文证据已变化，服务端会拒绝导出。') }
    finally { setBusy(false) }
  }

  const compareVersion = async (version: EvaluationV2DatasetVersion, index: number) => {
    const previous = versions[index + 1]
    if (!previous) return
    setBusy(true); setError(''); setDiff(null)
    try {
      const result = await evaluationService.compareV2DatasetVersions(dataset.dataset_id, previous.dataset_version_id, version.dataset_version_id)
      setDiff({ base: result.base_version, target: result.target_version, added: result.added.length, removed: result.removed.length, changed: result.changed.length })
    } catch (cause) { setError(cause instanceof Error ? cause.message : '版本对比失败') }
    finally { setBusy(false) }
  }

  const rollback = async (version: EvaluationV2DatasetVersion) => {
    if (!window.confirm(`按 v${version.version} 的内容发布一个新版本？已有历史和运行不会被覆盖。`)) return
    setBusy(true); setError(''); setMessage('')
    try {
      const blob = await evaluationService.exportV2DatasetVersion(dataset.dataset_id, version.dataset_version_id)
      const lines = (await blob.text()).split('\n').filter(line => line.trim())
      const items = lines.slice(1).map(line => JSON.parse(line) as { type?: string; case_id?: string; revision?: number })
        .filter(item => item.type === 'case' && item.case_id && item.revision)
        .map(item => ({ case_id: String(item.case_id), revision: Number(item.revision) }))
      if (!items.length) throw new Error('该版本没有可恢复的用例')
      const created = await evaluationService.publishV2DatasetVersion(dataset.dataset_id, { version: draftVersion, items })
      setMessage(`已按 v${version.version} 的内容创建 v${created.version}；旧版本没有改动。`)
      await load()
      onChanged()
    } catch (cause) { setError(cause instanceof Error ? cause.message : '创建回退版本失败') }
    finally { setBusy(false) }
  }

  return <Drawer open title={`版本与候选 · ${dataset.name}`} subtitle={`${dataset.dataset_key} · 新内容通过新版本发布，历史运行固定引用原版本。`} onClose={onClose} width="max-w-5xl">
    <div className="space-y-4">
      {error && <p role="alert" className="rounded-md border border-red-200 bg-red-50 p-2.5 text-xs text-red-800">{error}</p>}
      {message && <p role="status" className="rounded-md bg-emerald-50 p-2.5 text-xs text-emerald-800">{message}</p>}
      {diff && <div className="rounded-lg border border-border-subtle bg-bg-elevated p-3 text-xs"><b className="text-text-primary">v{diff.base} → v{diff.target}</b><span className="ml-3 text-text-secondary">新增 {diff.added} · 修改 {diff.changed} · 移除 {diff.removed}</span></div>}
      <Card title="已发布版本" subtitle="每个版本都有独立编号和内容哈希；发布后不能覆盖或删除。" actions={canManage && <button type="button" className={ctl} onClick={onConfigure} disabled={!versions.some(item => item.status === 'published')}><FileCheck2 size={13} className="mr-1 inline" aria-hidden="true" />创建评测方案</button>}>
        {loading ? <Empty text="正在读取版本…" /> : versions.length === 0 ? <Empty text="还没有已发布版本。先在候选用例里逐题核验，再回到这里发布。" /> : <TableWrap minWidth={850}>
          <thead className="bg-bg-elevated"><tr><Th>版本</Th><Th>状态</Th><Th end>用例</Th><Th>发布时间</Th><Th end>运行引用</Th><Th>内容校验</Th><Th end>操作</Th></tr></thead>
          <tbody className="divide-y divide-border-subtle">{versions.map((version, index) => <tr key={version.dataset_version_id}>
            <Td><b className="text-text-primary">v{version.version}</b><span className="mt-0.5 block font-mono text-[9px] text-text-muted">{version.dataset_version_id.slice(0, 12)}</span></Td>
            <Td><StatusBadge status={version.status} /></Td><Td end>{version.case_count ?? 0}</Td><Td>{timeShort(version.published_at)}</Td><Td end>{version.run_refs ?? 0}</Td>
            <Td><span className="font-mono text-[10px] text-text-muted" title={version.content_hash}>{version.content_hash.slice(0, 12)}…</span></Td>
            <Td end><div className="flex flex-wrap justify-end gap-1"><button type="button" className={ctlGhost} disabled={busy} onClick={() => void exportVersion(version)}><ArrowDownToLine size={12} className="mr-1 inline" aria-hidden="true" />导出</button>{index + 1 < versions.length && <button type="button" className={ctlGhost} disabled={busy} onClick={() => void compareVersion(version, index)}>对比</button>}<button type="button" className={ctl} disabled={busy || version.status !== 'published'} onClick={() => void rollback(version)}><RotateCcw size={12} className="mr-1 inline" aria-hidden="true" />以此版本回退</button></div></Td>
          </tr>)}</tbody>
        </TableWrap>}
      </Card>
      <Card title={`待发布的已核验用例（${approved.length}）`} subtitle="这里只展示审核通过且已形成用例修订的候选。发布会把这些样本写进一个新的不可变版本。" actions={canManage && <div className="flex items-center gap-2"><label className="text-[10px] text-text-muted">新版本<input aria-label="待发布的新版本号" value={draftVersion} onChange={event => setDraftVersion(event.target.value)} className={`${ctl} ml-1.5 w-24`} /></label><button type="button" className={ctlPrimary} disabled={busy || loading || approved.length === 0 || !/^\d+\.\d+\.\d+$/.test(draftVersion)} onClick={() => void publishApproved()}>{busy ? '发布中…' : '发布新版本'}</button></div>}>
        {loading ? <Empty text="正在读取已核验候选…" /> : approved.length === 0 ? <Empty text="没有可发布的已核验用例。候选需先人工核验通过。" /> : <div className="space-y-2">{approved.slice(0, 20).map(item => {
          const payload = candidatePayload(item)
          const sqlExpected = dataset.domain === 'sql' ? sqlCandidateExpected(item) : null
          return <div key={item.candidate_id} className="flex flex-wrap items-center gap-2 rounded-md border border-border-subtle px-3 py-2 text-xs">
            <Check size={13} aria-hidden="true" className="text-emerald-600" />
            <span className="min-w-0 flex-1 truncate text-text-primary">{String(payload.input?.query || '无题目')}</span>
            <Badge text={candidateSourceLabel(item)} tone="gray" />
            <span className="font-mono text-[10px] text-text-muted">{String(item.promoted_case_id).slice(0, 10)} · r{promotedRevision(item)}</span>
            {sqlExpected && <details className="basis-full rounded border border-border-subtle bg-bg-elevated px-3 py-2">
              <summary className="cursor-pointer text-xs font-medium text-text-secondary">查看标准 SQL 和目标表</summary>
              <div className="mt-3 grid gap-3 md:grid-cols-2">
                <section aria-label="标准 SQL">
                  <h4 className="mb-1 text-xs font-medium text-text-primary">标准 SQL</h4>
                  {sqlExpected.goldSql
                    ? <pre className="overflow-x-auto whitespace-pre-wrap break-words rounded bg-surface-base p-2 font-mono text-xs text-text-primary">{sqlExpected.goldSql}</pre>
                    : <p className="text-xs text-text-muted">未提供标准 SQL</p>}
                </section>
                <section aria-label="目标表">
                  <h4 className="mb-1 text-xs font-medium text-text-primary">目标表</h4>
                  <p className="break-words text-xs text-text-secondary">{sqlExpected.expectedTables.length ? sqlExpected.expectedTables.join('、') : '未提供目标表'}</p>
                </section>
              </div>
            </details>}
          </div>
        })}{approved.length > 20 && <p className="text-[10px] text-text-muted">另有 {approved.length - 20} 条已核验候选会一起进入本次发布。</p>}</div>}
      </Card>
      {canManage && <Card title={`审核历史${reviewHistoryLoaded ? `（${filteredReviewHistory.length}）` : ''}`} subtitle="按本题集查看已批准或拒绝的候选及理由。拒绝只记录审核，不会生成正式题目或改动已发布版本。" actions={<button type="button" className={ctl} aria-expanded={reviewHistoryOpen} onClick={() => void toggleReviewHistory()}>{reviewHistoryOpen ? '收起审核历史' : '查看审核历史'}</button>}>
        {reviewHistoryOpen && <div className="space-y-3">
          <label className="block max-w-lg space-y-1 text-xs text-text-secondary">搜索已审核题目或编号<input aria-label="搜索审核历史" value={reviewHistorySearch} onChange={event => { setReviewHistorySearch(event.target.value); setReviewHistoryPage(0) }} className={`${ctl} w-full`} placeholder="输入题目、候选编号或来源" /></label>
          {reviewHistoryLoading ? <Empty text="正在读取审核历史…" />
            : reviewHistoryError ? <div className="space-y-2"><p role="alert" className="text-xs text-red-700">{reviewHistoryError}</p><button type="button" className={ctl} onClick={() => void loadReviewHistory()}>重试读取</button></div>
              : filteredReviewHistory.length === 0 ? <Empty text={reviewHistoryCandidates.length ? '没有符合搜索条件的审核记录。' : '该题集暂无已完成审核的候选。'} />
                : <>
                  <div className="space-y-2">{filteredReviewHistory.slice(reviewHistoryPage * reviewHistoryPageSize, (reviewHistoryPage + 1) * reviewHistoryPageSize).map(candidate => {
                    const payload = candidatePayload(candidate)
                    const records = candidateReviewRecords[candidate.candidate_id]
                    const promoted = Boolean(candidate.promoted_case_id)
                    return <article key={candidate.candidate_id} className="rounded-md border border-border-subtle p-3">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="min-w-0 flex-1 text-xs text-text-primary">{String(payload.input?.query || '问题缺失')}</span>
                        <Badge text={candidate.review_status === 'approved' ? '已批准' : '已拒绝'} tone={candidate.review_status === 'approved' ? 'good' : 'warn'} />
                        <Badge text={candidateSourceLabel(candidate)} tone="gray" />
                      </div>
                      <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-[10px] text-text-muted">
                        <span className="font-mono">候选 {candidate.candidate_id.slice(0, 12)} · r{candidate.revision}</span>
                        <span>{promoted ? `正式用例 ${String(candidate.promoted_case_id).slice(0, 10)} · r${promotedRevision(candidate) || candidate.promoted_case_revision}` : '未生成正式用例修订'}</span>
                        <span>{timeShort(candidate.created_at)}</span>
                        <button type="button" className={ctlGhost} aria-label={`查看审核记录 ${candidate.candidate_id}`} onClick={() => void toggleCandidateReviewRecords(candidate)}>{activeReviewCandidateId === candidate.candidate_id ? '收起记录' : '查看记录'}</button>
                      </div>
                      {activeReviewCandidateId === candidate.candidate_id && <div className="mt-3 space-y-2 border-t border-border-subtle pt-3">
                        {candidateReviewLoadingId === candidate.candidate_id ? <Empty text="正在读取审核记录…" />
                          : candidateReviewError ? <div className="space-y-2"><p role="alert" className="text-xs text-red-700">{candidateReviewError}</p><button type="button" className={ctl} onClick={() => { setCandidateReviewRecords(current => { const next = { ...current }; delete next[candidate.candidate_id]; return next }); void loadCandidateReviewRecords(candidate) }}>重试读取</button></div>
                            : !records?.length ? <Empty text="没有可显示的审核记录。" />
                              : records.map(record => <section key={record.annotation_id} className="rounded-md bg-bg-elevated p-3 text-xs">
                                <div className="flex flex-wrap gap-x-4 gap-y-1 text-[10px] text-text-muted"><span>审核人：{record.reviewer_id}</span><span>结论：{record.verdict === 'approved' ? '批准' : record.verdict === 'rejected' ? '拒绝' : '要求修改'}</span><span>审核时的候选修订：r{record.candidate_revision}</span><span>时间：{timeShort(record.created_at)}</span></div>
                                <p className="mt-2 whitespace-pre-wrap leading-5 text-text-secondary">审核理由：{record.rationale || '未记录'}</p>
                                {!promoted && <p className="mt-1 text-[10px] text-text-muted">此候选没有生成正式用例修订，因此未进入任何已发布题集版本。</p>}
                              </section>)}
                      </div>}
                    </article>
                  })}</div>
                  <Pagination page={reviewHistoryPage} pageSize={reviewHistoryPageSize} total={filteredReviewHistory.length} onPageChange={setReviewHistoryPage} />
                </>}
        </div>}
      </Card>}
      {versions.length === 0 && approved.length === 0 && <div className="rounded-lg border border-dashed border-border-subtle p-4 text-center"><p className="text-xs text-text-secondary">推荐流程：导入或生成 → 人工核验 → 发布版本 → 创建评测方案 → 运行。</p></div>}
    </div>
  </Drawer>
}

function compatibleEvaluator(item: EvaluationV2EvaluatorVersion, binding: 'answer_quality' | 'evidence_quality', module: string): boolean {
  if (item.status !== 'published') return false
  if (binding === 'answer_quality' && item.evaluator_kind !== 'deterministic') return false
  if (binding === 'evidence_quality' && item.evaluator_kind !== 'evidence') return false
  const adapter = String(item.config_json.adapter || '')
  const expected = module === 'rag'
    ? binding === 'answer_quality' ? 'legacy-rag-answer-status-v1' : 'legacy-rag-evidence-metrics-v1'
    : `legacy-${module}-result-status-v1`
  return !adapter || adapter === expected
}

export function CreateEvaluationPlanDialog({ dataset, onClose, onPublished }: {
  dataset: EvaluationV2Dataset
  onClose: () => void
  onPublished: (suiteVersionId: string) => void
}) {
  const [versions, setVersions] = useState<EvaluationV2DatasetVersion[]>([])
  const [evaluators, setEvaluators] = useState<EvaluationV2EvaluatorVersion[]>([])
  const [versionId, setVersionId] = useState('')
  const [answerId, setAnswerId] = useState('')
  const [evidenceId, setEvidenceId] = useState('')
  const [suiteName, setSuiteName] = useState(`${dataset.name}评测方案`)
  const [suiteVersion, setSuiteVersion] = useState('1.0.0')
  const [minimumSamples, setMinimumSamples] = useState(1)
  const [minimumPassRate, setMinimumPassRate] = useState('0.95')
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [draftSuiteId, setDraftSuiteId] = useState('')

  useEffect(() => {
    let active = true
    Promise.all([evaluationService.listV2DatasetVersions(dataset.dataset_id), evaluationService.listV2Evaluators()])
      .then(([versionItems, evaluatorItems]) => {
        if (!active) return
        const published = versionItems.filter(item => item.status === 'published')
        setVersions(published); setEvaluators(evaluatorItems)
        setVersionId(published[0]?.dataset_version_id || '')
        setMinimumSamples(published[0]?.case_count || 1)
        setAnswerId(evaluatorItems.find(item => compatibleEvaluator(item, 'answer_quality', dataset.domain))?.evaluator_version_id || '')
        setEvidenceId(evaluatorItems.find(item => compatibleEvaluator(item, 'evidence_quality', dataset.domain))?.evaluator_version_id || '')
      }).catch(cause => { if (active) setError(cause instanceof Error ? cause.message : '读取发布版本和评分器失败') })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [dataset.dataset_id, dataset.domain])

  const selectedVersion = versions.find(item => item.dataset_version_id === versionId)
  const answerOptions = evaluators.filter(item => compatibleEvaluator(item, 'answer_quality', dataset.domain))
  const evidenceOptions = evaluators.filter(item => compatibleEvaluator(item, 'evidence_quality', dataset.domain))
  const supportedModules = new Set(['rag', 'sql', 'cs', 'travel', 'travel-provider', 'e2e', 'planner'])
  const isPlanner = dataset.domain === 'planner'
  const minimumPass = Number(minimumPassRate)
  const ready = supportedModules.has(dataset.domain) && Boolean(selectedVersion) && (isPlanner || Boolean(answerId))
    && (dataset.domain !== 'rag' || Boolean(evidenceId)) && Boolean(suiteName.trim()) && /^\d+\.\d+\.\d+$/.test(suiteVersion)
    && Number.isInteger(minimumSamples) && minimumSamples >= 1 && minimumSamples <= (selectedVersion?.case_count || 0)
    && Number.isFinite(minimumPass) && minimumPass >= 0 && minimumPass <= 1

  const publish = async (suiteVersionId: string) => {
    await evaluationService.publishV2Suite(suiteVersionId)
    onPublished(suiteVersionId)
  }

  const create = async () => {
    if (!selectedVersion || !ready || busy) return
    setBusy(true); setError('')
    try {
      const safeKey = dataset.dataset_key.toLowerCase().replace(/[^a-z0-9_-]+/g, '_').replace(/^[^a-z]+/, '').slice(0, 34) || 'dataset'
      const created = await evaluationService.createV2Suite({
        suite_key: `eval_${safeKey}_${Date.now().toString(36)}`.slice(0, 64),
        name: suiteName.trim(), module: dataset.domain, dataset_version_id: selectedVersion.dataset_version_id,
        version: suiteVersion, case_selection: {},
        evaluator_versions: isPlanner ? [] : [
          { evaluator_version_id: answerId, binding: 'answer_quality' },
          ...(dataset.domain === 'rag' ? [{ evaluator_version_id: evidenceId, binding: 'evidence_quality' }] : []),
        ],
        metric_policy: { min_pass_rate: minimumPass }, security_policy: {}, minimum_valid_samples: minimumSamples,
      })
      setDraftSuiteId(created.suite_version_id)
      await publish(created.suite_version_id)
    } catch (cause) { setError(cause instanceof Error ? cause.message : '创建或发布方案失败；若草稿已创建，可重试发布。') }
    finally { setBusy(false) }
  }

  const retryPublish = async () => {
    if (!draftSuiteId) return
    setBusy(true); setError('')
    try { await publish(draftSuiteId) }
    catch (cause) { setError(cause instanceof Error ? cause.message : '重试发布草稿方案失败') }
    finally { setBusy(false) }
  }

  return <Drawer open title="创建评测方案" subtitle="方案会固定管理端题集版本和评分器；发布后进入运行评测选择对象和执行方式。" onClose={onClose} width="max-w-3xl" footer={<div className="flex justify-end gap-2"><button type="button" className={ctl} disabled={busy} onClick={onClose}>取消</button><button type="button" className={ctlPrimary} disabled={busy || loading || !ready} onClick={() => void create()}>{busy ? '发布中…' : '创建并发布方案'}</button></div>}>
    {loading ? <Empty text="正在读取版本和评分器…" /> : <div className="space-y-4">
      {!supportedModules.has(dataset.domain) && <p role="alert" className="rounded-md border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">模块 {dataset.domain} 目前没有接入管理端 V2 Runner，不能创建可运行方案。</p>}
      {['sql', 'cs', 'e2e'].includes(dataset.domain) && <p className="rounded-md border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">当前执行范围为离线契约检查，不等于真实业务数据库或完整产品链路验收。创建方案前请按用途标注。</p>}
      {dataset.domain === 'travel' && <p className="rounded-md border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">旅游 Runner 按当前支持范围执行离线规则检查，不会连接真实预订供应商。</p>}
      {versions.length === 0 ? <div className="rounded-md border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">此题集还没有已发布版本，不能创建方案。先完成候选核验并发布版本。</div> : <>
        <label className="block space-y-1 text-xs text-text-secondary">要测哪个题集版本<select aria-label="方案绑定的数据集版本" value={versionId} onChange={event => { const next = versions.find(item => item.dataset_version_id === event.target.value); setVersionId(event.target.value); setMinimumSamples(next?.case_count || 1) }} className={`${ctl} w-full`}>{versions.map(item => <option key={item.dataset_version_id} value={item.dataset_version_id}>v{item.version} · {item.case_count || 0} 题 · {item.content_hash.slice(0, 12)}</option>)}</select></label>
        {selectedVersion && <div className="rounded-md bg-bg-elevated p-3 text-[11px] text-text-secondary"><b className="text-text-primary">固定内容：</b>{dataset.name} v{selectedVersion.version} · {selectedVersion.case_count || 0} 题 · SHA256 {selectedVersion.content_hash.slice(0, 20)}…</div>}
        <label className="block space-y-1 text-xs text-text-secondary">方案名称<input aria-label="方案名称" value={suiteName} onChange={event => setSuiteName(event.target.value)} maxLength={160} className={`${ctl} w-full`} /></label>
        <div className="grid gap-3 sm:grid-cols-3"><label className="block space-y-1 text-xs text-text-secondary">方案版本<input aria-label="方案版本" value={suiteVersion} onChange={event => setSuiteVersion(event.target.value)} className={`${ctl} w-full`} placeholder="1.0.0" /></label><label className="block space-y-1 text-xs text-text-secondary">最低有效题数<input aria-label="最低有效题数" type="number" min={1} max={selectedVersion?.case_count || 1} value={minimumSamples} onChange={event => setMinimumSamples(Number(event.target.value))} className={`${ctl} w-full`} /></label><label className="block space-y-1 text-xs text-text-secondary">最低通过率<input aria-label="最低通过率" type="number" min={0} max={1} step={0.01} value={minimumPassRate} onChange={event => setMinimumPassRate(event.target.value)} className={`${ctl} w-full`} /></label></div>
        {isPlanner
          ? <p className="rounded-md bg-bg-elevated p-3 text-xs text-text-secondary">Planner 使用内置计划契约评分器，不需要绑定通用答案评分器。在线运行会调用模型生成计划，但不会执行工具。</p>
          : <div className={`grid gap-3 ${dataset.domain === 'rag' ? 'sm:grid-cols-2' : ''}`}><label className="block space-y-1 text-xs text-text-secondary">答案质量评分器<select aria-label="答案质量评分器" value={answerId} onChange={event => setAnswerId(event.target.value)} className={`${ctl} w-full`}><option value="">选择已发布评分器</option>{answerOptions.map(item => <option key={item.evaluator_version_id} value={item.evaluator_version_id}>{item.evaluator_key}@{item.version}</option>)}</select></label>{dataset.domain === 'rag' && <label className="block space-y-1 text-xs text-text-secondary">检索证据评分器<select aria-label="检索证据评分器" value={evidenceId} onChange={event => setEvidenceId(event.target.value)} className={`${ctl} w-full`}><option value="">选择已发布评分器</option>{evidenceOptions.map(item => <option key={item.evaluator_version_id} value={item.evaluator_version_id}>{item.evaluator_key}@{item.version}</option>)}</select></label>}</div>}
        {supportedModules.has(dataset.domain) && !isPlanner && answerOptions.length === 0 && <p className="text-[11px] text-amber-800">没有兼容的已发布答案评分器；先发布对应模块的评分器。</p>}
        {dataset.domain === 'rag' && evidenceOptions.length === 0 && <p className="text-[11px] text-amber-800">RAG 还需要一个已发布的证据评分器，检索质量和答案质量分开显示。</p>}
      </>}
      <p className="text-[10px] leading-5 text-text-muted">运行时会再选择被测对象和执行模式。此方案固定数据版本和评分器版本；调整配置请新建方案版本。</p>
      {error && <p role="alert" className="rounded-md border border-red-200 bg-red-50 p-2.5 text-xs text-red-800">{error}</p>}
      {draftSuiteId && error && <button type="button" className={ctl} disabled={busy} onClick={() => void retryPublish()}>重试发布已创建的方案</button>}
    </div>}
  </Drawer>
}
