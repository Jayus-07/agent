/**
 * /tools 动态工具详情抽屉的「调试」：只读测试调用（走完整治理链）。
 * （自 page.tsx 拆出，纯移动。）invokeSchemaProperties 同时被抽屉
 * 「Schema」Tab 使用，一并导出。
 */
import { useRef, useState } from 'react'
import { Loader2, Plug } from 'lucide-react'
import { AssetActionButton } from '@/components/layout/AssetPageShell'
import { useToast } from '@/components/shared/Toast'
import { testInvokeMcpTool, type McpTool, type TestInvokeResult } from '@/api/mcp'
import { ApiError, errMessage } from '@/api/client'

export function testInvokeFailureGuidance(errorCode: string): string {
  switch (errorCode) {
    case 'UPSTREAM_TIMEOUT':
    case 'read_timeout':
      return '上游服务没有在时限内返回。先到「连接中心」测试连接；若连接正常，请检查上游服务耗时或该工具的超时设置，再重试。'
    case 'connect_timeout':
      return '无法连接到 MCP 服务。先到「连接中心」测试连接，并核对服务地址、网络范围和上游服务状态。'
    case 'permission_denied':
    case 'product_capability_denied':
      return '当前产品身份没有这项工具的权限。检查本页所选产品和「执行策略」中的授权范围，确认后再测试。'
    case 'tool_not_registered':
      return '工具尚未进入运行时。检查连接是否启用、工具是否审核通过以及 Schema 是否发生变化，然后刷新工具列表。'
    default:
      return '先核对连接是否可用、所选产品是否已获授权、输入参数是否符合 Schema；仍失败时将错误码交给管理员排查。'
  }
}

function testInvokeErrorTraceId(error: unknown): string | undefined {
  if (!(error instanceof ApiError) || !error.detail || typeof error.detail !== 'object') {
    return undefined
  }
  const detail = (error.detail as Record<string, unknown>).detail
  if (!detail || typeof detail !== 'object') return undefined
  const traceId = (detail as Record<string, unknown>).trace_id
  return typeof traceId === 'string' && traceId ? traceId : undefined
}

function testInvokeStatusLabel(status: string): string {
  if (status === 'success') return '成功'
  if (status === 'degraded') return '部分成功'
  if (status === 'failed') return '失败'
  if (status === 'unauthorized') return '无权限'
  if (status === 'timeout') return '超时'
  if (status === 'invalid_request') return '请求无效'
  return status
}

export type SchemaPropertyDef = {
  type?: string
  description?: string
  enum?: unknown[]
  required?: boolean
}

export function invokeSchemaProperties(tool: McpTool): [string, SchemaPropertyDef | undefined][] {
  const schema = tool.snapshots?.[0]?.input_schema as
    { properties?: Record<string, SchemaPropertyDef>; required?: string[] } | undefined
  const required = new Set(schema?.required ?? [])
  return Object.entries(schema?.properties ?? {}).map(([name, property]) => [
    name,
    { ...property, required: required.has(name) },
  ])
}

export function formatSchemaEnum(values?: unknown[]): string {
  return (values ?? []).map((value) => (
    typeof value === 'string' ? value : JSON.stringify(value)
  )).join('、')
}

export function DebugInvokeForm({ tool }: { tool: McpTool }) {
  const toast = useToast()
  const [invokeArgs, setInvokeArgs] = useState('{}')
  const [invokeProduct, setInvokeProduct] = useState<'internal' | 'agent' | 'customer_service'>('internal')
  const [submitting, setSubmitting] = useState(false)
  const [invokeResult, setInvokeResult] = useState<TestInvokeResult | null>(null)
  const [invokeError, setInvokeError] = useState<{ message: string; traceId: string } | null>(null)
  const submittingRef = useRef(false)

  const runInvoke = async () => {
    if (submittingRef.current) return
    submittingRef.current = true
    setSubmitting(true)
    setInvokeResult(null)
    setInvokeError(null)
    try {
      let args: Record<string, unknown>
      try {
        args = JSON.parse(invokeArgs || '{}')
      } catch {
        toast.error('参数必须是合法 JSON 对象')
        return
      }
      const result = await testInvokeMcpTool(tool.id, args, invokeProduct)
      setInvokeResult(result)
      if (result.tool_status === 'success') toast.success(`调用成功 (${result.elapsed_ms}ms)`)
      else if (result.tool_status === 'degraded') {
        toast.warning(result.error_message || '调用部分成功，结果可能不完整。')
      }
      else toast.warning(`调用未成功: ${result.tool_status}${result.error_code ? ` / ${result.error_code}` : ''}`)
    } catch (e) {
      const traceId = testInvokeErrorTraceId(e)
      if (traceId) setInvokeError({ message: errMessage(e), traceId })
      toast.error(`测试调用失败: ${errMessage(e)}`)
    } finally {
      submittingRef.current = false
      setSubmitting(false)
    }
  }

  return (
    <div className="grid gap-3 text-[12.5px]">
      <div>
        <div className="mb-1 text-text-muted">参数 Schema（来自发现快照）</div>
        {invokeSchemaProperties(tool).length === 0 ? <div className="text-text-muted">无参数</div> : (
          <table className="w-full">
            <thead>
              <tr className="text-left text-[11px] text-text-muted">
                <th className="py-1 pr-3 font-normal">参数</th>
                <th className="py-1 pr-3 font-normal">类型</th>
                <th className="py-1 pr-3 font-normal">必填</th>
                <th className="py-1 pr-3 font-normal">允许值</th>
                <th className="py-1 font-normal">说明（上游声明，不可信）</th>
              </tr>
            </thead>
            <tbody>
              {invokeSchemaProperties(tool).map(([pname, pdef]) => (
                <tr key={pname} className="border-t border-border-subtle">
                  <td className="py-1 pr-3 font-mono">{pname}</td>
                  <td className="py-1 pr-3">{pdef?.type ?? '-'}</td>
                  <td className="py-1 pr-3">{pdef?.required ? '必填' : '可选'}</td>
                  <td className="max-w-40 break-all py-1 pr-3">
                    {formatSchemaEnum(pdef?.enum) || '—'}
                  </td>
                  <td className="py-1 text-text-muted">{pdef?.description ?? ''}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
      <label className="flex flex-col gap-1">
        <span className="text-text-muted">测试参数（JSON，走完整治理链）</span>
        <textarea value={invokeArgs} onChange={(e) => setInvokeArgs(e.target.value)} rows={4}
          className="rounded border border-border-subtle bg-surface-base px-2 py-1.5 font-mono" />
      </label>
      <label className="flex flex-col gap-1">
        <span className="text-text-muted">产品身份（验证真实授权边界）</span>
        <select value={invokeProduct} onChange={(e) => setInvokeProduct(e.target.value as typeof invokeProduct)}
          className="rounded border border-border-subtle bg-surface-base px-2 py-1.5">
          <option value="internal">internal（运维身份，不校验产品授权）</option>
          <option value="agent">agent（主助手，校验授权）</option>
          <option value="customer_service">customer_service（客服，校验授权）</option>
        </select>
        <span className="text-text-muted">仅只读工具可测试；写操作走真实业务链路。</span>
      </label>
      <div>
        <AssetActionButton tone="primary" disabled={submitting} onClick={() => void runInvoke()}>
          {submitting ? <Loader2 size={14} className="animate-spin" /> : <Plug size={14} />}
          执行测试调用
        </AssetActionButton>
      </div>
      {invokeResult && (
        <div className="rounded border border-border-subtle bg-surface-base p-3" role="status" aria-live="polite">
          <div className="mb-2 flex flex-wrap items-center gap-x-2 gap-y-1">
            <span className={`rounded px-1.5 py-0.5 text-[11px] font-medium ${
              ['success', 'degraded'].includes(invokeResult.tool_status)
                ? 'bg-emerald-100 text-emerald-700'
                : 'bg-red-100 text-red-700'}`}>
              {testInvokeStatusLabel(invokeResult.tool_status)}
            </span>
            <span className="text-text-muted">{invokeResult.elapsed_ms}ms</span>
            {invokeResult.trace_id && (
              <a
                href={`/observability/traces/${encodeURIComponent(invokeResult.trace_id)}`}
                className="inline-flex min-h-8 items-center rounded text-accent underline underline-offset-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
              >
                查看 Trace（{invokeResult.trace_id}）
              </a>
            )}
            {(invokeResult.error_code || invokeResult.error_message) && (
              <span className={`break-all font-mono text-[11px] ${invokeResult.tool_status === 'degraded' ? 'text-amber-700' : 'text-red-600'}`}>
                {invokeResult.error_code ? `${invokeResult.error_code}: ` : ''}{invokeResult.error_message}
              </span>
            )}
          </div>
          {!['success', 'degraded'].includes(invokeResult.tool_status) && (
            <div className="mb-3 rounded bg-red-50 p-2 text-[12px] text-red-900">
              <div className="font-medium">下一步</div>
              <p className="mt-1">{testInvokeFailureGuidance(invokeResult.error_code)}</p>
              {!invokeResult.trace_id && (
                <p className="mt-2 text-[11px]">本次调用没有返回 Trace 编号，请稍后重试或联系管理员。</p>
              )}
            </div>
          )}
          <details>
            <summary className="min-h-8 cursor-pointer text-[11px] text-text-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent">
              查看原始返回
            </summary>
            <pre className="mt-2 max-h-64 overflow-auto whitespace-pre-wrap break-all rounded bg-surface-elevated p-2 text-[11px]">
              {JSON.stringify(invokeResult.result, null, 2)}
            </pre>
          </details>
        </div>
      )}
      {invokeError && (
        <div className="rounded border border-red-300 bg-red-50 p-3 text-[12px] text-red-900" role="alert">
          <p>{invokeError.message}</p>
          <a
            href={`/observability/traces/${encodeURIComponent(invokeError.traceId)}`}
            className="mt-2 inline-flex min-h-8 items-center rounded text-accent underline underline-offset-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
          >
            查看 Trace（{invokeError.traceId}）
          </a>
        </div>
      )}
    </div>
  )
}
