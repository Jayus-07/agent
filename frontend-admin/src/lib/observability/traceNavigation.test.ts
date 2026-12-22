import { describe, expect, it } from 'vitest'
import {
  buildEvaluationTraceHref,
  isEvaluationCenterReturnTo,
  resolveTraceReturnTo,
} from './traceNavigation'

describe('评测 Trace 返回路径', () => {
  it('从逐题详情直接打开 Trace，并把返回地址绑到原运行', () => {
    const href = buildEvaluationTraceHref('run-123', 'trace-456')
    const url = new URL(href, 'http://localhost')

    expect(url.pathname).toBe('/observability/traces/trace-456')
    expect(resolveTraceReturnTo(url.searchParams.get('returnTo'))).toBe(
      '/evaluations/center?tab=runs&run=run-123&view=history',
    )
    expect(isEvaluationCenterReturnTo(url.searchParams.get('returnTo') || '')).toBe(true)
  })

  it('保留监控列表返回路径并拒绝站外地址', () => {
    const monitoringPath = '/observability/monitoring?tab=traces&q=trace-456&range=24h'

    expect(resolveTraceReturnTo(monitoringPath)).toBe(monitoringPath)
    expect(resolveTraceReturnTo('https://example.com')).toBe('/observability/monitoring?tab=traces')
    expect(resolveTraceReturnTo('//example.com')).toBe('/observability/monitoring?tab=traces')
  })
})
