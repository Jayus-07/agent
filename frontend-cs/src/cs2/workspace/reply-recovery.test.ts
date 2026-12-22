import { describe, expect, it } from 'vitest'

import {
  clearPendingReplyRecovery,
  readPendingReplyRecoveries,
  savePendingReplyRecovery,
} from './reply-recovery'

class MemoryStorage {
  private values = new Map<string, string>()

  getItem(key: string) {
    return this.values.get(key) ?? null
  }

  setItem(key: string, value: string) {
    this.values.set(key, value)
  }

  removeItem(key: string) {
    this.values.delete(key)
  }
}

describe('坐席回复刷新恢复标识', () => {
  it('只保存会话号和操作键，不持久化回复正文；确认后可清除', () => {
    const storage = new MemoryStorage()
    const record = {
      conversationId: 'conversation-synthetic',
      idempotencyKey: 'operation-synthetic',
      content: '不得写入浏览器的合成回复正文',
    }

    expect(savePendingReplyRecovery(record, storage)).toBe(true)
    expect(readPendingReplyRecoveries(storage)).toEqual([{
      conversationId: record.conversationId,
      idempotencyKey: record.idempotencyKey,
    }])
    expect(storage.getItem('cs2.pending-agent-reply-recovery.v1'))
      .not.toContain('不得写入浏览器的合成回复正文')

    clearPendingReplyRecovery(record.conversationId, storage)
    expect(readPendingReplyRecoveries(storage)).toEqual([])
  })
})
