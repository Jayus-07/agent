'use client'

/**
 * 运行评测：发起评测（确认单）+ 统一执行记录列表（批次 1.1 UX 重设计）。
 *
 * - 执行记录：三来源（Prompt 发布评测 / CLI 台账 / V2 方案运行）合并为单一
 *   时间倒序列表，来源徽标区分（业界"一次测评 = 一条 Run"形态）；
 *   发布评测/CLI 台账行点开逐题抽屉，V2 行保留整页详情与 Gate 审批。
 * - 发起评测 = 确认单：必填仅"被测 Prompt + 候选版本"，对比基线/题集/判分/门禁
 *   由系统按域自动推导并明示；RAG 域额外开放方式与知识库选择。
 * - 批次 1.1 保留三个一级标签（用户拍板），本组件是"运行评测"标签的内部。
 */

import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ArrowRight, Play, RotateCw, X } from 'lucide-react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  evaluationService,
  type EvaluationV2Gate,
  type EvaluationSuite,
  type EvaluationV2Run,
} from '@/api/evaluation'
import { createIdempotencyKey, errMessage } from '@/api/client'
import { promptsService, type PromptListItem, type PromptReleaseRecord } from '@/api/prompts'
import { PROMPT_RELEASE_SUITE } from '@/config/promptRelease'
import { atLeast } from '@/lib/auth'
import { Badge, Card, ctl, ctlGhost, ctlPrimary, Empty, modeShort, MODE_LABELS, StatusBadge, TabHeading, TableWrap, Td, Th, timeShort } from './evalUi'
import {
  EVAL_DOMAINS,
  domainLabel,
  moduleToDomain,
  promptKeyToDomain,
  type DomainFilter,
} from '../domains'
import { evaluationExecutionStatus, evaluationGateStatus, formatEvaluationGateReason } from '../evaluationRunFormatting'
import RunHistoryDetail from './RunHistoryDetail'
import EvalRunDetailDrawer from './EvalRunDetailDrawer'
import RunCompareDrawer from './RunCompareDrawer'
import RagasSuiteConfigPanel, { DEFAULT_RAGAS_SUITE_CONFIG, type RagasSuiteConfig } from '../RagasSuiteConfigPanel'

const TERMINAL = new Set(['completed', 'failed', 'cancelled', 'blocked'])
const RUN_PAGE_SIZE = 10
const RELEASE_TERMINAL = new Set(['failed', 'passed', 'approved', 'published', 'rolled_back'])

const TARGET_LABELS: Record<string, string> = {
  rag: '知识检索与回答（RAG）',
  sql: '企业数据查询（SQL）',
  cs: '客服规则与能力',
  travel: '旅游行程能力',
  planner: 'Planner 计划生成',
  'travel-provider': '旅游供应商模拟',
  e2e: '产品工作流',
}
const ASSESSMENT_LABELS: Record<string, string> = {
  contract_check: '规则与契约检查',
  simulation: '模拟运行',
  runtime: '运行时评测',
}
const assessmentLabel = (kind?: string) => ASSESSMENT_LABELS[kind || ''] ?? '未登记评测方式'
const suiteTargetKey = (suite: EvaluationSuite) => suite.evaluation_target?.id || suite.module
const suiteDatasetKey = (suite: EvaluationSuite) => suite.dataset_version_id || suite.suite_version_id || ''
const targetLabel = (id: string) => TARGET_LABELS[id] || '未登记对象'
const knownTarget = (id?: string) => id && Object.hasOwn(TARGET_LABELS, id) ? id : ''


type RunPane = 'launch' | 'history'
type RagRunMode = 'offline' | 'semantic' | 'ragas' | 'self+ragas'
type CsRunMode = 'offline' | 'cs_full_path_readonly'
type TravelRunMode = 'offline' | 'travel_live'
/** 统一执行记录的来源徽标（来源收敛展示，不改落库结构）。 */
type HistorySource = 'release' | 'ledger' | 'v2'

const SOURCE_LABELS: Record<HistorySource, string> = {
  release: '发布评测',
  ledger: 'CLI 台账',
  v2: 'V2 运行',
}

/** SQL 发布评测的套件标记：canonical 内置集，runner 不依赖 suite 参数（仅记录可读性）。 */
const SQL_RELEASE_SUITE = 'sql_canonical'

function promptVersionLabel(prompt: PromptListItem): string {
  const labels: string[] = []
  if (prompt.active_version != null) labels.push(`现网 v${prompt.active_version}`)
  else labels.push('尚未发布')
  if (prompt.latest_version_number != null && prompt.latest_version_number !== prompt.active_version) {
    labels.push(`最新保存 v${prompt.latest_version_number}`)
  }
  return `（${labels.join(' · ')}）`
}

interface UnifiedRunRow {
  key: string
  source: HistorySource
  time: string | null
  domain: string
  target: string
  targetSub: string
  suite: string
  status: React.ReactNode
  result: React.ReactNode
  gate: React.ReactNode
  actor: string
  /** release 行内门禁展开所需 */
  record?: PromptReleaseRecord
  /** v2 行操作（运行详情/Gate/取消/重试）所需 */
  v2Run?: EvaluationV2Run
}

export default function RunsTab({
  promptPrefill,
  suiteVersionPrefill,
  focusRunId,
  historyTargetPrefill,
  historyPagePrefill,
  historyOpen,
  onRunLocationChange,
  domain = 'all',
  onGoCompare,
}: {
  promptPrefill?: { key: string; version: string } | null
  suiteVersionPrefill?: string
  focusRunId?: string | null
  historyTargetPrefill?: string
  historyPagePrefill?: number
  historyOpen?: boolean
  onRunLocationChange?: (runId: string, targetId: string, history: boolean, page: number) => void
  domain?: DomainFilter
  onGoCompare?: (runId: string) => void
}) {
  const queryClient = useQueryClient()
  const allowed = atLeast('super_admin')
  const [runPane, setRunPane] = useState<RunPane>(focusRunId || historyOpen ? 'history' : 'launch')
  const [targetId, setTargetId] = useState('')
  const [overridePrefill, setOverridePrefill] = useState(false)
  const [datasetKey, setDatasetKey] = useState('')
  const [historyTargetId, setHistoryTargetId] = useState(knownTarget(historyTargetPrefill))
  const [historyPage, setHistoryPage] = useState(() => Math.max(0, Math.min(10000, Math.trunc(historyPagePrefill || 0))))
  const [suiteVersionId, setSuiteVersionId] = useState('')
  const [suiteKbId, setSuiteKbId] = useState('')
  const [suiteMode, setSuiteMode] = useState<RagRunMode>('offline')
  const [sqlMode, setSqlMode] = useState<'offline' | 'sql_readonly'>('offline')
  const [sqlTargetId, setSqlTargetId] = useState('')
  const [plannerMode, setPlannerMode] = useState<'offline' | 'planner_live'>('offline')
  const [csMode, setCsMode] = useState<CsRunMode>('offline')
  const [travelMode, setTravelMode] = useState<TravelRunMode>('offline')
  const [relKey, setRelKey] = useState('')
  const [relVersion, setRelVersion] = useState('')
  const [relMode, setRelMode] = useState('self+ragas')
  const [relNote, setRelNote] = useState('')
  const [ragasSuite, setRagasSuite] = useState<RagasSuiteConfig>(DEFAULT_RAGAS_SUITE_CONFIG)
  const [expandedReleaseId, setExpandedReleaseId] = useState('')
  const [detailRunId, setDetailRunId] = useState(focusRunId || '')
  // 发布评测 / CLI 台账的逐题抽屉（读报告文件口径，与 V2 整页详情互斥）
  const [detailEvalRun, setDetailEvalRun] = useState('')
  // 批次 6c：发布评测运行对比抽屉（预选记录 = 对比侧）
  const [compareReleaseId, setCompareReleaseId] = useState('')
  // 批次 6c：CLI 台账去重——prompt_publish 触发的台账与发布评测重复，默认隐藏
  const [showAllLedger, setShowAllLedger] = useState(false)
  const [gateRunId, setGateRunId] = useState('')
  const [busy, setBusy] = useState(false)
  const [cancelPendingId, setCancelPendingId] = useState('')
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')

  const suitesQuery = useQuery({
    queryKey: ['admin', 'evaluation-v2-suites-options'],
    enabled: allowed,
    queryFn: () => evaluationService.listSuites(),
  })
  const suites = useMemo(() => (suitesQuery.data ?? []).filter(suite =>
    typeof suite.suite_version_id === 'string'
    && /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(suite.suite_version_id),
  ), [suitesQuery.data])
  const domainSuites = useMemo(() => {
    if (domain === 'all') return suites
    return suites.filter(s => moduleToDomain(s.module) === domain)
  }, [suites, domain])

  const availableTargets = useMemo(() => [...new Set(domainSuites.map(suiteTargetKey))], [domainSuites])
  const prefilledSuite = overridePrefill ? undefined : domainSuites.find(suite => suite.suite_version_id === suiteVersionPrefill)
  const effectiveTarget = availableTargets.includes(targetId) ? targetId
    : prefilledSuite ? suiteTargetKey(prefilledSuite) : ''
  const scopedSuites = domainSuites.filter(suite => suiteTargetKey(suite) === effectiveTarget)
  const availableDatasets = new Map(scopedSuites.map(suite => [suiteDatasetKey(suite), suite]))
  const effectiveDataset = availableDatasets.has(datasetKey) ? datasetKey
    : prefilledSuite && suiteTargetKey(prefilledSuite) === effectiveTarget ? suiteDatasetKey(prefilledSuite) : ''
  const availablePresets = scopedSuites.filter(suite => suiteDatasetKey(suite) === effectiveDataset)
  const selectedSuite = availablePresets.find(suite => suite.suite_version_id === suiteVersionId)
    ?? (availablePresets.length === 1 ? availablePresets[0] : undefined)

  useEffect(() => {
    if (suiteVersionPrefill) {
      setOverridePrefill(false)
      setTargetId('')
      setDatasetKey('')
      setSuiteVersionId(suiteVersionPrefill)
    }
  }, [suiteVersionPrefill])

  useEffect(() => {
    if (selectedSuite) {
      setSuiteKbId(selectedSuite.kb_id || '')
    }
  }, [selectedSuite?.suite_version_id])

  const optionsQuery = useQuery({
    queryKey: ['admin', 'evaluation-center-run-options'],
    enabled: allowed,
    queryFn: async () => {
      const promptItems = await promptsService.list().catch(() => [] as PromptListItem[])
      return { promptKeys: promptItems }
    },
  })
  const promptKeys: PromptListItem[] = optionsQuery.data?.promptKeys ?? []
  const domainPromptKeys = useMemo(
    () => domain === 'all' ? promptKeys : promptKeys.filter(item => promptKeyToDomain(item.key) === domain),
    [promptKeys, domain],
  )
  const runsQuery = useQuery({
    queryKey: ['admin', 'evaluation-v2-runs', historyPage, historyTargetId],
    enabled: allowed && runPane === 'history' && !detailRunId,
    queryFn: async () => {
      const rows = historyTargetId
        ? await evaluationService.listV2Runs(RUN_PAGE_SIZE + 1, historyPage * RUN_PAGE_SIZE, historyTargetId)
        : await evaluationService.listV2Runs(RUN_PAGE_SIZE + 1, historyPage * RUN_PAGE_SIZE)
      return { rows: rows.slice(0, RUN_PAGE_SIZE), hasNext: rows.length > RUN_PAGE_SIZE }
    },
    refetchInterval: query => query.state.data?.rows.some(run => !TERMINAL.has(run.job_status)) ? 3000 : false,
  })
  const runs = useMemo(() => {
    const rows = runsQuery.data?.rows ?? []
    if (historyTargetId) return rows.filter(row => row.evaluation_target?.id === historyTargetId)
    if (domain === 'all') return rows
    return rows.filter(row => {
      const firstPrompt = Object.keys(row.prompt_versions || {})[0]
      const byPrompt = promptKeyToDomain(firstPrompt)
      if (firstPrompt && byPrompt !== 'agent') return byPrompt === domain
      return moduleToDomain(row.module) === domain
    })
  }, [runsQuery.data, domain, historyTargetId])

  // 发布门禁评测记录（含 SQL 双跑等）
  const releasesQuery = useQuery({
    queryKey: ['admin', 'prompt-release-runs'],
    enabled: allowed && runPane === 'history' && !detailRunId && !historyTargetId,
    queryFn: () => promptsService.listAllReleases(50),
    refetchInterval: query => query.state.data?.some(item => !RELEASE_TERMINAL.has(item.status)) ? 4000 : false,
  })
  const releases = useMemo(
    () => historyTargetId ? [] : domain === 'all' ? (releasesQuery.data ?? []) : (releasesQuery.data ?? []).filter(row => promptKeyToDomain(row.prompt_key) === domain),
    [releasesQuery.data, domain, historyTargetId],
  )

  // CLI 台账（ai.eval_run_records：CLI / 线上采样 / 历史口径评测）
  const ledgerQuery = useQuery({
    queryKey: ['admin', 'evaluation-ledger-runs'],
    enabled: allowed && runPane === 'history' && !detailRunId && !historyTargetId,
    queryFn: () => evaluationService.listRuns(50),
  })
  const ledgerRuns = useMemo(() => {
    if (historyTargetId) return []
    let rows = ledgerQuery.data ?? []
    // 批次 6c 台账去重：prompt_publish 触发的台账与发布评测重复（走查实证会覆盖
    // 候选展示），默认隐藏，开关兜底保留全量可查。
    if (!showAllLedger) rows = rows.filter(row => row.trigger !== 'prompt_publish')
    if (domain !== 'all') rows = rows.filter(row => moduleToDomain(row.module) === domain)
    return rows
  }, [ledgerQuery.data, domain, showAllLedger, historyTargetId])

  // 统一执行记录：三来源合并、时间倒序混排（业界单 Run 形态，来源徽标区分）
  const unifiedRows = useMemo<UnifiedRunRow[]>(() => {
    const rows: UnifiedRunRow[] = []
    const seenRunIds = new Set<string>()

    for (const record of releases) {
      if (record.eval_run_id) seenRunIds.add(record.eval_run_id)
      rows.push({
        key: `release:${record.release_id}`,
        source: 'release',
        time: record.created_at || record.updated_at || null,
        domain: domainLabel(promptKeyToDomain(record.prompt_key)),
        target: record.prompt_key,
        targetSub: `v${record.version} · ${record.eval_suite}`,
        suite: record.eval_suite,
        status: null, // 渲染层用 record 现取（含 title 提示）
        result: (() => {
          const candidate = (record.metrics as Record<string, unknown> | undefined)?.candidate_pass_rate
          const current = (record.metrics as Record<string, unknown> | undefined)?.current_pass_rate
          if (typeof candidate !== 'number' && typeof current !== 'number') return <span className="text-text-muted">—</span>
          const pct = (v: unknown) => typeof v === 'number' ? `${(v * 100).toFixed(1)}%` : '—'
          return <span className="text-xs">候选 {pct(candidate)} · 现网 {pct(current)}</span>
        })(),
        gate: record.status === 'passed' || record.status === 'approved' || record.status === 'published'
          ? <Badge text="门禁通过" tone="good" />
          : record.status === 'failed'
            ? <Badge text="失败" tone="bad" />
            : <Badge text="评测中" tone="warn" />,
        actor: record.created_by || '—',
        record,
      })
    }
    for (const run of runs) {
      if (seenRunIds.has(run.run_id)) continue
      seenRunIds.add(run.run_id)
      const firstPrompt = Object.keys(run.prompt_versions || {})[0]
      const isLedgerSource = run.source === 'ledger' || run.source === 'cli' || !run.suite_version_id
      const source: HistorySource = isLedgerSource ? 'ledger' : 'v2'
      rows.push({
        key: `${source}:${run.run_id}`,
        source,
        time: run.finished_at || run.created_at || null,
        domain: domainLabel(moduleToDomain(run.module)),
        target: run.evaluation_target ? targetLabel(run.evaluation_target.id) : firstPrompt || '历史记录：未绑定对象',
        targetSub: [run.evaluation_target?.version, assessmentLabel(run.evaluation_target?.assessment_kind), modeShort(run.evaluation_mode, run.module)].filter(Boolean).join(' · '),
        suite: run.dataset_name ? [run.dataset_name, run.dataset_version].filter(Boolean).join(' · ') : run.suite_name || run.suite_key || '—',
        status: <Badge {...evaluationExecutionStatus(run.job_status, run.invalid_reason)} />,
        result: <span className="text-xs">已记录 {run.completed_cases}/{run.total_cases} · 达标 {run.passed_cases}</span>,
        gate: <Badge {...evaluationGateStatus(run.job_status, run.gate_verdict)} />,
        actor: run.created_by || '—',
        v2Run: run,
      })
    }
    for (const run of ledgerRuns) {
      if (seenRunIds.has(run.run_id)) continue
      seenRunIds.add(run.run_id)
      rows.push({
        key: `ledger:${run.run_id}`,
        source: 'ledger',
        time: run.timestamp,
        domain: domainLabel(moduleToDomain(run.module)),
        target: run.module,
        targetSub: run.dataset_version || '',
        suite: run.dataset_version || '—',
        status: null, // 渲染层用 run.status 现取
        result: <span className="text-xs">{(run.pass_rate * 100).toFixed(1)}% · {run.case_count ?? '—'} 题</span>,
        gate: <span className="text-text-muted">—</span>,
        actor: run.triggered_by || run.trigger || '—',
      })
    }
    rows.sort((a, b) => {
      const at = a.time ? new Date(a.time).getTime() : 0
      const bt = b.time ? new Date(b.time).getTime() : 0
      return bt - at
    })
    return rows
  }, [releases, ledgerRuns, runs])

  // 批次 6c：同 prompt_key 可选对比记录数（≥2 才展示行内"对比"入口）
  const compareableCounts = useMemo(() => {
    const counts: Record<string, number> = {}
    for (const record of releases) {
      if (!record.eval_run_id) continue
      counts[record.prompt_key] = (counts[record.prompt_key] ?? 0) + 1
    }
    return counts
  }, [releases])

  useEffect(() => {
    setRelKey('')
    setRelVersion('')
    setRelNote('')
  }, [domain])
  useEffect(() => {
    if (!promptPrefill) return
    const version = promptPrefill.version.trim()
    if (!/^\d+$/.test(version)) return
    setRelKey(promptPrefill.key)
    setRelVersion(version)
  }, [promptPrefill])
  useEffect(() => {
    if (!onRunLocationChange && !focusRunId && !historyOpen && !historyTargetPrefill) return
    setDetailRunId(focusRunId || '')
    setHistoryTargetId(knownTarget(historyTargetPrefill))
    setRunPane(focusRunId || historyOpen ? 'history' : 'launch')
  }, [focusRunId, historyOpen, historyTargetPrefill, Boolean(onRunLocationChange)])

  useEffect(() => {
    setHistoryPage(Math.max(0, Math.min(10000, Math.trunc(historyPagePrefill || 0))))
  }, [historyPagePrefill])

  const navigateRun = (pane: RunPane, runId = '', filter = historyTargetId, page = historyPage) => {
    setRunPane(pane)
    setDetailRunId(runId)
    setHistoryTargetId(filter)
    setHistoryPage(page)
    onRunLocationChange?.(runId, filter, pane === 'history', pane === 'history' ? page : 0)
  }
  const refreshHistory = () => {
    void runsQuery.refetch()
    if (!historyTargetId) {
      void releasesQuery.refetch()
      void ledgerQuery.refetch()
    }
  }

  const selectedPrompt = domainPromptKeys.find(item => item.key === relKey)
  const relDomain = selectedPrompt ? promptKeyToDomain(selectedPrompt.key) : 'agent'
  const relBaseline = selectedPrompt?.active_version ?? null
  const candidateVersion = Number(relVersion.trim())
  const candidateVersionValid = /^[1-9]\d*$/.test(relVersion.trim()) && Number.isSafeInteger(candidateVersion)

  // 2026-11-22：从评测中心发起 Prompt 发布评测（复用发布门禁链路：候选
  // 版本经评测与审批后才能发布；SQL 类 prompt 在该链路上跑真实生成评测）。
  const suiteForRelease = (key: string) => {
    const keyDomain = promptKeyToDomain(key)
    if (keyDomain === 'rag') return PROMPT_RELEASE_SUITE
    if (keyDomain === 'sql') return SQL_RELEASE_SUITE
    return 'eval_center'
  }
  const startRelease = async () => {
    setBusy(true); setError(''); setMessage('')
    try {
      if (!selectedPrompt) throw new Error('请选择当前业务领域内的 Prompt。')
      if (!candidateVersionValid) throw new Error('请填写大于 0 的候选版本号。')
      // 评测方式按被测域诚实提交：RAG 四选真实生效；其余域固定 offline
      // 离线契约（表单上不出现方式选择，避免"显示 A 提交 B"的静默覆盖）。
      const record = await promptsService.createRelease(selectedPrompt.key, candidateVersion, {
        suite: suiteForRelease(relKey.trim()),
        evaluation_mode: (relDomain === 'rag' ? relMode : 'offline') as 'offline' | 'semantic' | 'ragas' | 'self+ragas',
        executor: 'local',
        dataset_version: { source: 'eval-center', evaluation_mode: relDomain === 'rag' ? relMode : 'offline', ...(relNote.trim() ? { note: relNote.trim() } : {}) },
      })
      setMessage(`发布评测已入队：${record.release_id.slice(0, 12)}（候选 ${selectedPrompt.key}@v${candidateVersion}）。已在下方执行记录跟踪。`)
      setRelNote('')
      await queryClient.invalidateQueries({ queryKey: ['admin', 'prompt-release-runs'] })
      navigateRun('history', '', '')
    } catch (cause) { setError(cause instanceof Error ? errMessage(cause) : '发起发布评测失败') }
    finally { setBusy(false) }
  }

  const startSuiteRun = async () => {
    setBusy(true); setError(''); setMessage('')
    try {
      if (!selectedSuite?.suite_version_id) throw new Error('请选择要执行的评测方案。')
      const targetDomain = selectedSuite ? moduleToDomain(selectedSuite.module) : ''
      if (targetDomain === 'rag' && !suiteKbId.trim()) {
        throw new Error('RAG 域评测方案必须指定知识库标识。')
      }
      if (targetDomain === 'sql' && sqlMode === 'sql_readonly' && sqlTargetId !== 'local-synthetic-sql-v1') {
        throw new Error('SQL 实跑必须明确选择本机合成评测库。')
      }
      const requestId = createIdempotencyKey()
      const response = await evaluationService.createV2Run({
        suite_version_id: selectedSuite.suite_version_id,
        ...(selectedSuite.evaluation_target ? { evaluation_target_id: selectedSuite.evaluation_target.id } : {}),
        ...(selectedSuite.dataset_version_id ? { dataset_version_id: selectedSuite.dataset_version_id } : {}),
        source: 'eval-center',
        evaluation_mode: targetDomain === 'rag'
          ? suiteMode
          : targetDomain === 'sql'
            ? sqlMode
            : targetDomain === 'planner'
              ? plannerMode
              : targetDomain === 'cs'
                ? csMode
                : targetDomain === 'travel'
                  ? travelMode
              : 'offline',
        ...(targetDomain === 'sql' && sqlMode === 'sql_readonly' ? { sql_target_id: sqlTargetId } : {}),
        ...(targetDomain === 'rag' ? { kb_id: suiteKbId.trim() } : {}),
        request_id: requestId,
      })
      setMessage(`评测方案运行已启动：Run ID ${response.run.run_id.slice(0, 8)}。任务已入队执行，可在下方记录中跟踪。`)
      await queryClient.invalidateQueries({ queryKey: ['admin', 'evaluation-v2-runs'] })
      navigateRun('history', onRunLocationChange ? response.run.run_id : '', '')
    } catch (cause) {
      setError(cause instanceof Error ? errMessage(cause) : '发起方案评测失败')
    } finally {
      setBusy(false)
    }
  }
  const cancel = async (run: EvaluationV2Run) => {
    if (cancelPendingId === run.run_id) return
    setBusy(true); setError('')
    setCancelPendingId(run.run_id)
    try {
      const response = await evaluationService.cancelV2Run(run.run_id)
      if (!response.accepted) setCancelPendingId('')
      setMessage(response.accepted ? `已发送取消请求：${run.run_id.slice(0, 8)}。等待服务端确认。` : '未受理取消请求，请查看当前执行状态。')
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['admin', 'evaluation-v2-runs'] }),
        queryClient.invalidateQueries({ queryKey: ['admin', 'evaluation-v2-run', run.run_id] }),
      ])
    } catch (cause) {
      setCancelPendingId('')
      setError(cause instanceof Error ? errMessage(cause) : '取消失败')
    } finally { setBusy(false) }
  }
  const retry = async (run: EvaluationV2Run) => {
    setBusy(true); setError('')
    try {
      await evaluationService.retryV2Run(run.run_id)
      setMessage(`已请求从冻结快照恢复：${run.run_id.slice(0, 8)}`)
      await queryClient.invalidateQueries({ queryKey: ['admin', 'evaluation-v2-runs'] })
    } catch (cause) { setError(cause instanceof Error ? errMessage(cause) : '重试失败') }
    finally { setBusy(false) }
  }

  if (!allowed) return <p className="p-5 text-sm text-text-secondary">评测运行沿用任务授权，仅超级管理员可发起和查看。</p>

  const historyLoading = runPane === 'history'
    && [runsQuery, releasesQuery, ledgerQuery].some(query => query.isLoading)
  const historyLoadError = runPane === 'history'
    && [runsQuery, releasesQuery, ledgerQuery].some(query => query.isError)
  const queryError = optionsQuery.isError ? errMessage(optionsQuery.error)
    : runsQuery.isError ? `V2 运行记录读取失败：${errMessage(runsQuery.error)}`
      : releasesQuery.isError ? `发布评测记录读取失败：${errMessage(releasesQuery.error)}`
        : ledgerQuery.isError ? `历史评测台账读取失败：${errMessage(ledgerQuery.error)}` : ''

  return <div className="space-y-4">
    <TabHeading
      eyebrow="发起任务与查看历史"
      title="运行评测"
      description={domain === 'all' ? '选择已发布方案启动一次评测，或切到执行记录查看进度、逐题结果和历史版本。' : `管理${domainLabel(domain)}的评测运行；发起新运行前会锁定方案和题集版本。`}
    />
    {queryError && <p role="alert" className="rounded-md border border-red-200 p-2.5 text-xs text-red-700">{queryError}</p>}
    {error && <p role="alert" className="rounded-md border border-red-200 p-2.5 text-xs text-red-700">{error}</p>}
    {message && <p role="status" className="rounded-md bg-bg-elevated px-3 py-2 text-xs text-text-secondary">{message}</p>}

    <div className="flex border-b border-border-subtle" role="tablist" aria-label="运行评测">
      <button type="button" role="tab" aria-selected={runPane === 'launch'} aria-controls="evaluation-run-launch" onClick={() => navigateRun('launch')} className={`-mb-px border-b-2 px-4 py-2.5 text-xs font-medium ${runPane === 'launch' ? 'border-accent text-accent' : 'border-transparent text-text-secondary hover:text-text-primary'}`}>
        发起评测
      </button>
      <button type="button" role="tab" aria-selected={runPane === 'history'} aria-controls="evaluation-run-history" onClick={() => navigateRun('history')} className={`-mb-px border-b-2 px-4 py-2.5 text-xs font-medium ${runPane === 'history' ? 'border-accent text-accent' : 'border-transparent text-text-secondary hover:text-text-primary'}`}>
        执行记录
      </button>
    </div>

    {runPane === 'launch' ? <section id="evaluation-run-launch" role="tabpanel" aria-label="发起评测" className="space-y-4">
      <Card
        title="选择评测对象与评测集"
        subtitle="只显示已有可运行方案的对象和已发布题集；执行方式由方案能力决定，不等同于真实业务验收。"
      >
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          <label className="min-w-0 space-y-1 text-xs font-medium">
            <span>1. 评测对象</span>
            <select aria-label="选择评测对象" value={effectiveTarget} className={ctl + ' w-full'}
              onChange={e => { setOverridePrefill(true); setTargetId(e.target.value); setDatasetKey(''); setSuiteVersionId(''); setSuiteKbId('') }}>
              <option value="">选择评测对象</option>
              {availableTargets.map(id => <option key={id} value={id}>{targetLabel(id)}</option>)}
            </select>
          </label>
          <label className="min-w-0 space-y-1 text-xs font-medium">
            <span>2. 评测集</span>
            <select aria-label="选择评测集" value={effectiveDataset} className={ctl + ' w-full'} disabled={!effectiveTarget}
              onChange={e => { setOverridePrefill(true); setDatasetKey(e.target.value); setTargetId(effectiveTarget); setSuiteVersionId(''); setSuiteKbId('') }}>
              <option value="">选择已发布评测集</option>
              {[...availableDatasets.entries()].map(([key, suite]) =>
                <option key={key} value={key}>{suite.dataset_name || suite.name} · {suite.dataset_version ? "版本 " + suite.dataset_version : "方案 v" + suite.version} · {suite.case_count} 题</option>)}
            </select>
          </label>
          <label className="min-w-0 space-y-1 text-xs font-medium">
          <span>3. 运行方案</span>
          <select
            aria-label="选择评测方案"
            value={selectedSuite?.suite_version_id || ''}
            onChange={e => setSuiteVersionId(e.target.value)}
            disabled={!effectiveDataset}
            className={ctl + ' w-full'}
          >
            <option value="">选择评测方案套件</option>
            {availablePresets.map(s => (
              <option key={s.suite_version_id || s.name} value={s.suite_version_id}>
                {s.name} · v{s.version} ({domainLabel(moduleToDomain(s.module))} · {s.case_count} 题)
              </option>
            ))}
          </select>
          </label>
        </div>

        <div className="mt-3 flex flex-wrap items-center gap-3">
          {selectedSuite && moduleToDomain(selectedSuite.module) === 'rag' ? (
            <>
              <select
                aria-label="套件评测方式"
                value={suiteMode}
                onChange={e => setSuiteMode(e.target.value as RagRunMode)}
                className={ctl}
              >
                {Object.entries(MODE_LABELS).map(([value, labelText]) => (
                  <option key={value} value={value}>{labelText}</option>
                ))}
              </select>

              <input
                aria-label="知识库标识"
                type="text"
                placeholder="知识库标识（必须与题目证据来源一致）"
                value={suiteKbId}
                onChange={e => setSuiteKbId(e.target.value)}
                className={ctl}
              />
            </>
          ) : selectedSuite && moduleToDomain(selectedSuite.module) === 'sql' ? (
            <>
              <select
                aria-label="SQL评测方式"
                value={sqlMode}
                onChange={e => setSqlMode(e.target.value as 'offline' | 'sql_readonly')}
                className={ctl}
              >
                <option value="offline">离线规则校验（不连数据库）</option>
                <option value="sql_readonly">合成数据库只读实跑</option>
              </select>
              {sqlMode === 'sql_readonly' && (
                <>
                  <select aria-label="SQL只读评测库" value={sqlTargetId} onChange={e => setSqlTargetId(e.target.value)} className={ctl}>
                    <option value="">选择固定评测合成库</option>
                    <option value="local-synthetic-sql-v1">本机合成库 · product.products</option>
                  </select>
                  <p className="self-center text-xs text-text-secondary">仅查合成数据；服务端未显式配置时会拒绝运行，不会切到业务库。</p>
                </>
              )}
            </>
          ) : selectedSuite && moduleToDomain(selectedSuite.module) === 'planner' ? (
            <>
              <select
                aria-label="Planner评测方式"
                value={plannerMode}
                onChange={e => setPlannerMode(e.target.value as 'offline' | 'planner_live')}
                className={ctl}
              >
                <option value="offline">离线契约检查（不调用模型、不产质量分）</option>
                <option value="planner_live">调用模型生成计划并评分（不执行工具）</option>
              </select>
              <p className="self-center max-w-2xl text-xs text-text-secondary">
                {plannerMode === 'planner_live'
                  ? '调用平台注册的云端 Planner 模型生成计划，再按已发布题集检查能力、步骤、依赖和参数；不会执行计划中的工具或业务动作。'
                  : '只复核题干和标准计划结构；不调用模型、不产出质量评分，运行结果不会被判为达标。'}
              </p>
            </>
          ) : selectedSuite && moduleToDomain(selectedSuite.module) === 'cs' ? (
            <>
              <select
                aria-label="客服评测方式"
                value={csMode}
                onChange={e => setCsMode(e.target.value as CsRunMode)}
                className={ctl}
              >
                <option value="offline">离线契约检查（不调用客服链路）</option>
                <option value="cs_full_path_readonly">真实客服完整链路（固定只读小样本）</option>
              </select>
              <p className="self-center max-w-2xl text-xs text-text-secondary">
                {csMode === 'cs_full_path_readonly'
                  ? '只接受锁定 cs_eval_kb 的三道固定查询/拒答题；动作题、订单写入题和其他题集会被服务端拒绝。'
                  : '离线契约检查不调用模型，不代表客服真实服务质量。'}
              </p>
            </>
          ) : selectedSuite && moduleToDomain(selectedSuite.module) === 'travel' ? (
            <>
              <select
                aria-label="旅游评测方式"
                value={travelMode}
                onChange={e => setTravelMode(e.target.value as TravelRunMode)}
                className={ctl}
              >
                <option value="offline">离线规则模拟（不调用真实地图）</option>
                <option value="travel_live">真实地图只读规划（不预订）</option>
              </select>
              <p className="self-center max-w-2xl text-xs text-text-secondary">
                {travelMode === 'travel_live'
                  ? '仅运行已发布的福州一日/两日隔离验收题；运行要求真实腾讯/高德 POI 来源，未取到真实来源会判失败。'
                  : '离线规则模拟不调用真实地图，也不代表旅游真实服务质量。'}
              </p>
            </>
          ) : selectedSuite ? (
            <p className="self-center text-sm text-text-secondary">{assessmentLabel(selectedSuite.evaluation_target?.assessment_kind)} · 离线，不调用模型</p>
          ) : null}

          <button
            type="button"
            className={ctlPrimary}
            disabled={busy || !selectedSuite || (moduleToDomain(selectedSuite.module) === 'rag' && !suiteKbId.trim()) || (moduleToDomain(selectedSuite.module) === 'sql' && sqlMode === 'sql_readonly' && !sqlTargetId)}
            onClick={() => void startSuiteRun()}
          >
            <Play size={13} className="mr-1 inline" aria-hidden="true" />启动方案评测
          </button>
        </div>

        {!suitesQuery.isLoading && !suitesQuery.isError && domainSuites.length === 0 && (
          domain === 'planner' ? (
            <p className="mt-3 text-sm text-text-secondary">
              当前没有已发布的 Planner 管理端方案。先准备并发布 Planner 题集版本，再回来选择题集和运行方式；可
              <a className="ml-1 text-accent underline" href="/evaluations/center?tab=datasets&amp;domain=planner&amp;dataset_view=project">查看仓库里的项目题集</a>。
            </p>
          ) : (
            <p className="mt-3 text-sm text-text-secondary">没有可运行的已发布方案。请先到数据集发布方案。</p>
          )
        )}

        {selectedSuite && (
          <div className="mt-3 space-y-1 rounded-md bg-bg-elevated px-3 py-2 text-[11px] leading-5 text-text-secondary" aria-label="套件方案概要">
            <p className="font-medium text-text-primary">{selectedSuite.name}（方案 v{selectedSuite.version}）</p>
            <p>评测对象：{targetLabel(suiteTargetKey(selectedSuite))}{selectedSuite.evaluation_target?.version ? ' · 执行器 ' + selectedSuite.evaluation_target.version : ' · 旧方案未登记对象版本'} · {assessmentLabel(selectedSuite.evaluation_target?.assessment_kind)}</p>
            <p>
              业务领域：<span className="font-medium text-text-primary">{domainLabel(moduleToDomain(selectedSuite.module))}</span> ·
              用例题量：<span className="font-medium text-text-primary">{selectedSuite.case_count} 题</span> ·
              绑定数据集：<span className="font-medium text-text-primary">{selectedSuite.dataset_version}</span>
              {selectedSuite.kb_id && <> · 预设知识库：<span className="font-medium text-text-primary">{selectedSuite.kb_id}</span></>}
            </p>
            {moduleToDomain(selectedSuite.module) === 'rag' && <p>
              运行方式：<span className="font-medium text-text-primary">{MODE_LABELS[suiteMode] || suiteMode}</span>
            </p>}
            {moduleToDomain(selectedSuite.module) === 'sql' && <p>
              运行方式：<span className="font-medium text-text-primary">{sqlMode === 'sql_readonly' ? '合成数据库只读实跑' : '离线规则校验（不连数据库）'}</span>
              {sqlMode === 'sql_readonly' && <> · 目标：<span className="font-medium text-text-primary">{sqlTargetId || '尚未选择'}</span></>}
            </p>}
            {moduleToDomain(selectedSuite.module) === 'planner' && <p>
              运行方式：<span className="font-medium text-text-primary">{plannerMode === 'planner_live' ? '调用模型生成计划并评分' : '离线契约检查（不产质量分）'}</span>
              {plannerMode === 'planner_live' && <> · 执行边界：<span className="font-medium text-text-primary">只生成计划，不执行工具</span></>}
            </p>}
            {moduleToDomain(selectedSuite.module) === 'rag' && <p>
              本次知识库：<span className="font-medium text-text-primary">{suiteKbId || '未填写'}</span> ·
              {selectedSuite.kb_id
                ? suiteKbId === selectedSuite.kb_id ? '方案已绑定此知识库' : `与方案绑定的 ${selectedSuite.kb_id} 不一致`
                : suiteKbId
                  ? '方案未绑定知识库，请确认题目证据均来自此库'
                  : '方案未绑定；填写与题目证据一致的库标识后才能运行'}
            </p>}
            {selectedSuite.thresholds && Object.keys(selectedSuite.thresholds).length > 0 && (
              <p className="text-text-muted">
                通过门禁阈值：{Object.entries(selectedSuite.thresholds).map(([k, v]) => `${k} ≥ ${(Number(v) * 100).toFixed(0)}%`).join('，')}
              </p>
            )}
          </div>
        )}
      </Card>

      <details className="group rounded-lg border border-border-subtle bg-surface-base">
        <summary className="flex cursor-pointer list-none items-start justify-between gap-4 px-4 py-3 [&::-webkit-details-marker]:hidden">
          <span>
            <span className="block text-sm font-semibold text-text-primary">Prompt 发布评测</span>
            <span className="mt-0.5 block text-xs text-text-muted">用于 Prompt 发布门禁；题集、对比基线和评分口径由系统按模块带出。</span>
          </span>
          <span className="shrink-0 rounded-md border border-border-subtle px-2.5 py-1 text-[11px] text-text-secondary">
            <span className="group-open:hidden">展开</span><span className="hidden group-open:inline">收起</span>
          </span>
        </summary>
        <div className="border-t border-border-subtle p-4">
        <div className="grid gap-3 lg:grid-cols-[1.4fr_auto_auto_auto]">
          <select aria-label="发布评测 Prompt" value={relKey} onChange={e => { setRelKey(e.target.value); setRelVersion(''); setRelNote('') }} className={ctl}>
            <option value="">选择 Prompt</option>
            {domain === 'all'
              ? EVAL_DOMAINS.map(item => {
                const group = domainPromptKeys.filter(prompt => promptKeyToDomain(prompt.key) === item.key)
                if (!group.length) return null
                return <optgroup key={item.key} label={domainLabel(item.key)}>
                  {group.map(prompt => <option key={prompt.key} value={prompt.key}>{prompt.key} · {prompt.name}{promptVersionLabel(prompt)}</option>)}
                </optgroup>
              })
              : domainPromptKeys.map(prompt => <option key={prompt.key} value={prompt.key}>{prompt.key} · {prompt.name}{promptVersionLabel(prompt)}</option>)}
          </select>
          <input
            aria-label="发布评测候选版本" type="number" min={1} step={1}
            placeholder={relBaseline != null ? `候选版本（现网 v${relBaseline}）` : '候选版本'}
            title={relBaseline != null ? `当前现网为 v${relBaseline}，评测通过并审批后候选版本才会接替该版本` : '当前尚无现网版本，评测通过并审批后候选版本将建立首个基线'}
            value={relVersion} onChange={e => setRelVersion(e.target.value)} className={`${ctl} w-44`}
          />
          {relDomain === 'rag'
            ? <select aria-label="发布评测方式" value={relMode} onChange={e => setRelMode(e.target.value)} className={ctl}>
              {Object.entries(MODE_LABELS).map(([value, labelText]) => <option key={value} value={value}>{labelText}</option>)}
            </select>
            : <p className="self-center text-xs text-text-muted" title="评测方式由该域发布链路决定，无需选择">
              {relDomain === 'sql' ? 'SQL 走 canonical 双跑对比门（方式由链路决定）' : '离线契约评测（该域专属模块建设中，回落 RAG 门禁口径留痕）'}
            </p>}
          <button type="button" className={ctlPrimary} disabled={busy || !selectedPrompt || !candidateVersionValid} onClick={() => void startRelease()}><Play size={13} className="mr-1 inline" aria-hidden="true" />开始评测</button>
        </div>
        {/* 确认单：系统自动推导的口径明示（不要求用户填写，只要求用户知情） */}
        {selectedPrompt && <div className="mt-3 space-y-0.5 rounded-md bg-bg-elevated px-3 py-2 text-[11px] leading-5 text-text-secondary" aria-label="自动推导口径">
          <p>对比基线：{relBaseline != null ? `现网 v${relBaseline}` : '尚未发布（首次评测直接落基线）'}</p>
          <p>评测题集：{suiteForRelease(relKey)}{relDomain === 'sql' ? '（canonical 15 题，含拒答与对抗）' : relDomain === 'rag' ? '（desktop_upload_smoke 8 题短集）' : '（eval_center 标记）'}——可在「数据集」页查看题目样例</p>
          <p>判分方式：{relDomain === 'sql' ? '候选 vs 现网双跑真实执行对比' : relDomain === 'rag' ? MODE_LABELS[relMode] : '离线契约断言'}</p>
          <p>门禁口径：{relDomain === 'sql' ? '样本量 + 候选回归 ≤5% + 防全挂下限' : relDomain === 'rag' ? '分层阈值（smoke ≥95%）+ 基线回归 + RAGAS（如选用）' : 'audit 留痕，不阻断发布'}</p>
        </div>}
        {selectedPrompt && relDomain === 'rag' && (
          <div className="mt-3.5">
            <RagasSuiteConfigPanel
              value={ragasSuite}
              onChange={setRagasSuite}
              disabled={busy}
            />
          </div>
        )}
        <div className="mt-3">
          <input
            aria-label="发起原因（可选）" type="text" maxLength={200}
            placeholder="发起原因（可选，进审计留痕）" value={relNote} onChange={e => setRelNote(e.target.value)} className={`${ctl} w-full`}
          />
        </div>
        <p className="mt-3 text-[11px] text-text-muted">
          SQL 类 Prompt：门禁按 canonical 15 条题集做「候选 vs 现网」双跑对比（候选不比现网差才放行）。
          RAG 类 Prompt：门禁按 desktop_upload_smoke 8 条短集跑分层阈值门（smoke ≥95%）。
          其他类别暂无专属评测模块，将回落 RAG 门禁口径并留痕。
        </p>
        </div>
      </details>
    </section> : <section id="evaluation-run-history" role="tabpanel" aria-label="执行记录" className="space-y-4">
      {detailRunId ? <RunHistoryDetail key={detailRunId} runId={detailRunId} onBack={() => navigateRun('history')} onGoCompare={onGoCompare} onCancel={run => void cancel(run)} cancelPending={cancelPendingId === detailRunId} /> : <Card
        title="执行记录"
        subtitle={historyTargetId ? "只显示明确绑定此对象的运行；未绑定的旧记录在全部记录。" : "发布评测、CLI 台账与 V2 运行合并展示；用对象筛选查看独立历史。"}
        actions={<>
          <select aria-label="按评测对象筛选历史" className={ctl} value={historyTargetId}
          onChange={e => navigateRun('history', '', e.target.value, 0)}>
            <option value="">全部记录（含旧记录）</option>
            {Object.entries(TARGET_LABELS).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
          </select>
          {!historyTargetId && <label className="mr-2 inline-flex items-center gap-1.5 text-[11px] text-text-secondary" title="发布评测触发的台账行与「发布评测」来源重复，默认隐藏">
            <input type="checkbox" checked={showAllLedger} onChange={e => setShowAllLedger(e.target.checked)} />
            显示全部台账
          </label>}
          <button type="button" className={ctlGhost} disabled={releasesQuery.isFetching || ledgerQuery.isFetching || runsQuery.isFetching} onClick={refreshHistory}><RotateCw size={12} className="mr-1 inline" aria-hidden="true" />刷新</button>
        </>}
      >
        <UnifiedRunsTable
          rows={unifiedRows}
          domain={domain}
          loading={historyLoading}
          loadError={historyLoadError}
          expandedId={expandedReleaseId}
          busy={busy}
          cancelPendingId={cancelPendingId}
          onToggle={id => setExpandedReleaseId(current => current === id ? '' : id)}
          onOpenEvalDetail={runId => setDetailEvalRun(runId)}
          onOpenV2Detail={runId => navigateRun('history', runId)}
          onToggleGate={runId => setGateRunId(current => current === runId ? '' : runId)}
          onCancel={run => void cancel(run)}
          onRetry={run => void retry(run)}
          onGoCompare={onGoCompare}
          onOpenCompare={releaseId => setCompareReleaseId(releaseId)}
          compareableCounts={compareableCounts}
          onRetryRefresh={refreshHistory}
        />
        {historyTargetId && runs.length > 0 && !runsQuery.isError && <div className="flex items-center justify-between gap-3 text-xs text-text-muted" aria-label="管理端运行分页">
          <span>第 {historyPage + 1} 页 · 每页 {RUN_PAGE_SIZE} 条管理端运行</span>
          <div className="flex gap-2">
            <button type="button" className={ctl} disabled={historyPage === 0 || runsQuery.isFetching} onClick={() => navigateRun('history', '', historyTargetId, historyPage - 1)}>上一页</button>
            <button type="button" className={ctl} disabled={!runsQuery.data?.hasNext || runsQuery.isFetching} onClick={() => navigateRun('history', '', historyTargetId, historyPage + 1)}>下一页</button>
          </div>
        </div>}
        <EvalRunDetailDrawer runId={detailEvalRun} onClose={() => setDetailEvalRun('')} />
        {compareReleaseId && (() => {
          const focus = releases.find(item => item.release_id === compareReleaseId)
          const sameKey = focus ? releases.filter(item => item.prompt_key === focus.prompt_key && item.eval_run_id) : []
          return sameKey.length >= 2
            ? <RunCompareDrawer releases={sameKey} focusReleaseId={compareReleaseId} onClose={() => setCompareReleaseId('')} />
            : null
        })()}
      </Card>}
      {gateRunId && <GateApprovalPanel runId={gateRunId} onClose={() => setGateRunId('')} onSubmitted={() => void queryClient.invalidateQueries({ queryKey: ['admin', 'evaluation-v2-runs'] })} />}
    </section>}
  </div>
}

// ── 统一执行记录表格（三来源合并，来源徽标区分）──────────────

/**
 * 门禁字段人类可读化：ragas_applicable=false 是「未接入」而非「未通过」；
 * candidate_regression 对象展开为对比摘要；字符串去 JSON 引号。
 */
function formatGateValue(key: string, value: unknown): string {
  if (typeof value === 'boolean') {
    if (key === 'ragas_applicable' && !value) return '不适用（未接入 RAGAS）'
    return value ? '通过' : '未通过'
  }
  if (typeof value === 'string') return value
  if (value && typeof value === 'object') {
    const regression = value as { threshold?: number; current_pass_rate?: number; candidate_pass_rate?: number; regression_pass?: boolean }
    if (key === 'candidate_regression' && typeof regression.regression_pass === 'boolean') {
      const pct = (rate?: number) => typeof rate === 'number' ? `${(rate * 100).toFixed(1)}%` : '—'
      return `候选 ${pct(regression.candidate_pass_rate)} vs 现网 ${pct(regression.current_pass_rate)}，阈值 ${regression.threshold ?? '—'}，${regression.regression_pass ? '回归通过' : '回归未通过'}`
    }
    return JSON.stringify(value)
  }
  return String(value)
}

function UnifiedRunsTable({ rows, domain, loading, loadError, expandedId, busy, cancelPendingId, onToggle, onOpenEvalDetail, onOpenV2Detail, onToggleGate, onCancel, onRetry, onGoCompare, onOpenCompare, compareableCounts, onRetryRefresh }: {
  rows: UnifiedRunRow[]
  domain: DomainFilter
  loading: boolean
  loadError: boolean
  expandedId: string
  busy: boolean
  cancelPendingId: string
  onToggle: (id: string) => void
  onOpenEvalDetail: (runId: string) => void
  onOpenV2Detail: (runId: string) => void
  onToggleGate: (runId: string) => void
  onCancel: (run: EvaluationV2Run) => void
  onRetry: (run: EvaluationV2Run) => void
  onGoCompare?: (runId: string) => void
  onOpenCompare: (releaseId: string) => void
  compareableCounts: Record<string, number>
  onRetryRefresh: () => void
}) {
  if (rows.length === 0) return <div className="space-y-2 py-5 text-center">
    {loading
      ? <p role="status" className="text-sm text-text-secondary">正在读取测评记录…</p>
      : loadError
        ? <p role="alert" className="text-sm text-red-700">评测记录读取失败，请查看上方错误并刷新重试。</p>
        : <Empty text={domain === 'all' ? '还没有测评记录。切到"发起评测"开始第一次。' : '该域暂无测评记录。切到"发起评测"发起第一次。'} />}
    <button type="button" className={ctl} onClick={onRetryRefresh}>刷新</button>
  </div>
  return <TableWrap minWidth={1240}>
    <thead className="bg-bg-elevated"><tr><Th>时间</Th><Th>域</Th><Th>来源</Th><Th>被测对象</Th><Th>题集</Th><Th>进度</Th><Th>执行状态</Th><Th>质量裁决</Th><Th>发起方</Th><Th end>操作</Th></tr></thead>
    <tbody className="divide-y divide-border-subtle">
      {rows.map(row => {
        const record = row.record
        const blocked = record ? ((record.metrics as { gate?: { blocked_rules?: Array<{ rule?: string; message?: string }> } } | undefined)?.gate?.blocked_rules ?? []) : []
        const statusHint = record?.failure_reason
          || (record?.eval_run_id?.startsWith('local-') ? 'CLI 本地执行失败（非门禁拦截）' : '')
        const runId = row.source === 'v2' ? row.key.slice('v2:'.length)
          : row.source === 'ledger' ? row.key.slice('ledger:'.length)
          : row.record?.release_id || row.key
        return (<Fragment key={row.key}><tr>
          <Td>{timeShort(row.time)}</Td>
          <Td><Badge text={row.domain} tone="blue" /></Td>
          <Td>
            <Badge text={SOURCE_LABELS[row.source]} tone={row.source === 'release' ? 'accent' : row.source === 'ledger' ? 'gray' : 'blue'} />
            {row.source === 'v2' && row.v2Run?.source && row.v2Run.source !== 'manual' && <span className="ml-1"><Badge text={row.v2Run.source === 'online' ? '线上采样' : row.v2Run.source === 'prompt_release' ? '发布' : row.v2Run.source} tone="accent" /></span>}
          </Td>
          <Td><span className="block text-text-primary">{row.target}</span><span className="text-[11px] text-text-muted">{row.targetSub}</span></Td>
          <Td className="max-w-40 break-words">{row.suite}</Td>
          <Td>{row.result}</Td>
          <Td>
            {row.source === 'release' && record
              ? <span title={statusHint || undefined}><StatusBadge status={record.status} /></span>
              : row.source === 'ledger' && row.status === null
                ? null
                : row.status}
          </Td>
          <Td>{row.gate}</Td>
          <Td>{row.actor}</Td>
          <Td end>
            {row.source === 'release' && record && <>
              <button type="button" className={ctlGhost} onClick={() => onToggle(record.release_id)}>{expandedId === record.release_id ? '收起' : '门禁详情'}</button>
              {record.eval_run_id && <button type="button" className={ctlGhost} onClick={() => onOpenEvalDetail(record.eval_run_id!)}>逐题</button>}
              {record.eval_run_id && (compareableCounts[record.prompt_key] ?? 0) >= 2 && <button type="button" className={ctlGhost} onClick={() => onOpenCompare(record.release_id)}>对比</button>}
            </>}
            {row.source === 'ledger' && <button type="button" className={ctlGhost} onClick={() => onOpenEvalDetail(runId)}>逐题</button>}
            {row.source === 'v2' && row.v2Run && <>
              <button type="button" className={ctlGhost} onClick={() => onOpenV2Detail(runId)}>运行详情</button>
              {row.v2Run.job_status === 'completed' && <button type="button" className={`${ctlGhost} mr-1`} onClick={() => onToggleGate(runId)}>{row.v2Run.gate_verdict === 'PASS' ? 'Gate 审批' : 'Gate 详情'}</button>}
              {onGoCompare && row.v2Run.job_status === 'completed' && <button type="button" className={`${ctlGhost} mr-1`} onClick={() => onGoCompare(runId)}>对比<ArrowRight size={11} className="ml-0.5 inline" aria-hidden="true" /></button>}
              {!TERMINAL.has(row.v2Run.job_status) && <button type="button" className={`${ctlGhost} mr-1`} disabled={busy || cancelPendingId === runId} onClick={() => onCancel(row.v2Run!)}><X size={12} className="mr-0.5 inline" aria-hidden="true" />{cancelPendingId === runId ? '取消待确认' : '取消'}</button>}
              {row.v2Run.job_status === 'failed' && <button type="button" className={ctl} disabled={busy} onClick={() => onRetry(row.v2Run!)}><RotateCw size={12} className="mr-1 inline" aria-hidden="true" />重试</button>}
            </>}
          </Td>
        </tr>
        {row.source === 'release' && record && expandedId === record.release_id && <tr><td colSpan={10} className="bg-bg-elevated/50 p-3">
          <div className="grid gap-3 text-[11px] lg:grid-cols-2">
            <div>
              <p className="mb-1 font-medium text-text-secondary">门禁判定（metrics.gate）</p>
              {(() => {
                const gate = (record.metrics as { gate?: Record<string, unknown> } | undefined)?.gate
                if (!gate) return <p className="text-text-muted">评测未产出门禁数据（pending/running 或旧记录）。</p>
                return <ul className="space-y-1 text-text-secondary">
                  {Object.entries(gate).filter(([key]) => !['blocked_rules', 'tiers', 'regression', 'ragas', 'sample_gate'].includes(key)).map(([key, value]) => (
                    <li key={key}><span className="text-text-muted">{key}:</span> {formatGateValue(key, value)}</li>
                  ))}
                </ul>
              })()}
            </div>
            <div>
              <p className="mb-1 font-medium text-text-secondary">拦截规则（blocked_rules）</p>
              {blocked.length === 0 ? <p className="text-text-muted">无拦截项。</p> : (
                <ul className="space-y-1">
                  {blocked.map((item, index) => <li key={index} className="break-words text-red-700">[{item.rule || '?'}] {typeof item.message === 'string' ? item.message : JSON.stringify(item)}</li>)}
                </ul>
              )}
              {!!record.failure_reason && <p className="mt-2 break-words text-text-secondary"><span className="text-text-muted">失败原因：</span>{record.failure_reason}</p>}
            </div>
          </div>
        </td></tr>}
        </Fragment>)
      })}
    </tbody>
  </TableWrap>
}

// ── Gate 审批面板（V2 运行通过后的发布意见）──────────────

function GateApprovalPanel({ runId, onClose, onSubmitted }: { runId: string; onClose: () => void; onSubmitted: () => void }) {
  const [gate, setGate] = useState<EvaluationV2Gate | null>(null)
  const [decision, setDecision] = useState<'approved' | 'rejected'>('approved')
  const [releaseReference, setReleaseReference] = useState('')
  const [rationale, setRationale] = useState('')
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const pendingRequest = useRef<{ key: string; requestId: string } | null>(null)

  const loadGate = useCallback(async () => {
    setLoading(true); setError('')
    try { setGate(await evaluationService.getV2Gate(runId)) }
    catch (cause) { setError(cause instanceof Error ? cause.message : '读取 Gate 记录失败') }
    finally { setLoading(false) }
  }, [runId])
  useEffect(() => { void loadGate() }, [loadGate])

  const latest = gate?.decisions[0]
  const canReview = gate?.verdict === 'PASS' && latest?.verdict === 'PASS'
  const referenceValid = /^[A-Za-z0-9][A-Za-z0-9._:/@+#-]{2,159}$/.test(releaseReference.trim())
  const rationaleValid = rationale.trim().length >= 8 && rationale.trim().length <= 2000

  const submit = async () => {
    if (!canReview || !latest) { setError('最新 Gate 不是 PASS，请刷新后核对。'); return }
    const cleanReference = releaseReference.trim()
    const cleanRationale = rationale.trim()
    if (!referenceValid || !rationaleValid) { setError('请填写有效的发布引用和 8 到 2000 字审批理由。'); return }
    const key = JSON.stringify([latest.decision_id, decision, cleanReference, cleanRationale])
    const requestId = pendingRequest.current?.key === key ? pendingRequest.current.requestId : createIdempotencyKey()
    pendingRequest.current = { key, requestId }
    setSaving(true); setError(''); setMessage('')
    try {
      const approval = await evaluationService.createV2GateApproval(runId, {
        gate_decision_id: latest.decision_id,
        request_id: requestId,
        decision,
        release_reference: cleanReference,
        rationale: cleanRationale,
      })
      pendingRequest.current = null
      setMessage(`Gate 发布意见已记录：${approval.decision === 'approved' ? '批准' : '拒绝'} · ${approval.release_reference}`)
      await loadGate()
      onSubmitted()
    } catch (cause) { setError(cause instanceof Error ? cause.message : '提交 Gate 审批失败') }
    finally { setSaving(false) }
  }

  return <section className="space-y-3 rounded-md border border-border-subtle bg-surface-base p-3" aria-label={`Run ${runId} Gate 审批`}>
    <div className="flex items-center justify-between gap-2"><div><h3 className="text-sm font-medium text-text-primary">Gate 审批 · {runId.slice(0, 8)}</h3><p className="text-xs text-text-muted">只允许针对最新 PASS 裁决记录批准或拒绝意见。</p></div><button type="button" className={ctlGhost} onClick={onClose}>收起</button></div>
    {loading && <p role="status" className="text-xs text-text-secondary">正在读取 Gate 裁决与审批历史…</p>}
    {error && <p role="alert" className="text-xs text-red-700">{error}</p>}
    {message && <p role="status" className="text-xs text-text-secondary">{message}</p>}
    {gate && <>
      <div className="space-y-1 text-xs text-text-secondary"><p>当前状态：<Badge text={gate.verdict || '待裁决'} tone={gate.verdict === 'PASS' ? 'good' : gate.verdict === 'FAIL' ? 'bad' : 'warn'} /></p>
        {gate.reasons.length > 0 && <ul className="list-disc pl-5">{gate.reasons.map((reason, index) => <li key={index}>{formatEvaluationGateReason(reason)}</li>)}</ul>}
        {gate.approvals.length > 0 && <p>最近意见：{gate.approvals[0].decision === 'approved' ? '批准' : '拒绝'} · {gate.approvals[0].release_reference} · {gate.approvals[0].decided_by}</p>}
      </div>
      {canReview
        ? <div className="grid gap-2 sm:grid-cols-2">
          <label className="text-xs text-text-secondary">审批结论<select aria-label="Gate 审批结论" value={decision} onChange={event => setDecision(event.target.value as 'approved' | 'rejected')} className={`${ctl} mt-1 w-full`}><option value="approved">批准发布</option><option value="rejected">拒绝发布</option></select></label>
          <label className="text-xs text-text-secondary">发布引用<input aria-label="Gate 发布引用" value={releaseReference} onChange={event => setReleaseReference(event.target.value)} minLength={3} maxLength={160} pattern="[A-Za-z0-9][A-Za-z0-9._:/@+#-]{2,159}" className={`${ctl} mt-1 w-full`} placeholder="release/2026.11" /></label>
          <label className="text-xs text-text-secondary sm:col-span-2">审批理由<textarea aria-label="Gate 审批理由" value={rationale} onChange={event => setRationale(event.target.value)} minLength={8} maxLength={2000} rows={2} className={`${ctl} mt-1 w-full`} /></label>
          <div className="sm:col-span-2"><button type="button" className={ctlPrimary} disabled={saving || loading || !referenceValid || !rationaleValid} onClick={() => void submit()}>{saving ? '提交中…' : '提交 Gate 审批'}</button></div>
        </div>
        : <p className="text-xs text-text-muted">当前最新裁决不是 PASS，服务端不会接受发布审批。</p>}
    </>}
  </section>
}
