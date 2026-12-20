const DEFAULT_TRACE_RETURN_TO = '/observability/monitoring?tab=traces'

export function resolveTraceReturnTo(requestedReturnTo: string | null | undefined): string {
  const target = requestedReturnTo || ''
  if (target === '/observability/monitoring' || target.startsWith('/observability/monitoring?')) return target
  if (target === '/evaluations/center' || target.startsWith('/evaluations/center?')) return target
  return DEFAULT_TRACE_RETURN_TO
}

export function isEvaluationCenterReturnTo(returnTo: string): boolean {
  return returnTo === '/evaluations/center' || returnTo.startsWith('/evaluations/center?')
}

export function buildEvaluationTraceHref(runId: string, traceId: string): string {
  const returnTo = `/evaluations/center?tab=runs&run=${encodeURIComponent(runId)}&view=history`
  const params = new URLSearchParams({ returnTo })
  return `/observability/traces/${encodeURIComponent(traceId)}?${params.toString()}`
}
