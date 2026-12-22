/** 只在当前浏览器标签暂存回复操作标识；永不保存回复正文。 */

export interface PendingReplyRecoveryRecord {
  conversationId: string
  idempotencyKey: string
}

type RecoveryStorage = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>

const STORAGE_KEY = 'cs2.pending-agent-reply-recovery.v1'

function browserSessionStorage(): RecoveryStorage | null {
  try {
    return typeof window === 'undefined' ? null : window.sessionStorage
  } catch {
    return null
  }
}

export function readPendingReplyRecoveries(
  storage: RecoveryStorage | null = browserSessionStorage(),
): PendingReplyRecoveryRecord[] {
  if (!storage) return []
  try {
    const raw = storage.getItem(STORAGE_KEY)
    if (!raw) return []
    const parsed: unknown = JSON.parse(raw)
    if (!Array.isArray(parsed)) return []
    const records = new Map<string, PendingReplyRecoveryRecord>()
    for (const value of parsed) {
      if (!value || typeof value !== 'object') continue
      const item = value as Record<string, unknown>
      if (
        typeof item.conversationId === 'string'
        && item.conversationId.length > 0
        && item.conversationId.length <= 128
        && typeof item.idempotencyKey === 'string'
        && item.idempotencyKey.length > 0
        && item.idempotencyKey.length <= 128
      ) {
        records.set(item.conversationId, {
          conversationId: item.conversationId,
          idempotencyKey: item.idempotencyKey,
        })
      }
    }
    return [...records.values()]
  } catch {
    return []
  }
}

export function savePendingReplyRecovery(
  record: PendingReplyRecoveryRecord,
  storage: RecoveryStorage | null = browserSessionStorage(),
): boolean {
  if (!storage) return false
  const records = readPendingReplyRecoveries(storage)
  records.push({
    conversationId: record.conversationId,
    idempotencyKey: record.idempotencyKey,
  })
  const unique = new Map(records.map((item) => [item.conversationId, item]))
  try {
    storage.setItem(STORAGE_KEY, JSON.stringify([...unique.values()]))
    return true
  } catch {
    return false
  }
}

export function clearPendingReplyRecovery(
  conversationId: string,
  storage: RecoveryStorage | null = browserSessionStorage(),
): void {
  if (!storage) return
  const records = readPendingReplyRecoveries(storage)
    .filter((item) => item.conversationId !== conversationId)
  try {
    if (records.length) storage.setItem(STORAGE_KEY, JSON.stringify(records))
    else storage.removeItem(STORAGE_KEY)
  } catch {
    // 失败时保留旧记录；刷新后仍会重新核对，不会据此重发。
  }
}
