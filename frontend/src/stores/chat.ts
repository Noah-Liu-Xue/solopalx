import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import { chatApi } from '../api/chat'
import type { Message } from '../types'

// 未落库（进行中）消息的排序副键基数：数据库自增 id 永远到不了这个量级
const PENDING_BASE = 1e15
const FALLBACK = '嗯…没听清，再说一遍好吗？(歪头)'

export const useChatStore = defineStore('chat', () => {
  const messages = ref<Message[]>([])
  const hasMore = ref(false)
  // 最近被删除/撤回的消息 id → 过期时间，防止迟到的落库回执把已删消息重新 append 回来
  const recentRemoved = ref<Map<number, number>>(new Map())
  // 本地递增序号：作为排序副键兜底（有 server_seq/id 时不用它）
  let seqCounter = 0

  // ---- 「生成完一次性输出」缓冲：token 只进缓冲不渲染，done/error 时整句上屏 ----
  const turnBuffers = new Map<string, string>()            // turnId → 已缓冲的回复文本
  const turnMeta = new Map<string, { server_ts?: number; server_seq?: number }>()
  const completedTurns = new Set<string>()                 // 已上屏的轮次（error 后迟到的 done 忽略）
  const pendingCreated = new Map<string, { id: number; created_at?: string }>() // 先于 done 到达的落库回执
  // 正在进行中的轮次（等待 AI 生成）→ 顶部显示「对方正在输入中...」
  const typingTurns = ref(new Set<string>())
  const isReplying = computed(() => typingTurns.value.size > 0)

  function markTyping(turnId: string | undefined) {
    if (!turnId || typingTurns.value.has(turnId)) return
    const next = new Set(typingTurns.value)
    next.add(turnId)
    typingTurns.value = next
  }

  function unmarkTyping(turnId: string | undefined) {
    if (!turnId || !typingTurns.value.has(turnId)) return
    const next = new Set(typingTurns.value)
    next.delete(turnId)
    typingTurns.value = next
  }

  // 排序主键：绝对时间（历史 created_at > 广播 server_ts > 0）
  function sortTime(m: Message): number {
    if (m.created_at) {
      const t = Date.parse(m.created_at)
      if (!Number.isNaN(t)) return t
    }
    if (m.server_ts) return m.server_ts
    return 0
  }

  // 排序副键：已落库消息用数据库 id（与服务器历史顺序完全一致，同秒多轮也不会错位）；
  // 进行中消息用 PENDING_BASE + 服务器序号，所有端一致
  function secondary(m: Message): number {
    if (m.id) return m.id
    return PENDING_BASE + (m.server_seq ?? m._seq ?? 0)
  }

  function compare(a: Message, b: Message): number {
    const ta = sortTime(a)
    const tb = sortTime(b)
    if (ta !== tb) return ta - tb
    const sa = secondary(a)
    const sb = secondary(b)
    if (sa !== sb) return sa - sb
    // 同一轮（同 server_seq）：user 在前、assistant 在后
    return (a.role === 'user' ? 0 : 1) - (b.role === 'user' ? 0 : 1)
  }

  // 按排序键稳定排序：广播到达顺序不再影响渲染顺序，根治聊天记录乱序
  function resort() {
    messages.value.sort(compare)
  }

  async function loadHistory(roomId: number, limit = 25, beforeId?: number) {
    const res = await chatApi.getHistory(roomId, limit, beforeId)
    return res.data
  }

  function addMessage(msg: Message) {
    msg._seq = seqCounter++
    const last = messages.value[messages.value.length - 1]
    messages.value.push(msg)
    // 绝大多数情况是「尾部追加」——本轮新消息总是最新的，数组本就有序，
    // 此时没必要做 O(n log n) 全量重排（历史很长时每来一条消息都白排一次）。
    // 只有「插入位置在末尾之前」（例如补历史）才回退到全量排序，结果与原来完全一致。
    if (last && compare(last, msg) > 0) resort()
  }

  // 流式 token：只累积到对应轮次的缓冲区，不在界面上出现任何中间态
  function bufferToken(turnId: string, text: string, serverTs?: number, serverSeq?: number) {
    if (!turnId || completedTurns.has(turnId)) return
    markTyping(turnId)
    turnBuffers.set(turnId, (turnBuffers.get(turnId) || '') + text)
    const meta = turnMeta.get(turnId) || {}
    if (serverTs && !meta.server_ts) meta.server_ts = serverTs
    if (serverSeq != null && !meta.server_seq) meta.server_seq = serverSeq
    turnMeta.set(turnId, meta)
  }

  // AI 生成完毕：一次性输出整句话
  function flushTurn(turnId?: string, serverTs?: number, serverSeq?: number, senderName?: string) {
    if (!turnId || completedTurns.has(turnId)) return
    completedTurns.add(turnId)
    unmarkTyping(turnId)
    const meta = turnMeta.get(turnId) || {}
    const text = turnBuffers.get(turnId) || ''
    turnBuffers.delete(turnId)
    const created = pendingCreated.get(turnId)
    pendingCreated.delete(turnId)
    addMessage({
      role: 'assistant',
      content: text || FALLBACK,
      turnId,
      id: created?.id,
      created_at: created?.created_at,
      sender_name: senderName,
      server_ts: meta.server_ts || serverTs,
      server_seq: meta.server_seq ?? serverSeq,
    })
    notifyTurnDone()
  }

  // 出错：中止该轮，整句上屏错误文案（error 之后后端还会发 done，会被 completedTurns 忽略）
  function failTurn(turnId: string | undefined, text: string) {
    if (!turnId || completedTurns.has(turnId)) return
    completedTurns.add(turnId)
    unmarkTyping(turnId)
    turnBuffers.delete(turnId)
    const meta = turnMeta.get(turnId) || {}
    const created = pendingCreated.get(turnId)
    pendingCreated.delete(turnId)
    addMessage({
      role: 'assistant',
      content: text || FALLBACK,
      turnId,
      id: created?.id,
      created_at: created?.created_at,
      server_ts: meta.server_ts,
      server_seq: meta.server_seq,
    })
    notifyTurnDone()
  }

  // 断线：所有未完成轮次直接以失败文案收尾（同样只整句上屏）
  function failAllTurns(text?: string) {
    ;[...turnBuffers.keys()].forEach((tid) => failTurn(tid, text || '呜呜网络好像不太好…'))
  }

  // 落库回执：assistant 回执可能比 done 先到（先缓存）、通常后到（直接补 id）
  function noteCreated(turnId: string, id: number, createdAt?: string) {
    const idx = messages.value.findIndex((m) => m.turnId === turnId && m.role === 'assistant')
    if (idx >= 0 && !messages.value[idx].id) {
      messages.value[idx].id = id
      messages.value[idx].created_at = createdAt
      resort()
    } else if (idx < 0) {
      pendingCreated.set(turnId, { id, created_at: createdAt })
    }
  }

  // 自己消息收到服务器广播：校准时间戳与序号（排序文件用）
  function updateTurnMeta(turnId: string, serverTs?: number, serverSeq?: number) {
    if (!turnId) return
    let changed = false
    messages.value.forEach((m) => {
      if (m.turnId !== turnId) return
      if (serverTs && !m.created_at && m.server_ts !== serverTs) {
        m.server_ts = serverTs
        changed = true
      }
      if (serverSeq != null && !m.id && m.server_seq !== serverSeq) {
        m.server_seq = serverSeq
        changed = true
      }
    })
    const meta = turnMeta.get(turnId) || {}
    if (serverTs) meta.server_ts = serverTs
    if (serverSeq != null) meta.server_seq = serverSeq
    turnMeta.set(turnId, meta)
    if (changed) resort()
  }

  // 按 id 移除消息（撤回/删除双向同步），并记录为"最近删除"防止迟到回执复活
  function removeMessagesByIds(ids: Set<number>) {
    if (!ids.size) return
    messages.value = messages.value.filter((m) => !m.id || !ids.has(m.id))
    const now = Date.now()
    const next = new Map(recentRemoved.value)
    ids.forEach((id) => next.set(id, now + 60_000))
    recentRemoved.value = next
    setTimeout(() => {
      const now2 = Date.now()
      const cleaned = new Map([...recentRemoved.value].filter(([, t]) => t > now2))
      if (cleaned.size !== recentRemoved.value.size) recentRemoved.value = cleaned
    }, 60_000)
  }

  function isRecentlyRemoved(id: number): boolean {
    const t = recentRemoved.value.get(id)
    return !!t && t > Date.now()
  }

  const turnDoneHooks: (() => void)[] = []
  function onTurnDone(fn: () => void) {
    turnDoneHooks.push(fn)
  }
  function notifyTurnDone() {
    turnDoneHooks.forEach((fn) => fn())
  }

  function clearMessages() {
    messages.value = []
    hasMore.value = false
    seqCounter = 0
    turnBuffers.clear()
    turnMeta.clear()
    completedTurns.clear()
    pendingCreated.clear()
    typingTurns.value = new Set()
  }

  return {
    messages,
    hasMore,
    loadHistory,
    addMessage,
    updateTurnMeta,
    resort,
    bufferToken,
    flushTurn,
    failTurn,
    failAllTurns,
    noteCreated,
    removeMessagesByIds,
    isRecentlyRemoved,
    onTurnDone,
    clearMessages,
    markTyping,
    isReplying,
  }
})