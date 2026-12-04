import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { useAuthStore } from '../stores/auth'
import { useChatStore } from '../stores/chat'
import { showConfirm } from './useConfirmDialog'
import { API_BASE } from '../api/client'

export function useWebSocket() {
  const auth = useAuthStore()
  const chat = useChatStore()
  const router = useRouter()
  const connected = ref(false)
  let ws: WebSocket | null = null
  // 未连接时用户发出的消息先入队，连接建立后按顺序补发（断线重连不丢消息）。
  // 队列项记录所在房间：切房间时保留本房间未发出的消息，切回来自动补发，避免"消息消失"
  const pendingQueue: { payload: string; turnId: string; roomId: number; enqueuedAt: number }[] = []
  // 队列消息最长等待时间（毫秒）：超过仍未发出则丢弃并提示，避免长时间连不上时无限积压
  const QUEUE_TTL_MS = 60 * 1000
  // 本端已发出、尚未完成的轮次（turnId）。用于过滤广播回执，避免自己消息被重复渲染
  const outgoingTurns = new Set<string>()
  let currentRoomId: number | null = null
  let manuallyClosed = true
  let reconnectTimer: number | undefined
  let reconnectAttempt = 0
  // 队列过期清理定时器：即使一直没连上，也要定期让超时消息失败提示，避免「正在输入」永久卡死
  let queueTtlTimer: number | undefined

  function connect(roomId: number) {
    // 防御：roomId 必须是有效正整数。路由参数缺失/异常时 Number(undefined)=NaN，
    // 若直接拼 URL 会发出 room_id=NaN 的请求被后端 403 拒绝（日志刷屏 + 连接失败）。
    if (!Number.isInteger(roomId) || roomId <= 0) {
      connected.value = false
      currentRoomId = null
      return
    }
    if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) {
      currentRoomId = roomId
      manuallyClosed = false
      flushQueue()
      return
    }
    if (ws) { ws.close(); ws = null }
    currentRoomId = roomId
    manuallyClosed = false
    // 注意：这里【不要】重置 reconnectAttempt。它是重连退避计数，
    // 若每次 connect() 都清零，scheduleReconnect 算出的延迟恒为 1s，退避形同虚设。
    // 仅在连接成功(onopen)时清零。
    // App 内 location.host 是 127.0.0.1，必须用后端绝对地址，否则 WS 连到本地服务器
    const protocol = API_BASE.startsWith('https') ? 'wss:' : 'ws:'
    const host = API_BASE.replace(/^https?:\/\//, '')
    const url = `${protocol}//${host}/ws/chat?token=${auth.token}&room_id=${roomId}`
    ws = new WebSocket(url)

    ws.onopen = () => {
      connected.value = true
      reconnectAttempt = 0
      flushQueue()
    }
    ws.onclose = (event) => {
      connected.value = false
      // 断线时未完成回复的轮次整句上屏失败文案
      chat.failAllTurns()
      // 4002 = 未配置 API Key（BYOK）：不再重连，弹确认框提示用户去设置
      if (event.code === 4002) {
        manuallyClosed = true
        chat.failAllTurns('未设置 API Key')
        showConfirm({
          title: '尚未设置 API Key',
          message: '你还没有设置 API Key，暂时无法和 AI 对话。\n请先前往「设置 → API Key」粘贴自己的 Key。',
          confirmText: '去设置',
          cancelText: '稍后再说',
          onConfirm: () => router.push('/settings/api-key'),
        })
        return
      }
      // 认证失败(4001)/非房间成员(4003)：重连无意义，停止自动重连（否则每秒空转刷日志）
      if (event.code === 4001 || event.code === 4003) {
        manuallyClosed = true
        return
      }
      if (!manuallyClosed) scheduleReconnect()
    }
    ws.onerror = () => {
      connected.value = false
      chat.failAllTurns()
      // onclose 随后触发并调度重连
    }

    ws.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data)
        // 串台防御：切换房间/重连窗口期可能收到上个房间的广播，
        // 广播事件均带 room_id，与本连接房间不一致时直接丢弃，防止记忆/消息串台
        if (data.room_id != null && data.room_id !== currentRoomId) return
        if (data.type === 'token') {
          // 流式 token 只进缓冲（不渲染中间态），done 时整句上屏
          chat.bufferToken(data.turn_id, data.content, data.server_ts, data.server_seq)
        } else if (data.type === 'done') {
          if (data.turn_id) outgoingTurns.delete(data.turn_id)
          chat.flushTurn(data.turn_id, data.server_ts, data.server_seq, data.sender_name)
        } else if (data.type === 'user_message') {
          if (data.turn_id && outgoingTurns.has(data.turn_id)) {
            // 自己发出的轮次：本地已插入并标记「正在输入」，用服务器时间戳/序号校准排序，不重复插入
            chat.updateTurnMeta(data.turn_id, data.server_ts, data.server_seq)
          } else {
            // 他端发出的轮次：追加消息并进入「对方正在输入中...」等待态
            chat.markTyping(data.turn_id)
            chat.addMessage({
              role: 'user',
              content: data.content,
              image_url: data.image_url || null,
              msg_type: data.msg_type || (data.audio_url ? 'voice' : (data.image_url ? 'image' : 'text')),
              audio_url: data.audio_url || null,
              duration: data.duration || null,
              sender_id: data.sender_id,
              sender_name: data.sender_name,
              turnId: data.turn_id || undefined,
              server_ts: data.server_ts,
              server_seq: data.server_seq,
            })
          }
        } else if (data.type === 'message_created') {
          // 服务器落库回执：本地临时消息补上正式 id；他端/刷新后的端直接追加
          if (data.role === 'assistant') {
            if (data.turn_id) {
              chat.noteCreated(data.turn_id, data.id, data.created_at)
            }
          } else {
            const idx = chat.messages.findIndex((m) => m.turnId === data.turn_id && m.role === 'user')
            if (idx >= 0) {
              if (!chat.messages[idx].id) {
                chat.messages[idx].id = data.id
                chat.messages[idx].created_at = data.created_at
                chat.resort()
              }
              // 语音消息：回填后端 STT 转录文字（本地发出时 content 为空）
              if (!chat.messages[idx].content && data.content) {
                chat.messages[idx].content = data.content
              }
              if (data.msg_type) chat.messages[idx].msg_type = data.msg_type
              if (data.audio_url) chat.messages[idx].audio_url = data.audio_url
              if (data.duration) chat.messages[idx].duration = data.duration
            } else if (!chat.isRecentlyRemoved(data.id) && !chat.messages.some((m) => m.id === data.id)) {
              chat.addMessage({
                id: data.id,
                role: 'user',
                content: data.content,
                image_url: data.image_url || null,
                msg_type: data.msg_type || (data.audio_url ? 'voice' : (data.image_url ? 'image' : 'text')),
                audio_url: data.audio_url || null,
                duration: data.duration || null,
                sender_id: data.sender_id,
                sender_name: data.sender_name,
                created_at: data.created_at,
              })
            }
          }
        } else if (data.type === 'voice_ready') {
          // AI 语音回填：把对应 assistant 消息标记为语音消息（文字气泡切换为语音条）
          const m = chat.messages.find((x) => x.id === data.message_id)
          if (m) {
            m.msg_type = 'voice'
            m.audio_url = data.audio_url
            m.duration = data.duration
          }
        } else if (data.type === 'room_cleared') {
          // 有端清空了本会话的聊天记录：其余端立即清屏（避免看到已删除的内容）
          chat.clearMessages()
        } else if (data.type === 'message_removed') {
          // 某端撤回/删除：房间所有端实时移除（双向同步）
          chat.removeMessagesByIds(new Set<number>(data.message_ids || []))
        } else if (data.type === 'ai_message') {
          // AI 主动消息（私聊主动关怀 / 群内 AI 自聊）：直接整条上屏
          if (!chat.isRecentlyRemoved(data.id) && !chat.messages.some((m) => m.id === data.id)) {
            chat.addMessage({
              id: data.id,
              role: 'assistant',
              content: data.content,
              sender_name: data.sender_name,
              sender_id: data.sender_id,
              created_at: data.created_at,
              is_proactive: data.is_proactive,
            })
          }
        } else if (data.type === 'error') {
          chat.failTurn(data.turn_id, handleApiError(data.error_code, data.content))
        } else if (data.type === 'moderation_blocked') {
          // 合规拦截：必须结束本轮，否则「对方正在输入中」永久卡死、且消息无 id 不可撤回
          if (data.turn_id) outgoingTurns.delete(data.turn_id)
          chat.failTurn(data.turn_id, data.content || '消息包含违规内容，已被拦截')
        }
      } catch {}
    }
  }

  function scheduleReconnect() {
    if (manuallyClosed || currentRoomId == null || reconnectTimer != null) return
    const delay = Math.min(1000 * 2 ** reconnectAttempt, 15000)
    reconnectAttempt += 1
    reconnectTimer = window.setTimeout(() => {
      reconnectTimer = undefined
      if (!manuallyClosed && currentRoomId != null) connect(currentRoomId)
    }, delay)
  }

  // 只补发属于当前房间的消息；不属于当前房间的留在队列，切回该房间时再发。
  // 超过 TTL 仍未发出的消息丢弃并提示（避免无限积压）。
  function flushQueue() {
    if (!currentRoomId || !ws || ws.readyState !== WebSocket.OPEN) return
    const now = Date.now()
    let i = 0
    while (i < pendingQueue.length) {
      const item = pendingQueue[i]
      // 过期消息：直接丢弃，标记该轮失败让 UI 显示失败文案
      if (now - item.enqueuedAt > QUEUE_TTL_MS) {
        pendingQueue.splice(i, 1)
        outgoingTurns.delete(item.turnId)
        chat.failTurn(item.turnId, '消息发送超时，请检查网络后重试')
        continue
      }
      if (item.roomId !== currentRoomId) { i += 1; continue }
      pendingQueue.splice(i, 1)
      try {
        ws.send(item.payload)
      } catch {
        pendingQueue.splice(i, 0, item)
        break
      }
      // 发送成功：不 i++，splice 后下一个元素已占据当前位置
    }
  }

  function ensureQueueTtlTimer() {
    if (queueTtlTimer != null) return
    queueTtlTimer = window.setInterval(() => {
      if (pendingQueue.length === 0) {
        window.clearInterval(queueTtlTimer)
        queueTtlTimer = undefined
        return
      }
      const now = Date.now()
      for (let i = pendingQueue.length - 1; i >= 0; i--) {
        const it = pendingQueue[i]
        if (now - it.enqueuedAt > QUEUE_TTL_MS) {
          pendingQueue.splice(i, 1)
          outgoingTurns.delete(it.turnId)
          chat.failTurn(it.turnId, '消息发送超时，请检查网络后重试')
        }
      }
    }, 5000)
  }

  function send(text: string, imageUrl?: string | null, turnId?: string, audioUrl?: string | null, duration?: number | null) {
    const payload = JSON.stringify({
      type: 'message',
      message: text,
      image_url: imageUrl || null,
      audio_url: audioUrl || null,
      duration: duration || null,
      turn_id: turnId || null,
    })
    const tid = turnId || `t-${Date.now()}-${Math.random().toString(36).slice(2)}`
    // 未连接任何房间时直接放弃，绝不能先 markTyping 再 return（否则「正在输入」永久卡死）
    if (currentRoomId == null) return
    if (turnId) { outgoingTurns.add(tid); chat.markTyping(tid) }
    const item = { payload, turnId: tid, roomId: currentRoomId, enqueuedAt: Date.now() }
    if (ws && ws.readyState === WebSocket.OPEN) {
      try {
        ws.send(payload)
      } catch {
        pendingQueue.push(item)
        ensureQueueTtlTimer()
      }
    } else {
      // ws 未连接：消息先入队，重连后按房间自动补发，界面上的本地消息不会"消失"
      pendingQueue.push(item)
      ensureQueueTtlTimer()
    }
  }

  function disconnect() {
    manuallyClosed = true
    if (reconnectTimer != null) { window.clearTimeout(reconnectTimer); reconnectTimer = undefined }
    if (queueTtlTimer != null) { window.clearInterval(queueTtlTimer); queueTtlTimer = undefined }
    outgoingTurns.clear()
    // 不清空 pendingQueue：切回同一房间时会按 roomId 补发
    if (ws) { ws.close(); ws = null }
    connected.value = false
  }

  // 后端流式失败错误码 → 处理：欠费/失效等需要用户处理的关键错误弹大确认框引导去设置，
  // 其余（限流、网络）保留为聊天气泡文案。返回用于 failTurn 上屏的简短文案。
  function handleApiError(code: string | undefined, fallback: string | undefined): string {
    switch (code) {
      case 'BALANCE_INSUFFICIENT':
        showConfirm({
          title: 'API Key 余额不足',
          message: '你的 API Key 账户余额不足啦，暂时无法继续对话。\n请前往「设置 → API Key」充值或更换一个可用的 Key。',
          confirmText: '去设置',
          cancelText: '稍后再说',
          onConfirm: () => router.push('/settings/api-key'),
        })
        return '你的 API Key 余额不足，请充值后再聊'
      case 'KEY_INVALID':
        showConfirm({
          title: 'API Key 已失效',
          message: '你的 API Key 已失效或过期，暂时无法继续对话。\n请前往「设置 → API Key」重新设置一个有效的 Key。',
          confirmText: '去设置',
          cancelText: '稍后再说',
          onConfirm: () => router.push('/settings/api-key'),
        })
        return '你的 API Key 已失效，请重新设置后再聊'
      case 'KEY_FORBIDDEN':
        showConfirm({
          title: 'API Key 无权限',
          message: '你的 API Key 没有访问权限，请检查服务商控制台后，前往「设置 → API Key」更新。',
          confirmText: '去设置',
          cancelText: '稍后再说',
          onConfirm: () => router.push('/settings/api-key'),
        })
        return '你的 API Key 无访问权限'
      case 'RATE_LIMITED':
        return '请求过于频繁或超出限额，请稍后再试'
      default:
        return fallback || '呜呜网络好像不太好…'
    }
  }

  return { connected, connect, send, disconnect }
}