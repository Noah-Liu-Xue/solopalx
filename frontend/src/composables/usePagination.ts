import { ref, nextTick } from 'vue'
import { chatApi } from '../api/chat'
import type { Message } from '../types'

export function usePagination(roomId: number) {
  const hasMore = ref(false)
  const isLoading = ref(false)
  const loadedIds = ref(new Set<number>())
  const PAGE_SIZE = 25

  async function loadInitial(): Promise<Message[]> {
    loadedIds.value.clear()
    const res = await chatApi.getHistory(roomId, PAGE_SIZE)
    const msgs: Message[] = Array.isArray(res.data) ? res.data : []
    msgs.forEach((m) => { if (m.id) loadedIds.value.add(m.id) })
    hasMore.value = msgs.length >= PAGE_SIZE
    return msgs
  }

  // 与 store 比较器一致：created_at 优先，回退 server_ts（epoch 毫秒）
  function tsOf(m: Message): number {
    if (m.created_at) {
      const t = Date.parse(m.created_at)
      if (!Number.isNaN(t)) return t
    }
    return m.server_ts ?? 0
  }

  async function loadMore(existingMessages: Message[]): Promise<Message[]> {
    if (isLoading.value || !hasMore.value) return []
    isLoading.value = true
    try {
      // 游标必须与排序列一致：取已加载消息中「时间最早」的一条，
      // 用其 created_at（时间游标）+ id（同刻决胜）翻页，避免 id 与时间非同序时窗口错位
      const loaded = existingMessages.filter((m) => m.id && loadedIds.value.has(m.id))
      if (!loaded.length) return []
      const earliest = loaded.reduce((a, b) => (tsOf(a) <= tsOf(b) ? a : b))
      const beforeId = earliest.id
      // 游标时间字段统一来源：created_at 优先，缺失时用 server_ts（epoch 毫秒）反推 ISO，
      // 避免某条消息只有 server_ts 时 before_ts 传空导致游标退化为仅 beforeId（重复/漏消息）
      let beforeTs = earliest.created_at
      if (!beforeTs && earliest.server_ts) {
        beforeTs = new Date(earliest.server_ts).toISOString()
      }
      const res = await chatApi.getHistory(roomId, PAGE_SIZE, beforeId, beforeTs)
      const msgs: Message[] = Array.isArray(res.data) ? res.data : []
      const newMsgs = msgs.filter((m) => m.id && !loadedIds.value.has(m.id))
      newMsgs.forEach((m) => { if (m.id) loadedIds.value.add(m.id) })
      if (msgs.length < PAGE_SIZE) hasMore.value = false
      return newMsgs
    } finally {
      isLoading.value = false
    }
  }

  return { hasMore, isLoading, loadInitial, loadMore }
}
