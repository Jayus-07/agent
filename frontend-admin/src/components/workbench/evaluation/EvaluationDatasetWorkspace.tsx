'use client'

import { useCallback, useEffect, useMemo, useState } from 'react'
import { usePathname, useRouter, useSearchParams } from 'next/navigation'
import { ArrowRight, Database, FileCheck2, History, Plus, Search, Sparkles, Upload } from 'lucide-react'
import { evaluationService, type DatasetCatalogItem, type DatasetCaseSamples, type EvaluationV2Candidate, type EvaluationV2Dataset, type ProjectDatasetSource } from '@/api/evaluation'
import { atLeast } from '@/lib/auth'
import { domainLabel, EVAL_MODULES, moduleToDomain, type DomainFilter } from './domains'
import { Badge, Card, ctl, ctlGhost, ctlPrimary, Drawer, Empty, Pagination, StatusBadge, TabHeading, TableWrap, Td, Th, timeShort } from './proto/evalUi'
import {
  CandidateReviewDrawer,
  CreateDatasetDialog,
  CreateEvaluationPlanDialog,
  DatasetVersionsDrawer,
  GenerateRagasDialog,
  ImportDatasetDialog,
} from './DatasetManagementDrawers'

type WorkspaceSection = 'overview' | 'project' | 'managed' | 'candidates'
type CandidateSource = 'all' | 'document_synthesized' | 'import' | 'trace' | 'feedback' | 'manual'
const CANDIDATE_SOURCES: readonly CandidateSource[] = ['all', 'document_synthesized', 'import', 'trace', 'feedback', 'manual']
const PAGE_SIZE = 10

function sectionName(section: WorkspaceSection): string {
  return { overview: '模块概览', project: '项目题集', managed: '管理端题集', candidates: '候选题池' }[section]
}

function candidateEmptyText(source: CandidateSource, searchValue: string): string {
  if (searchValue) return '没有符合当前搜索条件的候选。'
  if (source === 'trace') return '当前没有待核验的失败 Trace 候选。'
  if (source === 'feedback') return '当前没有待核验的业务反馈候选。此页只核验已经进入候选池的反馈。'
  if (source === 'document_synthesized') return '当前没有待核验的知识库生成候选。'
  if (source === 'import') return '当前没有待核验的文件导入候选。'
  if (source === 'manual') return '当前没有待核验的人工新增候选。'
  return '当前模块没有待核验候选。'
}

function sourceLabel(kind?: string): string {
  return ({ document_synthesized: '知识库生成', import: '文件导入', trace: '失败 Trace', feedback: '业务反馈', manual: '手工新增', legacy: '历史迁移' } as Record<string, string>)[kind || ''] || '来源未标注'
}

function candidateDatasetKey(candidate: EvaluationV2Candidate): string {
  const payload = candidate.payload_json as Record<string, any> | null
  return String(payload?.metadata?.dataset_key || payload?.source_ref?.dataset_key || '')
}

function candidateQuery(candidate: EvaluationV2Candidate): string {
  const payload = candidate.payload_json as Record<string, any> | null
  return String(payload?.input?.query || '')
}

function candidateTraceId(candidate: EvaluationV2Candidate): string {
  const payload = candidate.payload_json as Record<string, any> | null
  return String(payload?.source_ref?.trace_id || payload?.metadata?.trace_id || '')
}

function candidateIsTrace(candidate: EvaluationV2Candidate): boolean {
  const payload = candidate.payload_json as Record<string, any> | null
  return candidate.source_kind === 'trace'
    || Boolean(candidateTraceId(candidate))
    || payload?.metadata?.source === 'production_trace'
}

function candidateTargetDomain(candidate: EvaluationV2Candidate, target?: EvaluationV2Dataset): ReturnType<typeof moduleToDomain> | null {
  const payload = candidate.payload_json as Record<string, any> | null
  const raw = target?.domain
    || payload?.metadata?.target_module
    || payload?.source_ref?.target_module
    || payload?.metadata?.module
    || payload?.source_ref?.module
  return raw ? moduleToDomain(String(raw)) : null
}

function candidateTraceOrigin(candidate: EvaluationV2Candidate): string {
  const payload = candidate.payload_json as Record<string, any> | null
  const rawModule = payload?.source_ref?.origin_module || payload?.metadata?.origin_module
  const workflow = payload?.source_ref?.workflow_name || payload?.metadata?.origin_workflow_name
  const module = rawModule ? domainLabel(moduleToDomain(String(rawModule))) : '模块未记录'
  return workflow ? `${module} · ${workflow}` : module
}

async function listAllManagedDatasets(): Promise<EvaluationV2Dataset[]> {
  const items: EvaluationV2Dataset[] = []
  let offset = 0
  while (true) {
    const page = await evaluationService.listV2Datasets(200, offset)
    items.push(...page)
    if (page.length < 200) return items
    offset += page.length
  }
}

async function listCandidatesByStatus(status: 'in_review' | 'needs_evidence'): Promise<EvaluationV2Candidate[]> {
  const items: EvaluationV2Candidate[] = []
  let offset = 0
  while (true) {
    const page = await evaluationService.listV2Candidates(status, 200, undefined, offset)
    items.push(...page)
    if (page.length < 200) return items
    offset += page.length
  }
}

async function listAllPendingCandidates(): Promise<EvaluationV2Candidate[]> {
  const [inReview, needsEvidence] = await Promise.all([
    listCandidatesByStatus('in_review'),
    listCandidatesByStatus('needs_evidence'),
  ])
  return [...inReview, ...needsEvidence].sort((left, right) => right.created_at.localeCompare(left.created_at))
}

export default function EvaluationDatasetWorkspace({ domain, onGoRuns, onGoTraces, onSelectDomain }: {
  domain: DomainFilter
  onGoRuns: (suiteVersionId?: string) => void
  onGoTraces?: () => void
  onSelectDomain?: (domain: DomainFilter, preserveDatasetView?: boolean) => void
}) {
  const pathname = usePathname()
  const router = useRouter()
  const searchParams = useSearchParams()
  const searchValue = searchParams.get('dataset_q') || ''
  const requestedPage = Number(searchParams.get('dataset_page') || '0')
  const page = Number.isSafeInteger(requestedPage) && requestedPage >= 0 ? requestedPage : 0
  const requestedSection = searchParams.get('dataset_view')
  const section: WorkspaceSection = domain === 'all'
    ? requestedSection === 'candidates' ? 'candidates' : 'overview'
    : requestedSection === 'project' || requestedSection === 'candidates' ? requestedSection : 'managed'
  const requestedCandidateSource = searchParams.get('candidate_source') || 'all'
  const candidateSource: CandidateSource = CANDIDATE_SOURCES.includes(requestedCandidateSource as CandidateSource) ? requestedCandidateSource as CandidateSource : 'all'
  const selectedDatasetId = searchParams.get('dataset_id') || ''
  const canImport = atLeast('editor')
  const canManage = atLeast('admin')

  const [repositorySets, setRepositorySets] = useState<DatasetCatalogItem[]>([])
  const [datasets, setDatasets] = useState<EvaluationV2Dataset[]>([])
  const [candidates, setCandidates] = useState<EvaluationV2Candidate[]>([])
  const [loading, setLoading] = useState(true)
  const [loadErrors, setLoadErrors] = useState<string[]>([])
  const [refreshing, setRefreshing] = useState(false)
  const [sampleDatasetId, setSampleDatasetId] = useState('')
  const [sampleData, setSampleData] = useState<DatasetCaseSamples | null>(null)
  const [sampleError, setSampleError] = useState('')
  const [newOpen, setNewOpen] = useState(false)
  const [importOpen, setImportOpen] = useState(false)
  const [importDatasetId, setImportDatasetId] = useState('')
  const [projectImportFile, setProjectImportFile] = useState<File | null>(null)
  const [projectImportSource, setProjectImportSource] = useState<ProjectDatasetSource | null>(null)
  const [projectImportPending, setProjectImportPending] = useState<DatasetCatalogItem | null>(null)
  const [projectImportLoadingId, setProjectImportLoadingId] = useState('')
  const [generateOpen, setGenerateOpen] = useState(false)
  const [reviewCandidate, setReviewCandidate] = useState<EvaluationV2Candidate | null>(null)
  const [planDataset, setPlanDataset] = useState<EvaluationV2Dataset | null>(null)
  const [notice, setNotice] = useState('')
  const [syncProject, setSyncProject] = useState<{ module: string; selection: string | null; caseCount: number } | null>(null)
  const [syncNotice, setSyncNotice] = useState('')
  const [syncDailyId, setSyncDailyId] = useState('')
  const [syncManualId, setSyncManualId] = useState('')
  const [syncSnapshotId, setSyncSnapshotId] = useState('')
  const [syncPending, setSyncPending] = useState(false)

  const updateLocation = useCallback((patch: Record<string, string | null>) => {
    const params = new URLSearchParams(searchParams.toString())
    for (const [key, value] of Object.entries(patch)) {
      if (value) params.set(key, value)
      else params.delete(key)
    }
    router.replace(pathname + (params.size ? `?${params.toString()}` : ''), { scroll: false })
  }, [pathname, router, searchParams])

  const load = useCallback(async (quiet = false) => {
    if (quiet) setRefreshing(true)
    else setLoading(true)
    setLoadErrors([])
    const [repoResult, datasetsResult, candidatesResult] = await Promise.allSettled([
      evaluationService.listDatasets(),
      listAllManagedDatasets(),
      canManage ? listAllPendingCandidates() : Promise.resolve([] as EvaluationV2Candidate[]),
    ])
    const errors: string[] = []
    if (repoResult.status === 'fulfilled') setRepositorySets(repoResult.value)
    else { setRepositorySets([]); errors.push(`项目题集读取失败：${repoResult.reason instanceof Error ? repoResult.reason.message : '服务暂不可用'}`) }
    if (datasetsResult.status === 'fulfilled') setDatasets(datasetsResult.value)
    else { setDatasets([]); errors.push(`管理端题集读取失败：${datasetsResult.reason instanceof Error ? datasetsResult.reason.message : '服务暂不可用'}`) }
    if (candidatesResult.status === 'fulfilled') setCandidates(candidatesResult.value)
    else { setCandidates([]); errors.push(`待核验候选读取失败：${candidatesResult.reason instanceof Error ? candidatesResult.reason.message : '服务暂不可用'}`) }
    setLoadErrors(errors)
    setLoading(false)
    setRefreshing(false)
  }, [canManage])

  useEffect(() => { void load() }, [load])

  const visibleRepositorySets = useMemo(() => repositorySets.filter(item => domain === 'all' || moduleToDomain(item.module) === domain)
    .filter(item => !searchValue || `${item.dataset_id} ${item.module} ${item.dataset_version}`.toLowerCase().includes(searchValue.trim().toLowerCase())), [repositorySets, domain, searchValue])
  const visibleDatasets = useMemo(() => datasets.filter(item => domain === 'all' || moduleToDomain(item.domain) === domain)
    .filter(item => !searchValue || `${item.name} ${item.dataset_key} ${item.domain}`.toLowerCase().includes(searchValue.trim().toLowerCase())), [datasets, domain, searchValue])
  const datasetByKey = useMemo(() => new Map(datasets.map(item => [item.dataset_key, item])), [datasets])
  const visibleCandidates = useMemo(() => candidates.filter(candidate => {
    const key = candidateDatasetKey(candidate)
    const target = datasetByKey.get(key)
    const payload = candidate.payload_json as Record<string, any> | null
    const candidateDomain = candidateTargetDomain(candidate, target)
    const domainMatches = domain === 'all' || candidateDomain === domain
    const sourceMatches = candidateSource === 'all' || candidate.source_kind === candidateSource
      || (candidateSource === 'trace' && candidateIsTrace(candidate))
    const moduleName = candidateDomain ? domainLabel(candidateDomain) : ''
    const queryMatches = !searchValue || `${candidateQuery(candidate)} ${key} ${candidate.candidate_id} ${moduleName} ${target?.name || ''}`.toLowerCase().includes(searchValue.trim().toLowerCase())
    return domainMatches && sourceMatches && queryMatches
  }), [candidates, candidateSource, datasetByKey, domain, searchValue])

  // 来源子页签计数：基于当前模块与搜索过滤后的候选，按来源统计各自页签会展示的条数。
  const candidateSourceCounts = useMemo(() => {
    const base = candidates.filter(candidate => {
      const key = candidateDatasetKey(candidate)
      const target = datasetByKey.get(key)
      const candidateDomain = candidateTargetDomain(candidate, target)
      const domainMatches = domain === 'all' || candidateDomain === domain
      const moduleName = candidateDomain ? domainLabel(candidateDomain) : ''
      const queryMatches = !searchValue || `${candidateQuery(candidate)} ${key} ${candidate.candidate_id} ${moduleName} ${target?.name || ''}`.toLowerCase().includes(searchValue.trim().toLowerCase())
      return domainMatches && queryMatches
    })
    const bySource = (source: CandidateSource) => base.filter(candidate =>
      source === 'all' || candidate.source_kind === source || (source === 'trace' && candidateIsTrace(candidate))).length
    return {
      all: base.length,
      import: bySource('import'),
      document_synthesized: bySource('document_synthesized'),
      trace: bySource('trace'),
      manual: bySource('manual'),
      feedback: base.filter(candidate => candidate.source_kind === 'feedback').length,
    }
  }, [candidates, datasetByKey, domain, searchValue])

  const pendingCountByDataset = useMemo(() => {
    const counts = new Map<string, number>()
    for (const candidate of candidates) {
      const key = candidateDatasetKey(candidate)
      if (key) counts.set(key, (counts.get(key) || 0) + 1)
    }
    return counts
  }, [candidates])

  const moduleStats = useMemo(() => {
    // 总览只展示四个日常模块（rag/sql/cs/travel）；planner、e2e、agent
    // 已从产品入口移除，其仓库题集/历史资产不进入总览卡片。
    return EVAL_MODULES.map(module => {
      const projectCount = repositorySets.filter(item => moduleToDomain(item.module) === module.key).length
      const moduleDatasets = datasets.filter(item => moduleToDomain(item.domain) === module.key)
      const publishedCount = moduleDatasets.filter(item => Boolean(item.latest_version) && (item.latest_status || '').toLowerCase() === 'published').length
      const pendingCount = candidates.filter(candidate => candidateTargetDomain(candidate, datasetByKey.get(candidateDatasetKey(candidate))) === module.key).length
      return { ...module, projectCount, datasetCount: moduleDatasets.length, publishedCount, pendingCount }
    })
  }, [candidates, datasetByKey, datasets, repositorySets])
  const unassignedCandidateCount = useMemo(() => candidates.filter(candidate => !candidateTargetDomain(candidate, datasetByKey.get(candidateDatasetKey(candidate)))).length, [candidates, datasetByKey])

  const sortedVisibleDatasets = useMemo(() => visibleDatasets.slice().sort((left, right) => {
    const rank = (dataset: EvaluationV2Dataset) => {
      if (Boolean(dataset.latest_version) && (dataset.latest_status || '').toLowerCase() === 'published') return 0
      if ((pendingCountByDataset.get(dataset.dataset_key) || 0) > 0) return 1
      if ((dataset.case_count || 0) > 0) return 2
      return 3
    }
    const byUsefulness = rank(left) - rank(right)
    if (byUsefulness) return byUsefulness
    return String(right.updated_at || right.created_at || '').localeCompare(String(left.updated_at || left.created_at || ''))
  }), [pendingCountByDataset, visibleDatasets])

  const totalForSection = section === 'overview' ? 0 : section === 'project' ? visibleRepositorySets.length : section === 'managed' ? visibleDatasets.length : visibleCandidates.length
  const currentPage = Math.min(page, Math.max(0, Math.ceil(totalForSection / PAGE_SIZE) - 1))
  const repositoryPage = visibleRepositorySets.slice(currentPage * PAGE_SIZE, (currentPage + 1) * PAGE_SIZE)
  const datasetPage = sortedVisibleDatasets.slice(currentPage * PAGE_SIZE, (currentPage + 1) * PAGE_SIZE)
  const candidatePage = visibleCandidates.slice(currentPage * PAGE_SIZE, (currentPage + 1) * PAGE_SIZE)
  const selectedDataset = datasets.find(item => item.dataset_id === selectedDatasetId) || null
  const versionsDataset = selectedDatasetId ? selectedDataset : null

  useEffect(() => {
    if (!loading && page !== currentPage) updateLocation({ dataset_page: currentPage ? String(currentPage) : null })
  }, [currentPage, loading, page, updateLocation])

  const openSection = (next: WorkspaceSection) => {
    updateLocation({ dataset_view: next === 'managed' || next === 'overview' ? null : next, dataset_page: null, dataset_id: null })
  }

  const selectSearch = (value: string) => updateLocation({ dataset_q: value || null, dataset_page: null })
  const openVersions = (dataset: EvaluationV2Dataset) => {
    updateLocation({ dataset_id: dataset.dataset_id, dataset_view: 'managed' })
  }

  const openSamples = async (datasetId: string) => {
    setSampleDatasetId(datasetId)
    setSampleData(null)
    setSampleError('')
    try { setSampleData(await evaluationService.getDatasetSamples(datasetId, 8)) }
    catch (cause) { setSampleError(cause instanceof Error ? cause.message : '读取题目样例失败') }
  }

  const openProjectImport = async (item: DatasetCatalogItem, targetDatasetId: string) => {
    setProjectImportLoadingId(item.dataset_id)
    setNotice('')
    try {
      const source = await evaluationService.getProjectDatasetSource(item)
      setProjectImportFile(new File([source.content], source.filename, { type: 'application/x-ndjson' }))
      setProjectImportSource(source)
      setImportDatasetId(targetDatasetId)
      setImportOpen(true)
    } catch (cause) {
      setNotice(cause instanceof Error ? `读取仓库题集失败：${cause.message}` : '读取仓库题集失败，请刷新后重试。')
    } finally { setProjectImportLoadingId('') }
  }

  const startProjectImport = (item: DatasetCatalogItem) => {
    if (!canImport) return
    const targets = datasets.filter(dataset => dataset.domain === item.module)
    if (!targets.length) {
      if (!canManage) {
        setNotice('当前没有 Planner 管理端题集。请管理员先创建目标题集；项目题目仍会经过预检、逐题核验和发布。')
        return
      }
      setProjectImportPending(item)
      setNewOpen(true)
      return
    }
    void openProjectImport(item, targets.length === 1 ? targets[0].dataset_id : '')
  }

  return <div className="space-y-4">
      <TabHeading
        eyebrow={domain === 'all' ? section === 'overview' ? '数据集管理 · 模块总览' : <button type="button" onClick={() => openSection('overview')} className="text-accent hover:underline">← 返回模块总览</button> : `${domainLabel(domain)} · 数据集管理`}
        title={domain === 'all' ? section === 'candidates' ? '全模块候选题池' : '数据集管理' : `${domainLabel(domain)}评测集`}
        description={domain === 'all'
          ? section === 'candidates' ? '这里集中显示各模块待核验候选；每道题都标出目标模块和评测对象，失败 Trace 的发生模块单独显示。' : '按业务模块查看项目题集、已发布题集和待核验候选。空题集只是尚未装入用例，不代表评测失败。'
          : '项目题集是代码仓库里的回归基线；管理端题集经人工核验和发布后才能运行；失败 Trace 和错题先进入本模块候选池。'}
        actions={domain === 'all'
          ? <button type="button" className={ctlGhost} disabled={refreshing || loading} onClick={() => void load(true)}>{refreshing ? '刷新中…' : '刷新总览'}</button>
          : domain !== 'agent' ? <>
          {domain === 'rag' && <button type="button" className={ctlPrimary} disabled={!canManage} onClick={() => setGenerateOpen(true)}><Sparkles size={14} className="mr-1.5 inline" aria-hidden="true" />从知识库生成候选</button>}
          <button type="button" className={domain === 'rag' ? ctl : ctlPrimary} disabled={!canImport} onClick={() => { setImportDatasetId(''); setImportOpen(true) }}><Upload size={14} className="mr-1.5 inline" aria-hidden="true" />导入用例</button>
          <button type="button" className={ctl} disabled={!canManage} onClick={() => setNewOpen(true)}><Plus size={14} className="mr-1.5 inline" aria-hidden="true" />新建题集</button>
          </> : undefined}
      />
      {domain === 'agent' && <p role="status" className="mt-3 rounded-md bg-bg-elevated px-3 py-2 text-xs text-text-secondary">这是历史兼容或未归入六类业务模块的资产，只能在此查阅；请在 RAG、SQL、客服、旅游、Planner / Tool 或企业助手 E2E 下新建评测集。</p>}
      {domain !== 'agent' && !canManage && <p role="status" className="mt-3 rounded-md bg-bg-elevated px-3 py-2 text-xs text-text-secondary">{canImport ? '当前账号可以导入文件候选；创建题集、知识库生成、查看候选和审核发布需要管理员。' : '当前账号只能查看；导入需要编辑权限，创建、生成和审核发布需要管理员。'}</p>}

    {notice && <p role="status" className="rounded-md border border-green-200 bg-green-50 px-3 py-2 text-xs text-green-900">{notice}</p>}

    {section !== 'overview' && <div className="flex flex-wrap items-center justify-between gap-3">
      <div className="flex flex-wrap items-center gap-1 rounded-lg border border-border-subtle bg-surface-base p-1" role="tablist" aria-label="题集来源类型">
        {(['project', 'managed', 'candidates'] as WorkspaceSection[]).map(item => {
          const active = section === item
          const count = item === 'project' ? visibleRepositorySets.length : item === 'managed' ? visibleDatasets.length : visibleCandidates.length
          return <button key={item} type="button" role="tab" aria-selected={active} onClick={() => openSection(item)} className={'rounded-md px-3 py-2 text-xs transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent motion-reduce:transition-none ' + (active ? 'bg-bg-elevated font-medium text-text-primary shadow-sm' : 'text-text-secondary hover:text-text-primary')}>
            {sectionName(item)}<span className="ml-1.5 text-[10px] tabular-nums text-text-muted">{item === 'candidates' && !canManage ? '管理员查看' : `${count}${item === 'candidates' && candidates.length >= 200 ? '+' : ''}`}</span>
          </button>
        })}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <label className="relative">
          <Search size={14} aria-hidden="true" className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-text-muted" />
          <input aria-label="搜索当前列表" value={searchValue} onChange={event => selectSearch(event.target.value)} placeholder="搜索名称、题目或标识" className={`${ctl} w-56 pl-8`} />
        </label>
        <button type="button" className={ctlGhost} disabled={refreshing || loading} onClick={() => void load(true)}>{refreshing ? '刷新中…' : '刷新'}</button>
      </div>
    </div>}

    {loadErrors.map(error => <p key={error} role="alert" className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">{error}</p>)}

    {section === 'overview' && <section aria-label="评测模块数据集总览" className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
      {moduleStats.map(module => <button key={module.key} type="button" data-module-key={module.key} onClick={() => onSelectDomain?.(module.key)} className="group rounded-xl border border-border-subtle bg-surface-base p-4 text-left transition-colors hover:border-accent/50 hover:bg-bg-elevated focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent motion-reduce:transition-none">
        <span className="flex items-center justify-between gap-3"><b className="text-sm font-semibold text-text-primary">{module.label}</b><ArrowRight size={15} className="text-text-muted transition-transform group-hover:translate-x-0.5 motion-reduce:transition-none" aria-hidden="true" /></span>
        <span className="mt-3 grid grid-cols-3 gap-2 border-y border-border-subtle py-3 text-[11px]">
          <span><span className="block text-text-muted">项目题集</span><b className="mt-0.5 block tabular-nums text-text-primary">{loading ? '—' : module.projectCount}</b></span>
          <span><span className="block text-text-muted">管理端题集</span><b className="mt-0.5 block tabular-nums text-text-primary">{loading ? '—' : module.datasetCount}</b></span>
          <span><span className="block text-text-muted">待核验</span><b className="mt-0.5 block tabular-nums text-text-primary">{!canManage ? '管理员可见' : loading ? '—' : `${module.pendingCount} 题`}</b></span>
        </span>
        <span className="mt-3 block text-[11px] text-text-secondary">{loading ? '正在读取…' : module.datasetCount === 0
          ? '还没有管理端题集 · 进入后可新建或导入'
          : module.publishedCount > 0 ? `${module.publishedCount} 套可运行版本` : '暂无可运行版本 · 核验通过后发布'}</span>
      </button>)}
      {canManage && unassignedCandidateCount > 0 && <div className="rounded-xl border border-amber-200 bg-amber-50 p-4 md:col-span-2 xl:col-span-3">
        <div className="flex flex-wrap items-center justify-between gap-3"><div><b className="text-sm text-amber-950">有 {unassignedCandidateCount} 条候选没有目标模块</b><p className="mt-1 text-xs text-amber-900">先到候选池确认它要进入哪个模块的评测集，再做审核；不会自动塞进其他模块。</p></div><button type="button" className={ctl} onClick={() => openSection('candidates')}>查看未归类候选</button></div>
      </div>}
      {canManage && candidates.length > 0 && <div className="md:col-span-2 xl:col-span-3"><button type="button" className={`${ctlGhost} w-full justify-center`} onClick={() => openSection('candidates')}>查看全部 {candidates.length} 条待核验候选 →</button></div>}
    </section>}

    {section === 'project' && <Card title="项目题集" subtitle="随项目代码维护的回归基线；可查看样例，但它不等同于管理端已发布版本。">
      {loading ? <Empty text="正在读取项目题集…" /> : repositoryPage.length === 0 ? <Empty text={searchValue ? '没有匹配的项目题集。' : '当前模块还没有项目题集。'} /> : <TableWrap minWidth={850}>
        <thead className="bg-bg-elevated"><tr><Th>题集</Th><Th>模块</Th><Th>版本</Th><Th end>题数</Th><Th>核验状态</Th><Th>最近运行</Th><Th end>操作</Th></tr></thead>
        <tbody className="divide-y divide-border-subtle">{repositoryPage.map(item => {
          const last = item.latest_run as { timestamp?: string } | null | undefined
          return <tr key={`${item.module}:${item.dataset_id}`}>
            <Td><span className="block font-medium text-text-primary">{item.dataset_id}</span><span className="text-[11px] text-text-muted">仓库目录 · {item.kind === 'probe' ? '探针题集' : '核心题集'}</span></Td>
            <Td><Badge text={domainLabel(moduleToDomain(item.module))} tone="blue" /></Td>
            <Td>{item.dataset_version}</Td><Td end>{item.case_count}</Td>
            <Td><StatusBadge status={item.review_status || 'unknown'} /></Td><Td>{last?.timestamp ? timeShort(last.timestamp) : '暂无记录'}</Td>
            <Td end><div className="flex justify-end gap-1.5"><button type="button" className={ctl} onClick={() => void openSamples(item.dataset_id)}>看题目样例</button><button type="button" className={ctlPrimary} disabled={!canManage || item.module !== 'rag'} title={item.module === 'rag' ? '自动核验后发布为日常回归版本；失败题转入人工错题集' : '当前仅 RAG 支持一键同步'} onClick={() => { setSyncProject({ module: item.module, selection: null, caseCount: item.case_count }); setSyncNotice('') }}>同步到管理端</button>{item.module === 'planner' && <button type="button" className={ctlPrimary} disabled={!canImport || projectImportLoadingId === item.dataset_id} onClick={() => startProjectImport(item)}>{projectImportLoadingId === item.dataset_id ? '读取中…' : '导入候选'}</button>}</div></Td>
          </tr>
        })}</tbody>
      </TableWrap>}
      {repositorySets.length > 0 && <p className="mt-3 text-[11px] text-text-muted">项目题集共 {visibleRepositorySets.length} 套。Planner 可直接把仓库题目带入管理端待核验候选；审核并发布后再配置方案。其他模块仍走各自的导入或生成流程。</p>}
      <Pagination page={currentPage} pageSize={PAGE_SIZE} total={totalForSection} onPageChange={next => updateLocation({ dataset_page: next ? String(next) : null })} />
    </Card>}

    {section === 'managed' && <Card title="管理端题集" subtitle="发布版本不能覆盖；审核后的新内容会作为新版本发布。先显示可运行和待核验题集，空题集排在后面。">
      {loading ? <Empty text="正在读取管理端题集…" /> : datasetPage.length === 0 ? <div className="py-8 text-center">
        <Database size={26} aria-hidden="true" className="mx-auto text-text-muted" />
        <p className="mt-2 text-sm font-medium text-text-primary">{searchValue ? '没有匹配的管理端题集' : '这个范围还没有管理端题集'}</p>
        <p className="mt-1 text-xs text-text-muted">{searchValue ? '没有匹配的管理端题集。' : '先在页面右上角新建题集，再导入或生成候选；审核并发布后才能配置方案。'}</p>
      </div> : <div className="grid gap-3 lg:grid-cols-2">
        {datasetPage.map(dataset => <DatasetCard key={dataset.dataset_id} dataset={dataset} pendingCount={canManage ? pendingCountByDataset.get(dataset.dataset_key) || 0 : null} canManage={canManage} canImport={canImport} onImport={() => { setImportDatasetId(dataset.dataset_id); setImportOpen(true) }} onVersions={() => openVersions(dataset)} onConfigure={() => setPlanDataset(dataset)} onArchive={() => {
          evaluationService.archiveV2Dataset(dataset.dataset_id).then(result => {
            setNotice(`已归档 SQL 题集「${dataset.name}」：保留题目、版本、${result.archived.suites} 套方案、候选与运行历史。`)
            void load(true)
          }).catch(cause => setNotice(`归档失败：${cause instanceof Error ? cause.message : '服务暂不可用'}`))
        }} onDelete={() => {
          evaluationService.deleteV2Dataset(dataset.dataset_id).then(result => {
            const d = result.deleted
            setNotice(`已删除题集「${dataset.name}」：版本与题目条目、方案 ${d.suites} 套（版本 ${d.suite_versions} 个）、候选 ${d.candidates} 条、用例 ${d.cases} 条。历史运行记录保留。`)
            void load(true)
          }).catch(cause => setNotice(`删除失败：${cause instanceof Error ? cause.message : '服务暂不可用'}`))
        }} />)}
      </div>}
      <Pagination page={currentPage} pageSize={PAGE_SIZE} total={totalForSection} onPageChange={next => updateLocation({ dataset_page: next ? String(next) : null })} />
    </Card>}

    {section === 'candidates' && <Card title="候选用例待核验" subtitle="候选来自文件导入、Ragas 混合生成、失败 Trace 和人工补题；核验完成前不会进入任何已发布版本。">
      {!canManage ? <div className="py-8 text-center"><p className="text-sm font-medium text-text-primary">候选列表需要管理员权限</p><p className="mt-1 text-xs text-text-muted">编辑者提交的文件会进入待核验队列，请管理员在此逐题确认标准答案和依据。</p></div> : <>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
        {domain === 'all' && <label className="flex items-center gap-2 text-xs text-text-secondary">目标模块
          <select aria-label="按候选目标模块筛选" className={ctl} value="all" onChange={event => onSelectDomain?.(event.target.value as DomainFilter, true)}>
            <option value="all">全部模块</option>{moduleStats.map(module => <option key={module.key} value={module.key}>{module.label}</option>)}
          </select>
        </label>}
        <span className="text-[11px] text-text-muted">Trace 的实际回答只作线索，不能直接作为标准答案。</span>
      </div>
      <div role="tablist" aria-label="候选来源分页" className="mb-3 flex flex-wrap items-center gap-1.5 border-b border-border-subtle pb-2">
        {([['all', '全部'], ['import', '文件导入'], ['document_synthesized', '知识库生成'], ['trace', '失败 Trace'], ['manual', '人工补题']] as const).map(([value, label]) => {
          const selected = candidateSource === value
          const count = candidateSourceCounts[value as keyof typeof candidateSourceCounts] ?? 0
          return <button key={value} type="button" role="tab" aria-selected={selected} onClick={() => updateLocation({ candidate_source: value === 'all' ? null : value, dataset_page: null })} className={'rounded-md px-2.5 py-1.5 text-xs transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent motion-reduce:transition-none ' + (selected ? 'bg-accent-soft font-medium text-accent' : 'text-text-secondary hover:bg-bg-elevated hover:text-text-primary')}>
            {label}<span className={'ml-1.5 tabular-nums ' + (selected ? 'text-accent' : 'text-text-muted')}>{count}</span>
          </button>
        })}
      </div>
      {candidateSource === 'trace' && <div className="mb-3 rounded-md border border-amber-200 bg-amber-50/70 px-3 py-2.5 text-xs leading-5 text-amber-950 dark:border-amber-900 dark:bg-amber-950/30 dark:text-amber-100"><p>失败 Trace 回流的题目在这里核验：原 Trace 只提供问题与实际回答线索；标准答案和证据必须人工依据原文补齐后才能批准，实际回答永远不会自动成为标准答案。</p></div>}
      {candidateSource === 'feedback' && <div className="mb-3 rounded-md border border-border-subtle bg-bg-elevated px-3 py-2.5 text-xs text-text-secondary"><p>业务反馈入口尚未上线；当前列表仅展示已通过历史链接进入候选池的反馈题。</p></div>}
      {loading ? <Empty text="正在读取待核验候选…" /> : candidatePage.length === 0 ? <Empty text={candidateEmptyText(candidateSource, searchValue)} /> : <TableWrap minWidth={1020}>
        <thead className="bg-bg-elevated"><tr><Th>来源</Th><Th>问题</Th><Th>目标模块 / 评测对象</Th><Th>证据 / Trace</Th><Th>状态</Th><Th end>操作</Th></tr></thead>
        <tbody className="divide-y divide-border-subtle">{candidatePage.map(candidate => {
          const key = candidateDatasetKey(candidate)
          const target = datasetByKey.get(key)
          const payload = candidate.payload_json as Record<string, any> | null
          const evidence = Array.isArray(payload?.proposed_evidence) ? payload.proposed_evidence : []
          const traceId = candidateTraceId(candidate)
          const isTrace = candidateIsTrace(candidate)
          const targetDomain = candidateTargetDomain(candidate, target)
          const knowledgeSource = String(evidence[0]?.kb_id || '')
          return <tr key={candidate.candidate_id}>
            <Td><Badge text={isTrace ? '失败 Trace' : sourceLabel(candidate.source_kind)} tone={isTrace ? 'warn' : candidate.source_kind === 'document_synthesized' ? 'accent' : 'gray'} /><span className="mt-1 block font-mono text-[10px] text-text-muted">{candidate.candidate_id.slice(0, 8)}</span>{isTrace && <span className="mt-1 block max-w-40 text-[10px] text-text-muted">发生于：{candidateTraceOrigin(candidate)}</span>}</Td>
            <Td className="max-w-[320px]"><span className="line-clamp-2 text-text-primary">{candidateQuery(candidate) || '问题缺失'}</span></Td>
            <Td>{targetDomain ? <Badge text={domainLabel(targetDomain)} tone="blue" /> : <Badge text="模块待确认" tone="warn" />}<span className="mt-1 block text-text-primary">{target?.name || (key ? '评测对象未找到' : '未关联评测对象')}</span><span className="text-[10px] text-text-muted">{target?.dataset_key || key || '需先分配到对应模块题集'}</span></Td>
            <Td>{traceId ? <a href={`/observability/traces/${encodeURIComponent(traceId)}`} target="_blank" rel="noreferrer" className="font-mono text-[11px] text-accent hover:underline">Trace {traceId.slice(0, 12)}</a> : evidence.length ? <><span>{evidence.length} 条原文引用</span><span className="mt-0.5 block text-[10px] text-text-muted">知识库 {knowledgeSource || '未标注'}</span></> : <span className="text-amber-700">暂无证据</span>}</Td>
            <Td><Badge text={candidate.review_status === 'needs_evidence' ? '需补证据' : '待人工核验'} tone="warn" /></Td>
            <Td end><button type="button" className={ctlPrimary} disabled={!canManage || !target} onClick={() => setReviewCandidate(candidate)}>{candidate.review_status === 'needs_evidence' ? '补充证据' : '打开核验'}</button></Td>
          </tr>
        })}</tbody>
      </TableWrap>}
      {visibleCandidates.length > 0 && <Pagination page={currentPage} pageSize={PAGE_SIZE} total={totalForSection} onPageChange={next => updateLocation({ dataset_page: next ? String(next) : null })} />}
      {onGoTraces && (candidateSource === 'all' || candidateSource === 'trace') && <button type="button" className={`${ctlGhost} mt-2`} onClick={onGoTraces}>去失败 Trace 页挑选错题</button>}
      </>}
    </Card>}

    {sampleDatasetId && <Drawer open title={`项目题集样例 · ${sampleDatasetId}`} subtitle={sampleData ? `只读展示 ${sampleData.samples.length} / ${sampleData.total} 条题目` : '正在读取脱敏样例…'} onClose={() => setSampleDatasetId('')}>
      {sampleError && <div className="space-y-2"><p role="alert" className="text-xs text-red-700">{sampleError}</p><button type="button" className={ctl} onClick={() => void openSamples(sampleDatasetId)}>重试</button></div>}
      {!sampleData && !sampleError && <Empty text="正在读取题目样例…" />}
      {sampleData?.samples.map(sample => <article key={sample.id} className="mb-3 rounded-lg border border-border-subtle p-3">
        <div className="flex flex-wrap items-center gap-2"><span className="font-mono text-[11px] text-text-muted">{sample.id}</span>{sample.tier && <Badge text={sample.tier} tone="gray" />}</div>
        {sample.input_summary && <p className="mt-2 text-xs text-text-secondary"><b className="text-text-primary">问题：</b>{sample.input_summary}</p>}
        {sample.expected_summary && <p className="mt-1 text-xs text-text-secondary"><b className="text-text-primary">标准结果：</b>{sample.expected_summary}</p>}
      </article>)}
    </Drawer>}

    {newOpen && <CreateDatasetDialog
      domain={domain}
      initialKey={projectImportPending ? `${projectImportPending.module}_project_${projectImportPending.dataset_version.replace(/[^a-zA-Z0-9]+/g, '_').toLowerCase()}`.slice(0, 64) : ''}
      initialName={projectImportPending ? `${domainLabel(moduleToDomain(projectImportPending.module))}项目题集 · v${projectImportPending.dataset_version}` : ''}
      initialDescription={projectImportPending ? `承接仓库项目题集 ${projectImportPending.dataset_id} v${projectImportPending.dataset_version}。导入后仍需逐题核验并发布，才可运行。` : ''}
      onClose={() => { setNewOpen(false); setProjectImportPending(null) }}
      onCreated={dataset => {
        setNewOpen(false)
        setDatasets(current => [dataset, ...current.filter(item => item.dataset_id !== dataset.dataset_id)])
        void load(true)
        const pending = projectImportPending
        setProjectImportPending(null)
        if (pending) void openProjectImport(pending, dataset.dataset_id)
      }}
    />}
    {importOpen && <ImportDatasetDialog
      domain={domain}
      datasets={datasets}
      initialDatasetId={importDatasetId}
      initialFile={projectImportFile}
      projectSource={projectImportSource}
      onClose={() => { setImportOpen(false); setImportDatasetId(''); setProjectImportFile(null); setProjectImportSource(null) }}
      onImported={result => {
        setImportOpen(false); setImportDatasetId(''); setProjectImportFile(null); setProjectImportSource(null)
        if (canManage) openSection('candidates')
        else setNotice(`${result.candidate_count} 条候选已提交，需管理员逐题核验后才能进入正式版本。`)
        void load(true)
      }}
    />}
    {generateOpen && <GenerateRagasDialog onClose={() => setGenerateOpen(false)} onFinished={() => { void load(true) }} />}
    {syncProject && <Drawer open title={`同步到管理端 · ${syncProject.module}`} subtitle={`自动核验通过的题发布为日常回归新版本；核验失败的题转入人工错题集候选池。本次目标：${syncProject.caseCount} 题。`} onClose={() => setSyncProject(null)} width="max-w-2xl"
      footer={<div className="flex flex-wrap items-center justify-between gap-2"><p className="text-[11px] text-text-muted">删除/同步操作均写入审计日志；历史运行记录不受影响。</p><button type="button" className={ctlPrimary} disabled={syncPending || !syncDailyId || !syncManualId || syncSnapshotId.trim().length < 8} onClick={() => {
        setSyncPending(true); setSyncNotice('')
        evaluationService.syncProjectSuite({ module: syncProject.module, selection: syncProject.selection, snapshot_id: syncSnapshotId.trim(), daily_dataset_id: syncDailyId, manual_dataset_id: syncManualId })
          .then(result => {
            const manualList = result.manual.map(item => `${item.case}：${item.reason}`).join('；')
            setSyncNotice(`同步完成：共 ${result.total} 题，自动批准并发布 ${result.auto_approved} 题${result.published_version ? `（新版本 v${result.published_version}）` : ''}，转人工 ${result.to_manual} 题。${manualList ? `失败原因——${manualList}` : ''}`)
            void load(true)
          })
          .catch(cause => { setSyncNotice(`同步失败：${cause instanceof Error ? cause.message : '服务暂不可用'}`); setSyncPending(false) })
      }}>{syncPending ? '同步中…' : '开始同步'}</button></div>}>
      <div className="space-y-3">
        {syncNotice && <p role="status" className="rounded-md border border-border-subtle bg-bg-elevated p-2.5 text-xs leading-5 text-text-secondary">{syncNotice}</p>}
        <label className="block text-xs font-medium text-text-primary">日常回归集（自动核验通过的题发布到这里）
          <select aria-label="同步目标日常集" value={syncDailyId} onChange={event => setSyncDailyId(event.target.value)} className={`${ctl} mt-1.5 w-full`}>
            <option value="">选择已发布过版本的管理端题集</option>
            {datasets.filter(item => moduleToDomain(item.domain) === moduleToDomain(syncProject.module)).map(item => <option key={item.dataset_id} value={item.dataset_id}>{item.name}（{item.dataset_key}）</option>)}
          </select>
        </label>
        <label className="block text-xs font-medium text-text-primary">人工错题集（自动核验失败的题转入这里）
          <select aria-label="同步目标人工集" value={syncManualId} onChange={event => setSyncManualId(event.target.value)} className={`${ctl} mt-1.5 w-full`}>
            <option value="">选择人工错题集</option>
            {datasets.filter(item => moduleToDomain(item.domain) === moduleToDomain(syncProject.module)).map(item => <option key={item.dataset_id} value={item.dataset_id}>{item.name}（{item.dataset_key}）</option>)}
          </select>
        </label>
        <label className="block text-xs font-medium text-text-primary">知识库快照 ID
          <input aria-label="同步用知识库快照 ID" value={syncSnapshotId} onChange={event => setSyncSnapshotId(event.target.value)} placeholder="如 ac75ddd028734aa7ae93b584（rag_eval_kb 基线快照）" className={`${ctl} mt-1.5 w-full font-mono`} />
        </label>
        <p className="text-[11px] leading-5 text-text-muted">自动核验规则：题目声明的来源文件哈希在快照中唯一匹配，且标准答案引文恰好命中一个稳定锚点；任一不满足即转人工错题集。通过审核记录与审计日志全程留痕。</p>
      </div>
    </Drawer>}
    {reviewCandidate && <CandidateReviewDrawer key={reviewCandidate.candidate_id} candidate={reviewCandidate} dataset={datasetByKey.get(candidateDatasetKey(reviewCandidate)) || null} onClose={() => setReviewCandidate(null)} onReviewed={() => { setReviewCandidate(null); void load(true) }} />}
    {versionsDataset && <DatasetVersionsDrawer dataset={versionsDataset} canManage={canManage} onClose={() => updateLocation({ dataset_id: null })} onConfigure={() => { setPlanDataset(versionsDataset); updateLocation({ dataset_id: null }) }} onChanged={() => void load(true)} />}
    {planDataset && <CreateEvaluationPlanDialog dataset={planDataset} onClose={() => setPlanDataset(null)} onPublished={suiteVersionId => { setPlanDataset(null); onGoRuns(suiteVersionId) }} />}
  </div>
}

function DatasetCard({ dataset, pendingCount, canManage, canImport, onImport, onVersions, onConfigure, onArchive, onDelete }: {
  dataset: EvaluationV2Dataset
  pendingCount: number | null
  canManage: boolean
  canImport: boolean
  onImport: () => void
  onVersions: () => void
  onConfigure: () => void
  onArchive: () => void
  onDelete: () => void
}) {
  const hasPublishedVersion = Boolean(dataset.latest_version) && (dataset.latest_status || '').toLowerCase() === 'published'
  const caseCount = dataset.case_count || 0
  const knownPendingCount = pendingCount ?? 0
  const lifecycle = hasPublishedVersion
    ? `可运行版本 v${dataset.latest_version}`
    : pendingCount === null
      ? '发布与待核验状态需管理员确认'
      : knownPendingCount > 0
      ? `待核验 ${knownPendingCount} 题`
      : caseCount > 0
        ? `${caseCount} 条已核验用例待发布`
        : '空题集 · 尚未导入用例'
  const handleDelete = () => {
    const scope = hasPublishedVersion
      ? `该题集已有发布版本（v${dataset.latest_version}${caseCount ? `，${caseCount} 题` : ''}）。`
      : knownPendingCount > 0 ? `该题集还有 ${knownPendingCount} 条待核验候选。` : '该题集当前没有发布版本和候选。'
    if (!window.confirm(`确定删除题集「${dataset.name}」？\n${scope}\n将连带删除其发布版本、绑定方案、待核验候选与正式用例；已有评测运行记录保留（读运行快照）。此操作不可恢复。`)) return
    onDelete()
  }
  const canArchiveSql = dataset.domain === 'sql' && dataset.dataset_key !== 'qa_sql_re001_20261209'
  const handleArchive = () => {
    if (!window.confirm(`确定归档 SQL 题集「${dataset.name}」？\n题目、候选、发布版本、方案和运行历史都会保留，只从活动题集列表隐藏。`)) return
    onArchive()
  }
  return <article className="rounded-lg border border-border-subtle bg-surface-base p-4 transition-colors hover:border-border-default motion-reduce:transition-none">
    <div className="flex flex-wrap items-start justify-between gap-3">
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="truncate text-sm font-semibold text-text-primary">{dataset.name}</h3>
          <StatusBadge status={dataset.status || 'active'} />
          <Badge text={hasPublishedVersion ? '正式资产' : '草稿'} tone={hasPublishedVersion ? 'good' : 'gray'} />
        </div>
        <p className="mt-1 break-all font-mono text-[10px] text-text-muted">{dataset.dataset_key}</p>
      </div>
      <Badge text={domainLabel(moduleToDomain(dataset.domain))} tone="blue" />
    </div>
    {dataset.description && <p className="mt-3 line-clamp-2 text-xs leading-5 text-text-secondary"><span className="font-medium text-text-muted">说明：</span>{dataset.description}</p>}
    <div className="mt-4 border-y border-border-subtle py-3">
      <Badge text={lifecycle} tone={hasPublishedVersion ? 'good' : pendingCount === null ? 'gray' : knownPendingCount > 0 ? 'warn' : 'gray'} />
      <p className="mt-2 text-[11px] leading-5 text-text-secondary">{hasPublishedVersion
        ? knownPendingCount > 0 ? `另有 ${knownPendingCount} 条候选待核验；核验后可发布新版本，不影响当前版本。` : '这个版本可用于创建评测方案；后续修改会生成新版本。'
        : pendingCount === null ? '当前账号看不到待核验队列；如需确认是否有候选，请联系管理员。'
        : knownPendingCount > 0 ? '候选尚未核验，不能运行。请先逐题检查答案和依据。'
          : caseCount > 0 ? '这些用例尚未形成可运行版本；请检查版本与候选，再发布新版本。'
            : '这是一个空题集，不是评测失败。导入或生成候选并完成核验后，才能发布和运行。'}</p>
    </div>
    <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
      <span className="text-[10px] text-text-muted">{hasPublishedVersion ? `最近发布 v${dataset.latest_version}` : '发布前可调整候选'}</span>
      <div className="flex gap-1.5">
        {!hasPublishedVersion && pendingCount === 0 && canImport && <button type="button" className={ctl} onClick={onImport}><Upload size={13} className="mr-1 inline" aria-hidden="true" />导入到此题集</button>}
        <button type="button" className={ctl} onClick={onVersions}><History size={13} className="mr-1 inline" aria-hidden="true" />用例与版本</button>
        {canManage && hasPublishedVersion && <button type="button" className={ctlPrimary} onClick={onConfigure}><FileCheck2 size={13} className="mr-1 inline" aria-hidden="true" />配置方案</button>}
        {canManage && canArchiveSql && <button type="button" className={ctl} title="保留题目、版本、方案和运行历史" onClick={handleArchive}>归档保留</button>}
        {canManage && dataset.domain !== 'sql' && <button type="button" className={ctl} onClick={handleDelete}>删除</button>}
      </div>
    </div>
  </article>
}
