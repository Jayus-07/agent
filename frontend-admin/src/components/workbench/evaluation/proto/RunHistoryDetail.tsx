'use client'

import { useEffect, useRef, useState, type ReactNode } from 'react'
import { ArrowLeft, ArrowRight, RotateCw } from 'lucide-react'
import { useQuery } from '@tanstack/react-query'
import { evaluationService, type EvaluationV2Run, type EvaluationV2RunResult } from '@/api/evaluation'
import { errMessage } from '@/api/client'
import EvaluationV2RunCaseDetailButton from '@/components/workbench/evaluation/EvaluationV2RunCaseDetailButton'
import { Card, ctl, ctlGhost, Empty, fmtCost, modeShort, Badge, TableWrap, Td, Th, timeShort } from './evalUi'

import { evaluationCaseStatus, evaluationEmptyResult, evaluationExecutionStatus, evaluationGateStatus } from '../evaluationRunFormatting'

const RESULT_PAGE_SIZE = 10
const TERMINAL = new Set(['completed', 'failed', 'cancelled', 'blocked'])

const TARGET_LABELS: Record<string, string> = {
  rag: '知识检索与回答（RAG）',
  sql: '企业数据查询（SQL）',
  cs: '客服对话与处理',
  travel: '旅游行程助手',
  'travel-provider': '旅游供应商模块',
  e2e: '产品主链路',
}

const PHASES = [
  ['queued', '排队'],
  ['preparing', '准备'],
  ['running', '执行'],
  ['aggregating', '汇总'],
] as const

function progressGuidance(status: string, invalidReason?: string | null): string {
  switch (status) {
    case 'queued': return '等待工作进程接手。可以离开页面，稍后从执行记录回来查看。'
    case 'preparing': return '正在准备评测所需的快照。可以离开页面，稍后从执行记录回来查看。'
    case 'running': return '逐题结果会随记录更新，最终质量裁决以执行结束后为准。'
    case 'aggregating': return '正在汇总已有结果，请等待最终质量裁决。'
    case 'completed': return '执行已结束，可查看逐题结果与质量裁决。'
    case 'failed': return invalidReason === 'timeout'
      ? '执行超时。保留超时前已完成的逐题结果，未完成题目不计入，本次没有最终质量裁决。'
      : '执行未完成，已有记录仍可查看。可返回执行记录检查并重试。'
    case 'cancelled': return '后端已确认取消。保留已记录的结果，不给出最终质量裁决。'
    case 'blocked': return '运行未开始。请检查方案和运行条件。'
    default: return '当前阶段待确认，请刷新后查看。'
  }
}


function primaryScore(scores: EvaluationV2RunResult['scores']): number | null {
  for (const key of ['overall', 'score', 'pass_score', 'judge_score', 'total_score']) {
    const value = scores[key]
    if (typeof value === 'number' && Number.isFinite(value)) return value
  }
  return null
}

function elapsedText(startedAt?: string | null, finishedAt?: string | null): string {
  if (!startedAt || !finishedAt) return '—'
  const start = new Date(startedAt).getTime()
  const finish = new Date(finishedAt).getTime()
  return Number.isFinite(start) && Number.isFinite(finish) && finish >= start
    ? `${Math.max(1, Math.round((finish - start) / 1000))} 秒`
    : '—'
}

function SummaryValue({ label, children }: { label: string; children: ReactNode }) {
  return <div className="min-w-0 rounded-md bg-bg-elevated px-3 py-2.5">
    <p className="text-[11px] text-text-muted">{label}</p>
    <div className="mt-1 break-words text-xs font-medium text-text-primary">{children}</div>
  </div>
}

export default function RunHistoryDetail({ runId, onBack, onGoCompare, onCancel, cancelPending }: {
  runId: string
  onBack: () => void
  onGoCompare?: (runId: string) => void
  onCancel?: (run: EvaluationV2Run) => void
  cancelPending?: boolean
}) {
  const [page, setPage] = useState(0)
  const runQuery = useQuery({
    queryKey: ['admin', 'evaluation-v2-run', runId],
    queryFn: () => evaluationService.getV2Run(runId),
    refetchInterval: query => {
      const status = query.state.data?.run.job_status
      return status && !TERMINAL.has(status) ? 3000 : false
    },
  })
  const run = runQuery.data?.run
  const resultsQuery = useQuery({
    queryKey: ['admin', 'evaluation-v2-run-results', runId, page],
    queryFn: () => evaluationService.listV2RunResults(runId, RESULT_PAGE_SIZE, page * RESULT_PAGE_SIZE),
    enabled: Boolean(run),
    refetchInterval: run && !TERMINAL.has(run.job_status) ? 3000 : false,
  })
  const results = resultsQuery.data ?? []
  const terminal = run ? TERMINAL.has(run.job_status) : false
  const { refetch: refetchResults } = resultsQuery
  const previousRun = useRef<{ id: string; terminal: boolean } | null>(null)
  useEffect(() => {
    const previous = previousRun.current
    if (run && previous?.id === runId && !previous.terminal && terminal) {
      // Status and result polling may finish out of order; read the terminal page once more.
      void refetchResults()
    }
    if (run) previousRun.current = { id: runId, terminal }
  }, [run, runId, terminal, refetchResults])
  const completedCases = run?.completed_cases ?? 0
  const pageCount = Math.max(1, Math.ceil(completedCases / RESULT_PAGE_SIZE))

  if (runQuery.isPending) return <Card title="运行详情"><Empty text="正在读取运行信息…" /></Card>
  if (runQuery.isError || !run) return <Card title="运行详情">
    <div className="space-y-3">
      <p role="alert" className="text-xs text-red-700">{runQuery.error ? errMessage(runQuery.error) : '运行记录不存在或当前账号无权查看。'}</p>
      <div className="flex gap-2">
        <button type="button" className={ctl} onClick={() => void runQuery.refetch()}><RotateCw size={12} className="mr-1 inline" aria-hidden="true" />重试</button>
        <button type="button" className={ctlGhost} onClick={onBack}>返回运行记录</button>
      </div>
    </div>
  </Card>

  const fingerprint = runQuery.data.fingerprint
  const snapshotEvaluationMode = typeof run.snapshot_json?.evaluation_mode === 'string'
    ? run.snapshot_json.evaluation_mode
    : null
  const evaluationMode = run.evaluation_mode || snapshotEvaluationMode || fingerprint.evaluation_mode
  const currentPhase = PHASES.findIndex(([phase]) => phase === run.job_status)
  const hasTotal = Number.isInteger(run.total_cases) && run.total_cases > 0
  const hasCount = Number.isInteger(run.completed_cases) && run.completed_cases >= 0
  const hasProgress = hasTotal && hasCount && run.completed_cases <= run.total_cases
  const recordedText = hasCount
    ? hasTotal
      ? `已记录 ${run.completed_cases} / ${run.total_cases} 题`
      : `已记录 ${run.completed_cases} 题（总数未确认）`
    : '样本进度未确认'
  const passedText = Number.isInteger(run.passed_cases) && run.passed_cases >= 0 && hasCount && run.passed_cases <= run.completed_cases
    ? ` · 达标 ${run.passed_cases} 题`
    : ''

  return <div className="space-y-4">
    <header className="flex flex-wrap items-start justify-between gap-3">
      <div>
        <button type="button" className={`${ctlGhost} -ml-2 mb-1`} onClick={onBack}>
          <ArrowLeft size={13} className="mr-1 inline" aria-hidden="true" />返回运行记录
        </button>
        <h2 className="text-base font-semibold text-text-primary">运行详情</h2>
        <p className="mt-1 break-all font-mono text-[11px] text-text-muted">{run.run_id}</p>
      </div>
      {!terminal && currentPhase >= 0 && onCancel && <button type="button" className={ctlGhost} disabled={cancelPending} onClick={() => onCancel(run)}>
        {cancelPending ? '取消待确认' : '取消运行'}
      </button>}
      {run.job_status === 'completed' && onGoCompare && <button type="button" className={ctl} onClick={() => onGoCompare(run.run_id)}>
        对比运行<ArrowRight size={12} className="ml-1 inline" aria-hidden="true" />
      </button>}
    </header>

    <Card title="运行进度" subtitle="按服务端记录更新，无需留在此页等待。">
      {!terminal && currentPhase >= 0 && <ol aria-label="评测阶段" className="mb-3 grid grid-cols-2 gap-1.5 text-xs sm:grid-cols-4">
        {PHASES.map(([phase, label], index) => <li
          key={phase}
          aria-current={index === currentPhase ? 'step' : undefined}
          className={`rounded-md px-2 py-1.5 ${index === currentPhase ? 'bg-accent-soft font-semibold text-accent' : 'bg-bg-elevated text-text-secondary'}`}
        >{label}</li>)}
      </ol>}
      <p role="status" aria-live="polite" aria-atomic="true" className="text-xs text-text-secondary">
        {evaluationExecutionStatus(run.job_status, run.invalid_reason).text} · {recordedText}{passedText}
      </p>
      {hasProgress && <progress aria-label="已记录题量" value={run.completed_cases} max={run.total_cases} className="mt-2 block h-1.5 w-full accent-accent" />}
      <p className="mt-2 text-xs text-text-muted">{!terminal && cancelPending ? '等待后端确认取消，仍显示最近一次执行状态。' : progressGuidance(run.job_status, run.invalid_reason)}</p>
    </Card>

    <Card title="运行摘要" subtitle="状态和质量裁决来自服务端运行记录。">
      <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
        <SummaryValue label="执行状态"><Badge {...evaluationExecutionStatus(run.job_status, run.invalid_reason)} /></SummaryValue>
        <SummaryValue label="质量裁决"><Badge {...evaluationGateStatus(run.job_status, run.gate_verdict)} /></SummaryValue>
        <SummaryValue label="评测对象">{run.evaluation_target
          ? [TARGET_LABELS[run.evaluation_target.id] || '未登记对象', run.evaluation_target.version].filter(Boolean).join(' · ')
          : '历史记录未绑定对象'}</SummaryValue>
        <SummaryValue label="评测集">{[run.dataset_name || '名称未记录', run.dataset_version].filter(Boolean).join(' · ')}</SummaryValue>
        <SummaryValue label="评测方案">{run.suite_name || run.suite_key || '—'} · v{run.suite_version || '—'}</SummaryValue>
        <SummaryValue label="运行方式">{modeShort(evaluationMode, run.module)}</SummaryValue>
        <SummaryValue label="总费用">{fmtCost(run.cost_amount, run.cost_currency)}</SummaryValue>
        <SummaryValue label="开始时间">{timeShort(run.started_at || run.created_at)}</SummaryValue>
        <SummaryValue label="耗时">{elapsedText(run.started_at, run.finished_at)}</SummaryValue>
      </div>
      {run.invalid_reason && run.job_status !== 'cancelled' && <p className="mt-3 rounded-md border border-amber-200 bg-amber-50 p-2.5 text-xs text-amber-900"> {run.job_status === 'blocked'
        ? '运行未开始，请检查评测方案和环境。'
        : run.invalid_reason === 'timeout'
          ? '执行已超时。保留超时前已完成结果，未完成题目不计入，本次没有最终质量裁决。'
          : '本次结果不能用于判断质量，请检查运行条件或联系管理员。'}</p>}
    </Card>


    <Card title="逐用例结果" subtitle="执行错误和跳过样本会单独标记；查看单条记录可展开答案、评分、证据和 Trace。">
      {(resultsQuery.isPending || (resultsQuery.isFetching && results.length === 0)) ? <Empty text="正在读取逐题结果…" />
        : resultsQuery.isError ? <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-red-200 p-3 text-xs text-red-700">
          <span role="alert">{errMessage(resultsQuery.error)}</span>
          <button type="button" className={ctlGhost} onClick={() => void resultsQuery.refetch()}>重新读取</button>
        </div>
          : results.length === 0 && completedCases > 0 ? <div className="flex flex-wrap items-center justify-between gap-2 py-3 text-xs text-text-secondary">
            <span role="status">运行已记录用例，逐题明细暂未返回。</span>
            <button type="button" className={ctlGhost} onClick={() => void resultsQuery.refetch()}>重新读取</button>
          </div>
          : results.length === 0 ? <Empty text={evaluationEmptyResult(run.job_status, run.invalid_reason)} />
            : <TableWrap minWidth={760}>
              <thead className="bg-bg-elevated"><tr><Th>用例</Th><Th>修订</Th><Th>结果</Th><Th end>主评分</Th><Th>失败阶段</Th><Th end>时延</Th><Th>操作</Th></tr></thead>
              <tbody className="divide-y divide-border-subtle">
                {results.map(result => {
                  const score = result.status === 'pass' || result.status === 'fail' ? primaryScore(result.scores) : null
                  return <tr key={result.result_id}>
                    <Td mono>{result.case_id.slice(0, 8)}</Td>
                    <Td>r{result.case_revision}</Td>
                    <Td><Badge {...evaluationCaseStatus(result.status)} /></Td>
                    <Td end>{score === null ? '—' : score.toFixed(2)}</Td>
                    <Td>{result.failure_stage || '—'}</Td>
                    <Td end>{typeof result.latency_ms === 'number' ? `${result.latency_ms} ms` : '—'}</Td>
                    <Td><EvaluationV2RunCaseDetailButton runId={run.run_id} caseId={result.case_id} caseStatus={result.status} /></Td>
                  </tr>
                })}
              </tbody>
            </TableWrap>}
      {completedCases > 0 && <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-border-subtle pt-3">
        <p className="text-[11px] text-text-muted">{recordedText} · 每页 {RESULT_PAGE_SIZE} 条</p>
        <div className="flex items-center gap-2">
          <button type="button" className={ctl} disabled={page === 0 || resultsQuery.isFetching} onClick={() => setPage(current => Math.max(0, current - 1))}>上一页</button>
          <span className="min-w-20 text-center text-[11px] text-text-muted">第 {Math.min(page + 1, pageCount)} / {pageCount} 页</span>
          <button type="button" className={ctl} disabled={page >= pageCount - 1 || resultsQuery.isFetching} onClick={() => setPage(current => Math.min(pageCount - 1, current + 1))}>下一页</button>
        </div>
      </div>}
    </Card>

    <details className="rounded-lg border border-border-subtle bg-surface-base p-3">
      <summary className="cursor-pointer text-xs font-medium text-text-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent">
        运行环境指纹<span className="ml-2 font-normal text-text-muted">模型、Prompt、数据集和语料快照</span>
      </summary>
      <dl className="mt-3 grid gap-x-5 gap-y-2 text-xs sm:grid-cols-2">
        <div><dt className="text-text-muted">Runner</dt><dd className="mt-0.5 break-words text-text-primary">{fingerprint.runner || '—'}</dd></div>
        <div><dt className="text-text-muted">生成模型</dt><dd className="mt-0.5 break-words text-text-primary">{fingerprint.generation_model || '未记录'}</dd></div>
        <div><dt className="text-text-muted">Embedding</dt><dd className="mt-0.5 break-words text-text-primary">{fingerprint.embedding_model || '—'}</dd></div>
        <div><dt className="text-text-muted">Rerank</dt><dd className="mt-0.5 break-words text-text-primary">{fingerprint.rerank_model || '—'}</dd></div>
        <div><dt className="text-text-muted">数据集版本</dt><dd className="mt-0.5 break-all font-mono text-[11px] text-text-primary">{fingerprint.dataset_version_id || '—'}</dd></div>
        <div><dt className="text-text-muted">语料快照</dt><dd className="mt-0.5 break-all font-mono text-[11px] text-text-primary">{fingerprint.corpus_snapshot_id || '—'}</dd></div>
        <div className="sm:col-span-2"><dt className="text-text-muted">Prompt 版本</dt><dd className="mt-0.5 break-words text-text-primary">{Object.keys(fingerprint.prompt_versions || {}).length
          ? Object.entries(fingerprint.prompt_versions || {}).map(([key, value]) => `${key}@${String(value)}`).join(' · ')
          : '未指定'}</dd></div>
      </dl>
    </details>
  </div>
}
