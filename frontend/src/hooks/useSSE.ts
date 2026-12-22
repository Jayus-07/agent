'use client'

import { useCallback, useEffect } from 'react'
import { useChatStore } from '@/store/chat'
import { streamChat, abortChat } from '@/api/chat'
import { apiErrorFromEnvelope } from '@/api/client'
import { invalidateSessionsCache } from '@/lib/sessions-cache'
import { nanoid } from 'nanoid'

// 模块级 abort controller：send / regenerate / stopStream 共用一份，
// 多组件各自调用 useSSE() 也操作同一条在途流，中止路由不会分裂
let activeController: AbortController | null = null
let activeSessionId: string | null = null
let activeRequestId: string | null = null
let activeTerminal = false
const INTERRUPTED_ANSWER_NOTICE = '> 已停止生成；以上内容可能不完整。'

function interruptedAnswer(content: string): string {
  const answer = content.trimEnd()
  return answer
    ? `${answer}\n\n${INTERRUPTED_ANSWER_NOTICE}`
    : '已停止生成，尚未收到可展示的回复内容。'
}

function cancelActiveStream(notifyServer = true) {
  const controller = activeController
  const sessionId = activeSessionId
  const requestId = activeRequestId
  const terminal = activeTerminal
  if (!controller) return
  const shouldNotifyServer = Boolean(
    notifyServer && !terminal && !controller.signal.aborted && sessionId && requestId,
  )

  controller.abort()
  if (activeController === controller) {
    activeController = null
    activeSessionId = null
    activeRequestId = null
    activeTerminal = false
  }
  if (shouldNotifyServer && sessionId && requestId) {
    void abortChat(sessionId, requestId, 'agent').catch(() => {})
  }
}

function preservePartialStream(state = useChatStore.getState()) {
  if (!activeSessionId || state.currentId !== activeSessionId
      || state.currentRequestId !== activeRequestId || !state.isLoading || activeTerminal) return

  state.attachTrace(state.currentId, {
    elapsed: 0,
    streamEvents: state.streamEvents,
    todoItems: state.todoItems,
    nodeLabels: state.nodeLabels,
  })
  state.replaceLastAssistant(
    interruptedAnswer(state.deltaText),
    state.currentId,
    undefined,
    undefined,
    state.thinkingText,
    state.thinkingSeconds ?? undefined,
  )
}

/**
 * #20 页面级卸载清理：路由离开聊天页时终止在途流（否则流继续跑完并计费）。
 * 只给聊天主视图（AgentWorkspace）调用——子组件的挂载/卸载
 * 不应中断全局在途流。切换会话时也立即中止旧请求并保存已生成内容。
 */
export function useAbortStreamOnUnmount() {
  useEffect(() => {
    const unsubscribe = useChatStore.subscribe((state, previous) => {
      if (state.currentId === previous.currentId || !activeController
          || state.currentId === activeSessionId) return

      preservePartialStream(previous)
      cancelActiveStream()
    })
    return () => {
      unsubscribe()
      preservePartialStream()
      cancelActiveStream()
    }
  }, [])
}

export function useSSE() {
  /** 执行一轮流式请求：重置流状态 → assistant 占位 → 消费 SSE 事件。
   *  不追加 user 消息——消息编排由调用方决定（send 先追加提问，regenerate 复用已有提问）。 */
  const runStream = useCallback(async (
    question: string,
    sessionId: string,
    // 会话级模型覆盖（B.9 决策②）；null / 缺省 = 走后端全局默认
    modelOverride?: string | null,
    // 主助手产品入口；产品范围由服务端注册路由固定。
  ) => {
    // Abort any previous in-flight stream before making this request authoritative.
    cancelActiveStream()
    const controller = new AbortController()
    activeController = controller
    activeSessionId = sessionId
    activeTerminal = false

    const requestId = nanoid(8)
    activeRequestId = requestId

    const store = useChatStore.getState()
    const { addMessage, addStreamEvent, replaceLastAssistant, setLoading, setError, setCurrentRequestId, resetStream } = store

    // 重置上次流式状态
    resetStream()
    setLoading(true)
    setError(null)
    setCurrentRequestId(requestId)

    // 添加占位消息
    addMessage('assistant', '', sessionId)

    try {
      for await (const evt of streamChat(
        { question, session_id: sessionId, request_id: requestId,
          idempotency_key: requestId,
          // 会话级模型覆盖：只有本次会话显式选过模型才带，否则用后端全局默认
          model: modelOverride || undefined },
        controller.signal,
        "agent",
      )) {
        if (controller.signal.aborted) return
        if (useChatStore.getState().currentRequestId !== requestId) {
          // 已切换会话或开始新请求；旧连接不再拥有当前页面状态。
          controller.abort()
          return
        }

        // 终态前快照真实过程事件（终态帧会清空 streamEvents，防 OOM）
        const isTerminal = evt.event === 'done' || evt.event === 'error' || evt.event === 'paused'
        if (isTerminal) activeTerminal = true
        const snapshot = isTerminal
          ? {
              streamEvents: useChatStore.getState().streamEvents,
              todoItems: useChatStore.getState().todoItems,
              nodeLabels: useChatStore.getState().nodeLabels,
            }
          : null

        addStreamEvent(evt, sessionId)

        // error 事件 → 立即持久化到消息内容
        if (evt.event === 'error') {
          if (snapshot) {
            useChatStore.getState().attachTrace(sessionId, {
              elapsed: 0,
              streamEvents: snapshot.streamEvents,
              todoItems: snapshot.todoItems,
              nodeLabels: snapshot.nodeLabels,
            })
          }
          setError(apiErrorFromEnvelope(evt.data))
          replaceLastAssistant(
            `## ${evt.data.message}`,
            sessionId,
            undefined, undefined, undefined, undefined, evt.data.trace_id,
          )
          // #19：error 帧后主动断开——后端可能不再发后续帧（连接悬挂，
          // 底层 socket 不释放），abort 让 for-await 立即终止
          controller.abort()
          // #7：闭包比对——若期间已发起新请求 B，A 的收尾不得清掉 B 的状态
          if (useChatStore.getState().currentRequestId === requestId) {
            setLoading(false)
          }
          return
        }

        // paused 不是错误：保留已经收到的回答与过程，并提供补足余额后的重发入口。
        if (evt.event === 'paused') {
          const finalState = useChatStore.getState()
          if (snapshot) {
            useChatStore.getState().attachTrace(sessionId, {
              elapsed: evt.data.elapsed,
              streamEvents: snapshot.streamEvents,
              todoItems: snapshot.todoItems,
              nodeLabels: snapshot.nodeLabels,
            })
          }
          setError(null)
          replaceLastAssistant(
            finalState.deltaText,
            sessionId,
            undefined,
            undefined,
            finalState.thinkingText,
            finalState.thinkingSeconds ?? undefined,
            undefined,
            undefined,
            evt.data,
          )
          break
        }

        // done 事件 → 以服务端权威答案定稿；旧后端缺字段时兼容回退 delta。
        if (evt.event === 'done') {
          const finalState = useChatStore.getState()
          if (evt.data.task_id) {
            const taskId = evt.data.task_id
            useChatStore.setState((state) => ({
              sessions: state.sessions.map((session) => session.id !== sessionId ? session : {
                ...session,
                messages: session.messages.map((message, index) =>
                  index === session.messages.length - 1 && message.role === 'assistant'
                    ? { ...message, taskId } : message),
              }),
            }))
          }
          // 固化执行过程快照（完成态常驻行回看用）；done 前已截取，此处 streamEvents 已被终态清空
          if (snapshot) {
            useChatStore.getState().attachTrace(sessionId, {
              elapsed: evt.data.elapsed,
              streamEvents: snapshot.streamEvents,
              todoItems: snapshot.todoItems,
              nodeLabels: snapshot.nodeLabels,
            })
          }
          const answer = typeof evt.data.answer === 'string'
            ? evt.data.answer
            : finalState.deltaText
          replaceLastAssistant(
            answer || '(空回答)',
            sessionId,
            evt.data.sources,
            evt.data.usage,
            finalState.thinkingText,
            finalState.thinkingSeconds ?? undefined,
            evt.data.trace_id,
            // RAG 拒答语义码/置信度/回复归因（缺省 undefined，不写入消息）
            (evt.data.answer_status || evt.data.confidence != null || evt.data.reply_source)
              ? {
                  answerStatus: evt.data.answer_status,
                  confidence: evt.data.confidence,
                  replySource: evt.data.reply_source,
                }
              : undefined,
            undefined,
            evt.data.sql_results,
          )
          // 持久化由后端 end_turn 统一完成（finally 中 save_turn），
          // 前端不再调 /chat/messages 二次写入 —— 双写会让历史恢复时消息重复、
          // 下一轮注入的上下文也翻倍。
          // 失效会话列表缓存并通知侧栏刷新，让新会话/更新时间立即出现在历史里
          invalidateSessionsCache()
          useChatStore.getState().bumpSessionsVersion()
        }
      }
    } catch (err: any) {
      if (controller.signal.aborted || useChatStore.getState().currentRequestId !== requestId) return
      // X3 语义化：存原始异常对象（streamChat 抛错带 status，ErrorCard 可解析
      // 出 kind + 行动指引）；err.message 作为流中断消息内容的兜底文案
      setError(err)
      // 保留已显示内容，不清空
      const finalState = useChatStore.getState()
      if (finalState.deltaText) {
        replaceLastAssistant(
          finalState.deltaText + `\n\n---\n\n⚠️ **请求中断**: ${err.message || '未知错误'}`,
          sessionId,
        )
      } else {
        replaceLastAssistant(
          `## 请求失败\n\n${err.message || '未知错误'}`,
          sessionId,
        )
      }
    } finally {
      // #7：闭包比对——stop A 后立即发 B 时，A 的 finally 异步到达会清掉
      // B 的 loading / currentRequestId（B 的「停止生成」因此失效）。只有
      // 自己仍是当前请求时才清态。
      if (useChatStore.getState().currentRequestId === requestId) {
        setLoading(false)
        setCurrentRequestId(null)
      }
      if (activeController === controller) {
        activeController = null
        activeSessionId = null
        activeRequestId = null
        activeTerminal = false
      }
    }
  }, [])

  const startStream = useCallback(async (
    question: string,
    sessionId: string,
    modelOverride?: string | null,
  ) => {
    useChatStore.getState().addMessage('user', question, sessionId)
    await runStream(
      question,
      sessionId,
      modelOverride === undefined ? useChatStore.getState().sessionModel : modelOverride,
    )
  }, [runStream])

  /** 重新生成最后一条回答：移除尾部 assistant 消息，用最近一条 user 提问重跑一轮。
   *  加载中 / 尾部不是 assistant 回答 / 找不到提问时静默忽略。 */
  const regenerate = useCallback(async (sessionId: string, modelOverride?: string | null) => {
    const store = useChatStore.getState()
    if (store.isLoading) return
    const session = store.sessions.find((s) => s.id === sessionId)
    if (!session || session.messages.length === 0) return
    if (session.messages[session.messages.length - 1].role !== 'assistant') return

    let question = ''
    for (let i = session.messages.length - 1; i >= 0; i--) {
      if (session.messages[i].role === 'user') {
        question = session.messages[i].content
        break
      }
    }
    if (!question) return

    store.removeLastAssistant(sessionId)
    // 重新生成沿用同一模型：否则「重新生成」会换模型，两次结果不可比（B.9）。
    // AI 助手页的重新生成与首问同源锁域（main）。
    await runStream(question, sessionId, modelOverride === undefined ? store.sessionModel : modelOverride)
  }, [runStream])

  /** 停止生成：断开连接 + 发送中止信号 */
  const stopStream = useCallback(async () => {
    const store = useChatStore.getState()
    const sessionId = store.currentId
    const requestId = store.currentRequestId

    // 停止后页面从流态切回消息正文，先固化已收到的内容和执行过程。
    if (sessionId && requestId && store.isLoading) {
      store.attachTrace(sessionId, {
        elapsed: 0,
        streamEvents: store.streamEvents,
        todoItems: store.todoItems,
        nodeLabels: store.nodeLabels,
      })
      store.replaceLastAssistant(
        interruptedAnswer(store.deltaText),
        sessionId,
        undefined,
        undefined,
        store.thinkingText,
        store.thinkingSeconds ?? undefined,
      )
    }

    // 1) 前端断开 fetch
    cancelActiveStream(false)

    // 2) 通知后端中止
    if (requestId) {
      await abortChat(sessionId, requestId, "agent")
    }
  }, [])

  return { startStream, stopStream, regenerate }
}
