'use client'

import { usePathname, useRouter, useSearchParams } from 'next/navigation'
import { useEffect, useMemo, useState } from 'react'
import { useWorkbenchTab } from '@/components/workbench/useWorkbenchTab'
import EvaluationDatasetWorkspace from './EvaluationDatasetWorkspace'
import FailedTracesTab from './proto/FailedTracesTab'
import RunsTab from './proto/RunsTab'
import CompareTab from './proto/CompareTab'
import { ALL_DOMAIN, EVAL_DOMAINS, EVAL_MODULES, isDomainFilter, type DomainFilter } from './domains'

type EvaluationTab = 'datasets' | 'traces' | 'runs' | 'compare'
const TABS: readonly { id: EvaluationTab; label: string }[] = [
  { id: 'datasets', label: '数据集管理' },
  { id: 'traces', label: '失败 Trace' },
  { id: 'runs', label: '运行评测' },
  { id: 'compare', label: '结果对比' },
]
const TAB_IDS = TABS.map(item => item.id) as readonly EvaluationTab[]
// 保留旧链接，只把旧功能名映射到现在更清楚的四个入口。
const LEGACY_TABS: Record<string, EvaluationTab> = {
  overview: 'datasets',
  generate: 'datasets',
  review: 'datasets',
  trace: 'traces',
  suites: 'runs',
  results: 'runs',
  bindings: 'runs',
  gates: 'runs',
  feedback: 'datasets',
  comparison: 'compare',
}

export default function EvaluationCenter() {
  const searchParams = useSearchParams()
  const router = useRouter()
  const pathname = usePathname()
  const { tab: fallbackTab, selectTab } = useWorkbenchTab(TAB_IDS, 'datasets')
  const requested = searchParams.get('tab') || ''
  const activeTab = LEGACY_TABS[requested] || (TAB_IDS.includes(requested as EvaluationTab) ? requested as EvaluationTab : fallbackTab)
  const label = TABS.find(item => item.id === activeTab)?.label || '数据集'
  const [visitedTabs, setVisitedTabs] = useState<Set<EvaluationTab>>(() => new Set([activeTab]))
  useEffect(() => {
    setVisitedTabs(current => current.has(activeTab) ? current : new Set([...current, activeTab]))
  }, [activeTab])
  const selectEvaluationTab = (next: EvaluationTab) => {
    setVisitedTabs(current => current.has(next) ? current : new Set([...current, next]))
    selectTab(next)
  }

  // 六个模块共用一个选择入口；旧的 ?domain= 链接继续有效。
  const requestedDomain = searchParams.get('domain') || ''
  const domain: DomainFilter = isDomainFilter(requestedDomain) ? requestedDomain : ALL_DOMAIN
  const selectDomain = (next: DomainFilter, preserveDatasetView = false) => {
    const nextParams = new URLSearchParams(searchParams.toString())
    if (next !== domain) {
      const keepCandidateView = preserveDatasetView && activeTab === 'datasets' && searchParams.get('dataset_view') === 'candidates'
      nextParams.delete('target')
      nextParams.delete('run')
      nextParams.delete('view')
      nextParams.delete('run_page')
      nextParams.delete('suite_version_id')
      nextParams.delete('prompt')
      nextParams.delete('pv')
      nextParams.delete('dataset_page')
      nextParams.delete('dataset_id')
      nextParams.delete('dataset_view')
      nextParams.delete('trace_page')
      if (keepCandidateView) nextParams.set('dataset_view', 'candidates')
      else {
        nextParams.delete('dataset_q')
        nextParams.delete('candidate_source')
      }
    }
    if (next === ALL_DOMAIN) nextParams.delete('domain')
    else nextParams.set('domain', next)
    const query = nextParams.toString()
    router.push(query ? pathname + '?' + query : pathname)
  }

  // 发布方案后把版本 ID 放进地址，刷新后仍能接着配置；旧深链保持兼容。
  const urlSuiteVersionId = searchParams.get('suite_version_id') || ''
  const effectiveSuiteVersionId = urlSuiteVersionId
  const focusRunId = searchParams.get('run') || ''
  const historyTargetId = searchParams.get('target') || ''
  const historyOpen = searchParams.get('view') === 'history'
  const requestedRunPage = Number(searchParams.get('run_page') || '0')
  const historyPage = Number.isSafeInteger(requestedRunPage) && requestedRunPage >= 0 && requestedRunPage <= 10000
    ? requestedRunPage : 0
  // 失败 Trace 分页深链：刷新后停留在原页，与 dataset_page / run_page 同一模式。
  const requestedTracePage = Number(searchParams.get('trace_page') || '0')
  const tracePage = Number.isSafeInteger(requestedTracePage) && requestedTracePage >= 0 && requestedTracePage <= 10000
    ? requestedTracePage : 0
  const updateTraceLocation = (page: number) => {
    const params = new URLSearchParams(searchParams.toString())
    if (page > 0) params.set('trace_page', String(page))
    else params.delete('trace_page')
    router.replace(pathname + '?' + params.toString())
  }
  const updateRunLocation = (runId: string, targetId: string, history: boolean, page = historyPage) => {
    const params = new URLSearchParams(searchParams.toString())
    params.set('tab', 'runs')
    for (const [key, value] of [
      ['run', runId],
      ['target', targetId],
      ['view', history ? 'history' : ''],
      ['run_page', history && page > 0 ? String(page) : ''],
    ]) {
      if (value) params.set(key, value)
      else params.delete(key)
    }
    router.replace(pathname + '?' + params.toString())
  }



  // Prompt 治理页深链：/evaluations/center?tab=runs&prompt=<key>&pv=<version>
  const promptPrefill = useMemo(() => {
    const key = (searchParams.get('prompt') || '').trim()
    const version = (searchParams.get('pv') || '').trim()
    if (!key) return null
    return { key, version: version || '' }
  }, [searchParams])

  return <div className="flex min-h-0 flex-1 flex-col overflow-hidden bg-bg-root">
    <header className="shrink-0 border-b border-border-subtle bg-surface-base px-4 py-5 sm:px-6">
      <div className="mx-auto w-full max-w-[1500px]">
        <p className="text-xs font-medium text-text-muted">评测平台 / {label}</p>
        <div className="mt-1 flex flex-wrap items-end justify-between gap-x-6 gap-y-2">
          <div>
            <h1 className="text-xl font-semibold tracking-tight text-text-primary">评测中心</h1>
            <p className="mt-1 text-xs leading-5 text-text-secondary">按业务模块管理题集、候选和版本，再运行评测并追溯每道题的结果。</p>
          </div>
          <span className="text-[11px] text-text-muted">当前模块：<b className="font-medium text-text-primary">{domain === 'all' ? '全部模块' : EVAL_DOMAINS.find(item => item.key === domain)?.label || domain}</b></span>
        </div>
      </div>
    </header>
    <div className="mx-auto flex min-h-0 w-full max-w-[1500px] flex-1 flex-col">
      <nav className="shrink-0 border-b border-border-subtle bg-surface-base px-4 py-3 sm:px-6" aria-label="评测业务模块">
        <div className="mx-auto flex w-full max-w-[1500px] flex-wrap items-center gap-2">
          <span className="mr-1 text-[11px] font-medium text-text-muted">业务模块</span>
          <button type="button" aria-pressed={domain === ALL_DOMAIN} onClick={() => selectDomain(ALL_DOMAIN)} className={'rounded-md px-2.5 py-1.5 text-xs transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent motion-reduce:transition-none ' + (domain === ALL_DOMAIN ? 'bg-accent-soft font-medium text-accent' : 'text-text-secondary hover:bg-bg-elevated hover:text-text-primary')}>全部</button>
          {EVAL_MODULES.map(item => <button key={item.key} type="button" aria-pressed={domain === item.key} onClick={() => selectDomain(item.key)} className={'rounded-md px-2.5 py-1.5 text-xs transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent motion-reduce:transition-none ' + (domain === item.key ? 'bg-accent-soft font-medium text-accent' : 'text-text-secondary hover:bg-bg-elevated hover:text-text-primary')}>{item.label}</button>)}
        </div>
      </nav>
      <nav className="shrink-0 border-b border-border-subtle bg-surface-base px-3" role="tablist" aria-label="评测中心功能区">
        <div className="flex gap-1 overflow-x-auto">
          {TABS.map(item => {
            const selected = item.id === activeTab
            return <button key={item.id} id={'evaluation-tab-' + item.id} type="button" role="tab" aria-selected={selected} aria-controls={'evaluation-panel-' + item.id} tabIndex={selected ? 0 : -1} onClick={() => selectEvaluationTab(item.id)} className={'-mb-px shrink-0 whitespace-nowrap border-b-2 px-4 py-3 text-sm transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent motion-reduce:transition-none ' + (selected ? 'border-accent font-medium text-accent' : 'border-transparent text-text-secondary hover:text-text-primary')}>
              <span>{item.label}</span>
            </button>
          })}
        </div>
      </nav>
      {TABS.map(item => {
        const selected = item.id === activeTab
        const mounted = selected || visitedTabs.has(item.id)
        return <section
          key={item.id}
          id={'evaluation-panel-' + item.id}
          role="tabpanel"
          aria-labelledby={'evaluation-tab-' + item.id}
          aria-label={item.label}
          hidden={!selected}
          className="min-h-0 flex-1 overflow-y-auto"
        >
          {!mounted ? null : item.id === 'datasets' ? (
            <div className="mx-auto w-full max-w-[1320px] px-4 py-5 sm:px-6" data-panel="datasets">
              <EvaluationDatasetWorkspace
                domain={domain}
                onSelectDomain={selectDomain}
                onGoRuns={suiteVersionId => {
                  setVisitedTabs(current => current.has('runs') ? current : new Set([...current, 'runs']))
                  const params = new URLSearchParams(searchParams.toString())
                  params.set('tab', 'runs')
                  if (suiteVersionId) params.set('suite_version_id', suiteVersionId)
                  router.push(pathname + '?' + params.toString())
                }}
                onGoTraces={() => selectEvaluationTab('traces')}
              />
            </div>
          ) : item.id === 'traces' ? (
            <div className="mx-auto w-full max-w-[1320px] px-4 py-5 sm:px-6">
              <FailedTracesTab domain={domain} pagePrefill={tracePage} onPageLocationChange={updateTraceLocation} />
            </div>
          ) : item.id === 'runs' ? (
            <div className="mx-auto w-full max-w-[1320px] px-4 py-5 sm:px-6">
              <RunsTab
                promptPrefill={promptPrefill}
                suiteVersionPrefill={effectiveSuiteVersionId}
                focusRunId={focusRunId}
                historyTargetPrefill={historyTargetId}
                historyPagePrefill={historyPage}
                historyOpen={historyOpen}
                onRunLocationChange={updateRunLocation}
                domain={domain}
              />
            </div>
          ) : (
            <div className="mx-auto w-full max-w-[1320px] px-4 py-5 sm:px-6">
              <CompareTab focusRunId={focusRunId || null} domain={domain} />
            </div>
          )}
        </section>
      })}
    </div>
  </div>
}
