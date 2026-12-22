'use client'

/**
 * 域质量总览条：每域一张小卡（最近一次测评通过率/时间/状态），
 * 点击切换到该域。数据 = 前端聚合三来源记录（发布评测 / CLI 台账 /
 * V2 运行），每域取时间最新一条；不新增后端端点。
 */

import { useQuery } from '@tanstack/react-query'
import { evaluationService } from '@/api/evaluation'
import { promptsService } from '@/api/prompts'
import { atLeast } from '@/lib/auth'
import { evaluationExecutionStatus } from './evaluationRunFormatting'
import { ctl } from './proto/evalUi'
import {
  ALL_DOMAIN,
  EVAL_DOMAINS,
  domainLabel,
  moduleToDomain,
  promptKeyToDomain,
  type DomainFilter,
  type EvalDomain,
} from './domains'

const OVERVIEW_LIMIT = 50

interface DomainLatest {
  passRate: number | null
  time: string | null
  running: boolean
  status: string
  source?: string | null
  recorded?: string
  qualityInvalid?: boolean
}

function asNumber(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function pickLatest(current: DomainLatest | undefined, candidate: DomainLatest): DomainLatest {
  if (!current) return candidate
  const currentTime = current.time ? new Date(current.time).getTime() : 0
  const candidateTime = candidate.time ? new Date(candidate.time).getTime() : 0
  return candidateTime >= currentTime ? candidate : current
}

function fmtTime(value: string | null): string {
  if (!value) return '—'
  const d = new Date(value)
  return Number.isNaN(d.getTime()) ? '—' : `${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

function sourceLabel(source: string | null | undefined): string {
  const value = (source || '').trim().toLowerCase()
  if (['v2', 'evaluation_v2', 'managed', 'eval-center'].includes(value)) return '管理端运行'
  if (value.includes('prompt') || value.includes('release')) return 'Prompt 发布评测'
  if (['cli', 'manual'].includes(value)) return 'CLI 台账'
  if (value === 'online') return '线上采样'
  if (value === 'ledger' || value === 'file') return '历史台账'
  return '来源未标注'
}

export default function DomainOverviewBar({ domain, onSelectDomain }: { domain: DomainFilter; onSelectDomain: (next: DomainFilter) => void }) {
  const allowed = atLeast('super_admin')
  const overviewQuery = useQuery({
    queryKey: ['admin', 'evaluation-domain-overview'],
    enabled: allowed,
    queryFn: async () => {
      try {
        const unified = await evaluationService.getDomainOverview()
        if (unified && Object.keys(unified).length > 0) {
          const latest = {} as Record<EvalDomain, DomainLatest | undefined>
          for (const item of EVAL_DOMAINS) {
            const entry = unified[item.key]
            if (entry && (entry.run_id || entry.time || entry.status)) {
              latest[item.key] = {
                passRate: asNumber(entry.pass_rate),
                time: entry.time || null,
                running: Boolean(entry.running),
                status: entry.status || (entry.running ? "running" : ""),
                source: entry.source,
                qualityInvalid: String(entry.gate_verdict || "").toUpperCase() === "INVALID",
                recorded: Number.isInteger(entry.total_cases) && entry.total_cases > 0
                  && typeof entry.completed_cases === "number" && Number.isInteger(entry.completed_cases) && entry.completed_cases >= 0
                  && entry.completed_cases <= entry.total_cases
                  ? `已记录 ${entry.completed_cases} / ${entry.total_cases} 题`
                  : undefined,
              }
            }
          }
          return latest
        }
      } catch {
        // 服务端端点不可达时软降级为既有多路前端聚合
      }
      const [releasesResult, ledgerResult, v2Result] = await Promise.allSettled([
        promptsService.listAllReleases(OVERVIEW_LIMIT),
        evaluationService.listRuns(OVERVIEW_LIMIT),
        evaluationService.listV2Runs(OVERVIEW_LIMIT),
      ])
      if ([releasesResult, ledgerResult, v2Result].some(result => result.status === 'rejected')) {
        throw new Error('备用评测摘要数据读取失败')
      }
      const releases = releasesResult.status === 'fulfilled' ? releasesResult.value : []
      const ledgerRuns = ledgerResult.status === 'fulfilled' ? ledgerResult.value : []
      const v2Runs = v2Result.status === 'fulfilled' ? v2Result.value : []
      const latest = {} as Record<EvalDomain, DomainLatest | undefined>
      for (const record of releases) {
        const key = promptKeyToDomain(record.prompt_key)
        const passRate = asNumber((record.metrics as Record<string, unknown> | undefined)?.candidate_pass_rate)
        latest[key] = pickLatest(latest[key], {
          passRate,
          time: record.created_at || record.updated_at || null,
          running: !['failed', 'passed', 'approved', 'published', 'rolled_back'].includes(record.status),
          source: 'prompt_release',
          status: ['passed', 'approved', 'published'].includes(record.status) ? 'completed'
            : ['failed', 'rolled_back'].includes(record.status) ? 'failed' : 'running',
        })
      }
      for (const run of ledgerRuns) {
        const key = moduleToDomain(run.module)
        latest[key] = pickLatest(latest[key], {
          passRate: asNumber(run.pass_rate),
          time: run.timestamp || null,
          running: ['running', 'executing'].includes(run.status || ''),
          source: run.trigger || 'ledger',
          status: /^(?:PASS|completed)$/i.test(run.status || '') ? 'completed' : run.status || '',
          qualityInvalid: String(run.validity || '').toUpperCase() === 'INVALID',
        })
      }
      for (const run of v2Runs) {
        const key = moduleToDomain(run.module)
        const total = asNumber(run.total_cases) ?? 0
        const passed = asNumber(run.passed_cases)
        latest[key] = pickLatest(latest[key], {
          passRate: total > 0 && passed !== null ? passed / total : null,
          time: run.finished_at || run.created_at || null,
          running: !['completed', 'failed', 'cancelled', 'blocked'].includes(run.job_status),
          status: run.job_status,
          source: 'v2',
          qualityInvalid: String(run.gate_verdict || '').toUpperCase() === 'INVALID',
          recorded: total > 0 && Number.isInteger(run.completed_cases) && run.completed_cases >= 0 && run.completed_cases <= total
            ? '已记录 ' + run.completed_cases + ' / ' + total + ' 题' : undefined,
        })
      }
      return latest
    },
    refetchInterval: query => (Object.values(query.state.data ?? {}).some(item => item?.running) ? 5000 : false),
  })

  const latest = overviewQuery.data

  return <div className="flex flex-wrap items-stretch gap-2 px-3 pb-2 pt-3" role="group" aria-label="按业务域筛选">
    <button
      type="button"
      aria-pressed={domain === ALL_DOMAIN}
      className={`${ctl} self-center px-3 py-2 text-xs ${domain === ALL_DOMAIN ? 'border-accent text-accent' : ''}`}
      onClick={() => onSelectDomain(ALL_DOMAIN)}
    >全部</button>
    {!allowed ? EVAL_DOMAINS.map(item => {
      const selected = domain === item.key
      return <button
        key={item.key}
        type="button"
        aria-pressed={selected}
        className={`${ctl} self-center px-3 py-2 text-xs ${selected ? 'border-accent text-accent' : ''}`}
        onClick={() => onSelectDomain(item.key)}
      >{domainLabel(item.key)}</button>
    }) : EVAL_DOMAINS.map(item => {
      const info = latest?.[item.key]
      const selected = domain === item.key
      const rate = info?.status === 'completed' && info.passRate !== null ? `${(info.passRate * 100).toFixed(1)}%` : null
      const summary = info?.qualityInvalid
        ? ['结果无效', info.recorded].filter(Boolean).join(' · ')
        : rate ? '通过率 ' + rate : [evaluationExecutionStatus(info?.status || '').text, info?.recorded].filter(Boolean).join(' · ')
      return <button
        key={item.key}
        type="button"
        aria-pressed={selected}
        className={`${ctl} flex min-w-36 flex-col items-start gap-0.5 px-3 py-2 text-left ${selected ? 'border-accent' : ''}`}
        onClick={() => onSelectDomain(item.key)}
      >
        <span className="flex items-center gap-1.5 text-xs font-medium text-text-primary">
          {domainLabel(item.key)}
          {info?.running && <span className="inline-block size-1.5 animate-pulse rounded-full bg-sky-500" aria-label="评测运行中" />}
        </span>
        {info
          ? <>
            <span className="text-[11px] text-text-secondary">{summary}</span>
            <span className="text-[11px] text-text-muted">{sourceLabel(info.source)} · {fmtTime(info.time)}</span>
          </>
          : <span className="text-[11px] text-text-muted">{overviewQuery.isLoading ? '正在读取…' : overviewQuery.isError ? '读取失败' : '暂无评测'}</span>}
      </button>
    })}
  </div>
}
