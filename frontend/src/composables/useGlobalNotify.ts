import { ref } from 'vue'
import { API_BASE } from '../api/client'
import { useUnreadStore } from '../stores/unread'

/**
 * 全局消息提醒（跨房间）：登录后建立一条用户级 WS（/ws/notify），
 * 接收 AI 主动消息（私聊主动 / 群导演 / 委派执行）并弹出「微信式」顶部横幅。
 *
 * 与 useWebSocket 的区别：useWebSocket 绑定单个房间（在聊天页才连），
 * 本 composable 是全局单例连接，用户在任何页面/房间都能收到提醒。
 */
export interface AiNotify {
  id: number
  roomId: number
  content: string
  senderName: string
}

const notify = ref<AiNotify | null>(null)

let ws: WebSocket | null = null
let reconnectTimer: number | undefined
let hideTimer: number | undefined
let attempt = 0
let manuallyClosed = true
let seq = 0
// 当前路径判重：正在看的目标房间不弹（聊天页自身会显示该消息）
let currentPath = ''

function scheduleReconnect() {
  if (manuallyClosed || reconnectTimer != null) return
  const delay = Math.min(1000 * 2 ** attempt, 30000)
  attempt += 1
  reconnectTimer = window.setTimeout(() => {
    reconnectTimer = undefined
    connect(authToken)
  }, delay)
}

let authToken = ''

function connect(token: string) {
  authToken = token
  if (!token) return
  if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) return
  if (ws) { ws.close(); ws = null }
  manuallyClosed = false
  const protocol = API_BASE.startsWith('https') ? 'wss:' : 'ws:'
  const host = API_BASE.replace(/^https?:\/\//, '')
  try {
    ws = new WebSocket(`${protocol}//${host}/ws/notify?token=${encodeURIComponent(token)}`)
  } catch {
    scheduleReconnect()
    return
  }
  ws.onopen = () => { attempt = 0 }
  ws.onclose = (e) => {
    // 认证失败：不再重连
    if (e.code === 4001 || e.code === 4002) { manuallyClosed = true; return }
    if (!manuallyClosed) scheduleReconnect()
  }
  ws.onerror = () => { /* onclose 兜底重连 */ }
  ws.onmessage = (ev) => {
    try {
      const d = JSON.parse(ev.data)
      if (d.type !== 'ai_message_notify') return
      // 正在看这个房间：聊天页已经会显示消息，不再弹横幅、不计未读；
      // 同时清掉通知栏里该会话的历史提醒（微信式：看着它就不该再有未读）
      if (currentPath === `/chat/${d.room_id}`) {
        clearRoomNotification(Number(d.room_id))
        return
      }
      // 未读 +1（底部 Tab 光晕 / 列表徽标的数据源）；store 未就绪时静默跳过
      try { useUnreadStore().bump(Number(d.room_id)) } catch { /* ignore */ }
      show({
        id: ++seq,
        roomId: Number(d.room_id),
        content: d.content || '[新消息]',
        senderName: d.sender_name || 'TA',
      })
    } catch { /* ignore */ }
  }
}

/**
 * 清掉 Android 通知栏里该会话的提醒（进会话即已读）。
 * 浏览器 / 非 App 环境下没有原生桥，直接跳过。
 */
function clearRoomNotification(roomId: number) {
  if (!roomId || roomId <= 0) return
  try {
    const bridge = (window as unknown as {
      AndroidUI?: { clearNotify?: (id: number) => void }
    }).AndroidUI
    bridge?.clearNotify?.(roomId)
  } catch { /* ignore */ }
}

function show(n: AiNotify) {
  notify.value = n
  if (hideTimer != null) window.clearTimeout(hideTimer)
  hideTimer = window.setTimeout(() => {
    if (notify.value?.id === n.id) notify.value = null
  }, 6000)
}

function disconnect() {
  manuallyClosed = true
  if (reconnectTimer != null) { window.clearTimeout(reconnectTimer); reconnectTimer = undefined }
  if (hideTimer != null) { window.clearTimeout(hideTimer); hideTimer = undefined }
  if (ws) { ws.close(); ws = null }
  notify.value = null
}

function dismiss() { notify.value = null }

import { useRouter } from 'vue-router'

export function useGlobalNotify() {
  const router = useRouter()

  function setPath(p: string) { currentPath = p }

  function open() {
    const n = notify.value
    notify.value = null
    if (n) router.push(`/chat/${n.roomId}`)
  }

  return { notify, connect, disconnect, dismiss, open, setPath }
}
