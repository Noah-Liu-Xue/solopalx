import { defineStore } from 'pinia'
import { ref } from 'vue'

/**
 * 全局未读数据（纯前端维护，localStorage 持久化）。
 *
 * 数据来源与清除时机：
 * - AI 主动消息（私聊主动 / 群导演 / 委派 / 承诺）经 /ws/notify 推达时 bump 对应房间；
 * - 用户进入聊天页（ChatView.initChat）时 clear 该房间；
 * - 故事页小红点：以「上次查看故事页的时间」为基准，故事最后更新时间晚于它即视为未读，
 *   登录后（App.vue）与回到主界面（BottomTabBar）时节流拉取故事分组比对。
 *
 * 设计基调：未读不是效率工具，而是「她在想你」的温柔提示——
 * 配合 iOSBadge 组件的毛玻璃胶囊 / 小红点 / 呼吸光晕三种形态使用。
 */
const LS_KEY = 'solopalx_unread_v1'

interface PersistShape {
  counts: Record<string, number>
  roomTypes: Record<string, 'private' | 'group'>
  storySeenAt: number
}

function loadPersisted(): PersistShape {
  const fallback: PersistShape = { counts: {}, roomTypes: {}, storySeenAt: Date.now() }
  try {
    const raw = localStorage.getItem(LS_KEY)
    if (!raw) return fallback
    const obj = JSON.parse(raw)
    return {
      counts: obj.counts && typeof obj.counts === 'object' ? obj.counts : {},
      roomTypes: obj.roomTypes && typeof obj.roomTypes === 'object' ? obj.roomTypes : {},
      // 首次使用以当前时间为基准，避免老故事全部被标记为「新」
      storySeenAt: typeof obj.storySeenAt === 'number' ? obj.storySeenAt : Date.now(),
    }
  } catch {
    return fallback
  }
}

export const useUnreadStore = defineStore('unread', () => {
  const init = loadPersisted()
  // roomId → 未读数（对象键为字符串，读写统一走 String(roomId)）
  const counts = ref<Record<string, number>>(init.counts)
  // roomId → 房间类型（供底部 Tab 光晕按「角色 / 群聊」分桶汇总）
  const roomTypes = ref<Record<string, 'private' | 'group'>>(init.roomTypes)
  // 上次查看故事页的时间戳（epoch ms）
  const storySeenAt = ref<number>(init.storySeenAt)
  // 故事页是否有未读更新（Tab 光晕用；卡片红点直接按 isStoryNew 实时判断）
  const storyDirty = ref(false)

  function persist() {
    try {
      localStorage.setItem(
        LS_KEY,
        JSON.stringify({ counts: counts.value, roomTypes: roomTypes.value, storySeenAt: storySeenAt.value }),
      )
    } catch { /* 存储异常忽略（隐私模式等） */ }
  }

  /** 收到某房间的新消息：未读 +1（type 缺省时由 setRoomTypes 兜底补充） */
  function bump(roomId: number, type?: 'private' | 'group') {
    if (!roomId || roomId <= 0) return
    const key = String(roomId)
    counts.value = { ...counts.value, [key]: (counts.value[key] || 0) + 1 }
    if (type) roomTypes.value = { ...roomTypes.value, [key]: type }
    persist()
  }

  /** 读取某房间未读数（列表页徽标用） */
  function count(roomId: number | null | undefined): number {
    if (!roomId) return 0
    return counts.value[String(roomId)] || 0
  }

  /** 进入聊天页：清掉该房间未读 */
  function clear(roomId: number) {
    if (!roomId) return
    const key = String(roomId)
    if (!counts.value[key]) return
    const next = { ...counts.value }
    delete next[key]
    counts.value = next
    persist()
  }

  /** 登出：清空全部未读状态 */
  function reset() {
    counts.value = {}
    roomTypes.value = {}
    storyDirty.value = false
    persist()
  }

  /** 按房间类型汇总未读总数（底部 Tab 光晕用） */
  function totalByType(type: 'private' | 'group'): number {
    let n = 0
    for (const [key, c] of Object.entries(counts.value)) {
      if (roomTypes.value[key] === type) n += c
    }
    return n
  }

  /** 用房间列表补全 roomId → 类型映射（notify 推送只带 room_id，类型靠这里兜底） */
  function setRoomTypes(rooms: { id: number; type: 'private' | 'group' }[]) {
    const next: Record<string, 'private' | 'group'> = { ...roomTypes.value }
    let changed = false
    for (const r of rooms) {
      const key = String(r.id)
      if (r.type && next[key] !== r.type) {
        next[key] = r.type
        changed = true
      }
    }
    if (changed) {
      roomTypes.value = next
      persist()
    }
  }

  /** 某角色故事的最后更新时间是否属于「未读」（故事卡片小红点用） */
  function isStoryNew(lastUpdatedAt: string | null | undefined): boolean {
    if (!lastUpdatedAt) return false
    const t = Date.parse(lastUpdatedAt)
    if (Number.isNaN(t)) return false
    return t > storySeenAt.value
  }

  let markTimer: number | null = null
  /** 用户进入故事页：稍等片刻（让红点的溶解动画被看见）再标记全部已读 */
  function markStoriesSeen(delayMs = 1200) {
    if (markTimer != null) window.clearTimeout(markTimer)
    markTimer = window.setTimeout(() => {
      markTimer = null
      storySeenAt.value = Date.now()
      storyDirty.value = false
      persist()
    }, delayMs)
  }

  let lastStorySync = 0
  /**
   * 拉取故事分组并判断是否有新章节（登录后 / 回到主界面时调用）。
   * 带 60s 节流；fetchGroups 由调用方注入（避免 store 直接依赖 API 层）。
   */
  async function refreshStories(
    fetchGroups: () => Promise<{ lastUpdatedAt: string | null }[]>,
    force = false,
  ) {
    const now = Date.now()
    if (!force && now - lastStorySync < 60_000) return
    lastStorySync = now
    try {
      const groups = await fetchGroups()
      storyDirty.value = groups.some((g) => isStoryNew(g.lastUpdatedAt))
    } catch { /* 静默失败：未读不影响主流程 */ }
  }

  return {
    counts,
    roomTypes,
    storySeenAt,
    storyDirty,
    bump,
    count,
    clear,
    reset,
    totalByType,
    setRoomTypes,
    isStoryNew,
    markStoriesSeen,
    refreshStories,
  }
})
