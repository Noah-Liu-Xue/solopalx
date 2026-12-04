<template>
  <div class="chat-layout" :class="{ 'has-bg': hasBg }">
    <!-- 固定背景层：键盘弹出/布局收缩时，背景图不随容器移动 -->
    <div v-if="hasBg && !isAppEnv" class="chat-bg" :class="{ 'bg-ready': bgLoaded }" :style="bgStyle"></div>
    <!-- Main Chat Area -->
    <div class="chat-main">
      <!-- Header -->
      <div class="chat-header">
        <div class="header-left">
          <router-link to="/" class="back-btn"><img class="btn-icon" src="/icons/return.png" alt="返回" /></router-link>
        </div>
        <div class="header-center">
          <span class="header-name">{{ chatStore.isReplying && !isGroup ? '对方正在输入中...' : roomName }}</span>
        </div>
        <div class="header-right">
          <span v-if="isGroup" class="member-count">{{ memberCount }}人</span>
          <router-link
            v-if="!isGroup && currentRoom?.character_id"
            :to="`/characters/${currentRoom.character_id}/edit?fromRoom=${roomId}`"
            class="settings-btn" title="角色设置"><img class="btn-icon" src="/icons/editor.png" alt="设置" /></router-link>
          <router-link v-else-if="!isGroup" to="/settings" class="settings-btn" title="设置"><img class="btn-icon" src="/icons/editor.png" alt="设置" /></router-link>
          <button v-else class="settings-btn" title="群设置" @click="openGroupSettings"><img class="btn-icon" src="/icons/editor.png" alt="设置" /></button>
        </div>
      </div>

      <!-- Messages（上滑即自动加载更早消息，无「加载更多」按钮） -->
      <div class="messages-area" ref="messagesRef" @scroll.passive="onScroll">
        <div
          v-for="(msg, i) in chatStore.messages" :key="msg.id ?? msg.turnId ?? msg._seq ?? i"
          class="message" :class="[msg.role, { selectable: multiSelectMode, selected: isSelected(msg), senderChange: isSenderChange(i) }]"
          @contextmenu.prevent="showContextMenu($event, msg)"
          @click="onMessageClick(msg)"
        >
          <div v-if="multiSelectMode" class="select-box" :class="{ checked: isSelected(msg) }">
            <span v-if="isSelected(msg)">✓</span>
          </div>
          <div class="msg-col">
            <!-- 群聊：名字显示在气泡外、紧贴气泡（微信样式）；自己的在右，AI 的在左；换人发言时加大间距分开 -->
            <span v-if="msg.sender_name && isGroup" class="sender-label" :class="msg.role">{{ msg.sender_name }}</span>
            <!-- 图片消息：不套气泡，直接渲染（圆角，点击全屏预览） -->
            <img
              v-if="isImageMsg(msg)"
              class="msg-image bare"
              :src="resolveAssetUrl('/uploads/' + msg.image_url)"
              alt="图片" loading="lazy" decoding="async" @load="onImageLoad"
            />
            <!-- 语音消息：iMessage 语音条（声波 + 时长 + 播放） -->
            <div v-else-if="isVoiceMsg(msg)" class="bubble voice" :class="msg.role" @click.stop="toggleVoice(msg)">
              <div class="voice-inner">
                <span class="voice-play">
                  <svg v-if="!isPlaying(msg)" viewBox="0 0 24 24" fill="currentColor"><path d="M8 5.14v13.72c0 .8.87 1.3 1.56.9l11-6.86a1.05 1.05 0 0 0 0-1.8l-11-6.86c-.7-.4-1.56.1-1.56.9z"/></svg>
                  <svg v-else viewBox="0 0 24 24" fill="currentColor"><path d="M6 5h4v14H6zM14 5h4v14h-4z"/></svg>
                </span>
                <span class="voice-wave" :class="{ playing: isPlaying(msg) }">
                  <i v-for="n in 24" :key="n" :style="{ animationDelay: (n * 0.05) + 's' }"></i>
                </span>
                <span class="voice-duration">{{ fmtDuration(msg.duration) }}"</span>
              </div>
            </div>
            <!-- 文字消息：毛玻璃气泡（微信式，无尾巴） -->
            <div v-else-if="msg.content" class="bubble" :class="msg.role">
              <span>{{ msg.content }}</span>
            </div>
            <!-- 语音转文字：显示在语音条下方 -->
            <div v-if="isVoiceMsg(msg) && isTranscriptVisible(msg)" class="voice-transcript">{{ msg.content }}</div>
          </div>
        </div>

        <!-- Context Menu（iOS 竖排毛玻璃菜单，锚定在消息上） -->
        <div v-if="ctxMenu.show" class="context-menu" :class="{ 'above': ctxMenu.above }" :style="{ left: ctxMenu.left + 'px', top: ctxMenu.top + 'px' }">
          <div class="ctx-item" @click="forwardSingle(ctxMenu.msg)">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M7 17l9-9" /><path d="M7 8h9v9" /></svg>
            <span>转发</span>
          </div>
          <div class="ctx-item" @click="startMultiSelect(ctxMenu.msg)">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9" /><path d="M8.5 12l2.5 2.5 4.5-4.5" /></svg>
            <span>多选</span>
          </div>
          <div v-if="isVoiceMsg(ctxMenu.msg)" class="ctx-item" @click="toggleTranscript(ctxMenu.msg)">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M21 11.5a8.4 8.4 0 0 1-8.5 8.5 8.6 8.6 0 0 1-3.8-.9L3 21l1.9-5.7A8.4 8.4 0 1 1 21 11.5z" /><path d="M8 12h8M8 15h5" /></svg>
            <span>转文字</span>
          </div>
          <div v-if="ctxMenu.msg?.role === 'user'" class="ctx-item" @click="recallMessage">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M9 14L4 9l5-5" /><path d="M4 9h10a6 6 0 0 1 0 12h-3" /></svg>
            <span>撤回</span>
          </div>
          <div class="ctx-item delete" @click="deleteMessage">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18" /><path d="M8 6V4h8v2" /><path d="M6 6l1 14h10l1-14" /><path d="M10 11v6M14 11v6" /></svg>
            <span>删除</span>
          </div>
        </div>
      </div>

      <!-- Input -->
      <div v-if="!multiSelectMode && !voiceMode" class="input-area">
        <!-- BYOK：未配置 Key 时常驻提示条，禁用输入并引导去设置 -->
        <div v-if="!apiKeyReady" class="key-warning">
          <span class="key-warning-text">您尚未配置 API Key，请先前往设置页面配置</span>
          <button class="key-warning-btn" @click="router.push('/settings/api-key')">去设置</button>
        </div>
        <div v-if="pendingImage" class="pending-image">
          <img :src="pendingImage" alt="待发送图片" />
          <button class="pending-remove" @click="pendingImage = ''">✕</button>
        </div>
        <!-- 左侧 + 按钮（图片） -->
        <label class="plus-btn" :class="{ disabled: !apiKeyReady }" title="发送图片">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M12 5v14M5 12h14" /></svg>
          <input type="file" accept="image/*" @change="handleImageSelect" hidden />
        </label>
        <textarea
          ref="textareaRef"
          v-model="inputText"
          rows="1"
          :placeholder="apiKeyReady ? '输入消息...' : '请先设置 API Key'"
          :disabled="!apiKeyReady"
          @input="adjustInputHeight" @keydown.enter="handleTextareaEnter" @focus="onInputFocus" autofocus
        />
        <!-- 右侧：有内容=蓝色圆形发送箭头；无内容=麦克风（进入语音模式） -->
        <button v-if="canSend" class="send-btn" :disabled="!apiKeyReady" @click="sendMessage">
          <svg viewBox="0 0 24 24" fill="currentColor"><path d="M3.4 20.4l17.4-7.5c.8-.35.8-1.45 0-1.8L3.4 3.6c-.66-.29-1.39.2-1.39.91l.01 4.44c0 .5.37.93.87 1.02L15 12 2.89 14.03c-.5.09-.87.52-.87 1.02l-.01 4.44c0 .71.73 1.2 1.39.91z"/></svg>
        </button>
        <button v-else class="mic-btn" :disabled="!apiKeyReady" @click="enterVoiceMode">
          <svg viewBox="0 0 24 24" fill="currentColor"><path d="M12 14a3 3 0 0 0 3-3V6a3 3 0 0 0-6 0v5a3 3 0 0 0 3 3z"/><path d="M17 11a5 5 0 0 1-10 0H5a7 7 0 0 0 6 6.92V21h2v-3.08A7 7 0 0 0 19 11h-2z"/></svg>
        </button>
      </div>

      <!-- 语音模式：按住说话（上滑取消），松手直接作为语音消息发出 -->
      <div v-else-if="voiceMode" class="voice-mode"
           :class="{ recording, canceling: recordingCancel }"
           @pointerdown="startRecording" @pointermove="onRecordingMove"
           @pointerup="finishRecording" @pointercancel="cancelRecording">
        <span class="voice-mode-text">{{ recordingCancel ? '松开取消' : (recording ? '松开发送 · 上滑取消' : '按住说话') }}</span>
      </div>
    </div>

    <!-- Multi-select Action Bar -->
    <div v-if="multiSelectMode" class="multi-bar">
      <button class="multi-btn" @click="cancelMultiSelect">取消</button>
      <span class="multi-count">已选 {{ selectedIds.size }} 条</span>
      <button class="multi-btn" :disabled="!selectedIds.size" @click="batchRecall">撤回</button>
      <button class="multi-btn danger" :disabled="!selectedIds.size" @click="batchDelete">删除</button>
      <button class="multi-btn" :disabled="!selectedIds.size" @click="openForwardDialog">转发</button>
    </div>

    <!-- Forward Dialog -->
    <div v-if="forwardDialog.show" class="forward-mask" @click.self="cancelForward">
      <div class="forward-dialog">
        <div class="forward-title">转发到哪个会话</div>
        <div class="forward-list">
          <button
            v-for="room in rooms" :key="room.id"
            class="forward-item"
            :class="{ disabled: room.id === roomId }"
            :disabled="room.id === roomId"
            @click="doForward(room.id)"
          >
            {{ room.name || (room.type === 'private' ? userNickname : '群聊') }}
          </button>
        </div>
        <button class="forward-cancel" @click="cancelForward">取消</button>
      </div>
    </div>

    <!-- 群设置：全屏页面，参考编辑角色的页面结构与配色 -->
    <div v-if="groupSettings.show" class="gs-page">
      <div class="gs-header">
        <button class="gs-back" @click="groupSettings.show = false">←</button>
        <span class="gs-title">群设置</span>
        <div style="width:36px"></div>
      </div>
      <div class="gs-container">

        <div class="gs-card">
          <div class="gs-label">群名称</div>
          <div class="gs-row">
            <input v-model="groupNameInput" class="gs-input" placeholder="输入群名称" />
            <button class="gs-btn" :disabled="!groupNameInput.trim()" @click="saveGroupName">保存</button>
          </div>
        </div>

        <div class="gs-card">
          <div class="gs-label">群头像</div>
          <div class="gs-row">
            <div class="gs-avatar" :style="groupAvatarStyle">{{ groupAvatarText }}</div>
            <label class="gs-upload">上传头像
              <input type="file" accept="image/*" hidden @change="onAvatarFile" />
            </label>
            <button v-if="groupAvatarUrl" class="gs-btn ghost" @click="removeGroupAvatar">移除</button>
          </div>
        </div>

        <div class="gs-card">
          <div class="gs-label">聊天背景</div>
          <div class="gs-row">
            <div v-if="groupBgPreview" class="gs-bg-preview" :style="{ backgroundImage: `url('${groupBgPreview}')` }"></div>
            <label class="gs-upload">上传背景
              <input type="file" accept="image/*" hidden @change="onBgFile" />
            </label>
            <button v-if="groupBgPreview" class="gs-btn ghost" @click="removeGroupBg">移除</button>
          </div>
        </div>

        <div class="gs-card">
          <div class="gs-label">群成员 · {{ groupChars.length }} 位 AI 角色</div>
          <div class="gs-members">
            <div v-for="c in groupChars" :key="c.id" class="gs-member">
              <div class="gs-member-avatar" :style="memberAvatarStyle(c)">{{ memberAvatarText(c) }}</div>
              <div class="gs-member-info">
                <div class="gs-member-name">{{ c.name }}</div>
                <div class="gs-member-desc">{{ c.identity || '群聊成员' }}</div>
              </div>
              <button class="gs-btn danger" @click="kickCharacter(c)">移出</button>
            </div>
            <div v-if="!groupChars.length" class="gs-empty">群内还没有角色，从下方拉人进来吧</div>
          </div>
        </div>

        <div class="gs-card">
          <div class="gs-label">拉角色进群 · 勾选后一键加入</div>
          <div class="gs-pool">
            <div
              v-for="c in poolChars" :key="c.id"
              class="gs-pool-item" :class="{ selected: poolSelected.has(c.id) }"
              @click="togglePool(c.id)"
            >
              <div class="gs-member-avatar" :style="memberAvatarStyle(c)">{{ memberAvatarText(c) }}</div>
              <span class="gs-member-name">{{ c.name }}</span>
              <span class="gs-pool-check">{{ poolSelected.has(c.id) ? '✓' : '+' }}</span>
            </div>
            <div v-if="!poolChars.length" class="gs-empty">所有已创建的角色都已在群里了</div>
          </div>
          <button class="gs-btn add" :disabled="!poolSelected.size" @click="addPoolToGroup">
            拉入群（已选 {{ poolSelected.size }}）
          </button>
        </div>

        <div class="gs-card">
          <div class="gs-label">危险操作</div>
          <button class="gs-btn danger" @click="clearGroupChatHistory">清空聊天记录</button>
          <div class="gs-hint">清空后本群所有聊天记录不可恢复，已生成的故事会保留</div>
          <button class="gs-btn danger delete-room" @click="deleteGroupFromSettings">删除群聊</button>
          <div class="gs-hint">删除后群聊、聊天记录与派生记忆将一并清除，不可恢复</div>
        </div>
      </div>
    </div>

    <!-- Toast -->
    <div v-if="toast" class="toast">{{ toast }}</div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted, watch, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '../stores/auth'
import { useChatStore } from '../stores/chat'
import { useRoomsStore } from '../stores/rooms'
import { useWebSocket } from '../composables/useWebSocket'
import { usePagination } from '../composables/usePagination'
import { useToast } from '../composables/useToast'
import { showConfirm } from '../composables/useConfirmDialog'
import { chatApi } from '../api/chat'
import { charactersApi } from '../api/characters'
import { roomsApi } from '../api/rooms'
import { useCharactersStore } from '../stores/characters'
import { useApiKeyStore } from '../stores/apiKey'
import { useUnreadStore } from '../stores/unread'
import { compressImage } from '../utils/imageCompress'
import { resolveAssetUrl, API_BASE } from '../api/client'
import type { Message } from '../types'

const route = useRoute()
const auth = useAuthStore()
const chatStore = useChatStore()
const roomsStore = useRoomsStore()
const charactersStore = useCharactersStore()
const apiKeyStore = useApiKeyStore()
const unreadStore = useUnreadStore()

const roomId = computed(() => Number(route.params.roomId))
const inputText = ref('')
const textareaRef = ref<HTMLTextAreaElement | null>(null)
const messagesRef = ref<HTMLElement | null>(null)
const bgStyle = ref({})
const bgLoaded = ref(false)
// App 内背景图由原生 ImageView 承载（键盘弹出/布局收缩时原生层不参与重排，背景纹丝不动）；
// 浏览器端才用 DOM 背景层。hasNativeBg 让「有背景」状态在两种模式下都成立。
const hasNativeBg = ref(false)
const hasBg = computed(() => Object.keys(bgStyle.value).length > 0 || hasNativeBg.value)
// 是否 App 环境（存在原生桥）：决定背景走原生还是 DOM
const isAppEnv = typeof window !== 'undefined' && !!(window as any).AndroidUI
// App 内气泡的 backdrop-filter 糊不到任何东西（聊天背景是原生 ImageView、WebView 整体透明，
// backdrop 里是空的），只有 GPU 开销、没有视觉效果；再叠加下面「滚动时关模糊、停 200ms 恢复」
// 的开合，几十个气泡会在滚动停止那一瞬同时重建模糊层 → 就是「一卡一卡」。
// 这里打一个 html.app-env 标记，CSS 里对 App 直接关掉 backdrop-filter（纯半透明的观感完全一致）。
if (isAppEnv && typeof document !== 'undefined') document.documentElement.classList.add('app-env')
const pendingImage = ref('') // 待发送图片的本地预览 URL
const pendingImageUrl = ref('') // 待发送图片在后端的相对路径（image_url）
const sendingLock = ref(false) // 连发防抖锁
const { toast, showToast } = useToast()
const router = useRouter()

const ctxMenu = ref({ show: false, top: 0, left: 0, above: false, msg: null as Message | null })

// ---- 语音消息状态 ----
const voiceMode = ref(false)          // 是否处于「按住说话」模式
const recording = ref(false)          // 是否正在录音
const recordingCancel = ref(false)    // 是否上滑到取消区域
let mediaRecorder: MediaRecorder | null = null
let mediaStream: MediaStream | null = null
let audioChunks: Blob[] = []
let recordingDuration = 0
let recordingTimer: number | null = null
let recordStartY = 0
let useNativeRecording = false        // 本次录音走的是原生 MediaRecorder（微信式）还是 WebView getUserMedia
const currentPlayingId = ref<number | null>(null)  // 正在播放的语音消息 id（同时只播一个）
let audioEl: HTMLAudioElement | null = null
const visibleTranscripts = ref(new Set<number>())  // 已展开「转文字」的消息 id

// 消息类型判断：图片=有 image_url；语音=msg_type voice 或有 audio_url
function isImageMsg(msg: Message): boolean {
  return !!msg.image_url
}
function isVoiceMsg(msg: Message | null): boolean {
  return !!(msg && (msg.msg_type === 'voice' || msg.audio_url))
}
// 输入框是否有可发送内容（文字或待发图片）
const canSend = computed(() => !!(inputText.value.trim() || pendingImage.value))
// 语音条是否正在播放
function isPlaying(msg: Message): boolean {
  return currentPlayingId.value === msg.id
}
// 某条语音是否已展开「转文字」
function isTranscriptVisible(msg: Message): boolean {
  return !!msg.id && visibleTranscripts.value.has(msg.id)
}
function fmtDuration(d: number | null | undefined): string {
  const s = Math.max(0, Math.round(d || 0))
  const m = Math.floor(s / 60)
  const sec = s % 60
  return m > 0 ? `${m}:${String(sec).padStart(2, '0')}` : `${s}"`
}

// 多选相关状态
const multiSelectMode = ref(false)
const selectedIds = ref(new Set<number>())
const forwardDialog = ref({ show: false })

const ws = useWebSocket()
let pagination: ReturnType<typeof usePagination> | null = null

const currentRoom = computed(() => roomsStore.rooms.find(r => r.id === roomId.value))
const rooms = computed(() => roomsStore.rooms)
const isGroup = computed(() => currentRoom.value?.type === 'group')
const roomName = computed(() => {
  const r = currentRoom.value
  if (!r) return '聊天'
  // 私聊顶部显示角色名（从 room.character.name 实时取，改名后立即生效），
  // 不再用 room.name（创建时复制的旧名）。群聊显示群名。
  if (r.type === 'private') return r.character?.name || (auth.user?.nickname || '小满')
  return r.name || '群聊'
})
const userNickname = computed(() => auth.user?.nickname || '小满')
// BYOK：当前用户是否已配置 API Key。未配置时禁用输入框并常驻提示，引导去设置。
// 乐观策略：状态尚未拉取完成(loaded=false)时先视为「已就绪」，避免已配 Key 用户
// 进入聊天页时输入框/提示条闪现；拉取完成后按真实状态禁用/提示。
const apiKeyReady = computed(() => (apiKeyStore.loaded ? apiKeyStore.hasKey() : true))
// 群成员数 = 真人成员 + AI 角色成员
const memberCount = computed(() => {
  const r = currentRoom.value
  if (!r) return 0
  return (r.members?.length || 0) + (r.characters?.length || 0)
})

// 切换房间的请求序号：用于丢弃「上一个房间」迟到的历史响应，防止会话串台
let initSeq = 0

async function initChat() {
  const mySeq = ++initSeq
  // 防御：roomId 无效（路由参数缺失/异常 → NaN）时不拉消息、不连 WS，避免 room_id=NaN 请求
  if (!Number.isInteger(roomId.value) || roomId.value <= 0) {
    chatStore.clearMessages()
    ws.disconnect()
    return
  }
  // 切房间时清空多选/转发残留状态，避免高亮与选中态串到新房间
  cancelMultiSelect()
  chatStore.clearMessages()
  // 进入聊天 = 未读已读：立即清掉该房间的未读计数（列表徽标 / Tab 光晕随之消散）
  unreadStore.clear(roomId.value)
  pagination = usePagination(roomId.value)
  // 消息历史与房间背景互不依赖：并行发起，省掉首屏一个串行往返
  const bgPromise = loadRoomBackground()
  const msgs = await pagination.loadInitial()
  // 竞态防御：等待期间若又切了房间（initSeq 变化），丢弃本次结果，避免 A 房间消息画进 B 房间
  if (mySeq !== initSeq) return
  msgs.forEach(m => chatStore.addMessage(m))
  chatStore.hasMore = pagination.hasMore.value

  if (msgs.length === 0) {
    chatStore.addMessage({ role: 'assistant', content: `你好，我是${roomName.value}～今天想聊些什么呢？` })
  }

  await nextTick()
  // 进入聊天 = 定位到最新消息：强制回到底部，并在「落定窗口」内多次兜底滚动。
  // 图片等异步资源加载会改变内容高度，仅滚动一次会被顶离底部
  isNearBottom.value = true
  scrollToBottom()
  settleUntil = Date.now() + 1500
  ;[150, 400, 800, 1500].forEach(t => window.setTimeout(() => {
    if (isNearBottom.value || Date.now() < settleUntil) scrollToBottom()
  }, t))

  // 背景已与历史消息并行加载，这里只等它完成（不等也不会出错）
  await bgPromise

  // Connect WebSocket
  ws.connect(roomId.value)

  // BYOK 预检：未接 API Key 时立即提示（不等发消息时 WS 4002 才报），引导去设置
  checkApiKey()
}

// 设置聊天背景：App 内交给原生 ImageView（键盘弹出不重绘、不动）；
// 浏览器端先预加载，加载完成后才上屏并淡入，避免大图边下载边渲染的卡顿/白屏感
function applyBackground(filename: string) {
  const url = resolveAssetUrl(`/uploads/backgrounds/${filename}`)
  const bridge = (window as any).AndroidUI
  const hasBridge = !!bridge?.setChatBackground
  // 诊断上报：确认原生背景是否被前端调用（服务器 access_log 可查 stage=chatbg）
  try {
    fetch(`${API_BASE}/__appdiag__?stage=chatbg&d=${encodeURIComponent('bridge=' + hasBridge + '|file=' + filename)}`).catch(() => { /* ignore */ })
  } catch { /* ignore */ }
  if (hasBridge) {
    document.documentElement.classList.add('native-chat-bg')
    hasNativeBg.value = true
    bgLoaded.value = true
    try { bridge.setChatBackground(url) } catch { /* ignore */ }
    return
  }
  bgLoaded.value = false
  const img = new Image()
  img.onload = () => {
    bgStyle.value = { backgroundImage: `url('${url}')`, backgroundSize: 'cover', backgroundPosition: 'center' }
    bgLoaded.value = true
  }
  img.onerror = () => { bgLoaded.value = false }
  img.src = url
}

// 清除背景：DOM 层与原生层一起撤（离开聊天页/该房间无背景时调用）
function clearBackground() {
  bgStyle.value = {}
  bgLoaded.value = false
  hasNativeBg.value = false
  document.documentElement.classList.remove('native-chat-bg')
  try { (window as any).AndroidUI?.clearChatBackground?.() } catch { /* ignore */ }
}

// 解析并应用当前房间的聊天背景：房间背景优先，其次绑定角色的背景；都没有则清空背景层。
// 「移除背景」后再调用它才会真正把图撤下来（此前只在有背景时更新，删掉后旧图会一直留着）
async function loadRoomBackground() {
  const r = currentRoom.value
  if (r?.background_image) {
    applyBackground(r.background_image)
    return
  }
  if (r?.character_id) {
    try {
      const res = await charactersApi.get(r.character_id)
      const bg = res.data.background_image
      if (bg) { applyBackground(bg); return }
    } catch {}
  }
  // 该房间没有背景：DOM 层与原生层一起撤下（否则会残留上一间的背景）
  clearBackground()
}
// 进入聊天页时预检 API Key：未配置则弹确认弹窗引导，避免用户聊了才发现没接 Key
async function checkApiKey() {
  await apiKeyStore.fetchStatus()
  if (!apiKeyReady.value) {
    showConfirm({
      title: '尚未设置 API Key',
      message: '你还没有设置 API Key，暂时无法和 AI 对话。\n请先前往「设置 → API Key」粘贴自己的 Key。',
      confirmText: '去设置',
      cancelText: '稍后再说',
      onConfirm: () => router.push('/settings/api-key'),
    })
  }
}

onMounted(async () => {
  await roomsStore.fetchRooms()
  await initChat()
  // 键盘适配：监听可视视口变化（键盘弹出/收起都会触发）
  if (typeof window !== 'undefined' && (window as any).visualViewport) {
    applyChatVH()
    ;(window as any).visualViewport.addEventListener('resize', onVisualViewportResize)
  }
  // 暴露给原生：App 键盘弹出（IME inset 变化）时，原生注入 --kb-height 后调用本函数滚到底
  ;(window as any).__chatScrollBottom = () => { scrollToBottom() }
})

onUnmounted(() => {
  ws.disconnect()
  delete (window as any).__chatScrollBottom
  // 取消挂起的滚动帧，避免离开页面后仍触发滚动
  if (scrollRaf != null) { window.cancelAnimationFrame(scrollRaf); scrollRaf = null }
  // 离开聊天页：撤掉原生背景层（否则会残留到角色/群聊等页面）
  clearBackground()
  // 清理语音：停止录音与播放，释放麦克风/音频资源
  clearRecordingTimer()
  if (mediaRecorder && mediaRecorder.state !== 'inactive') { try { mediaRecorder.stop() } catch { /* ignore */ } }
  stopMediaStream()
  stopVoice()
  if (typeof window !== 'undefined') {
    document.removeEventListener('click', onDocumentClick)
    if ((window as any).visualViewport) {
      ;(window as any).visualViewport.removeEventListener('resize', onVisualViewportResize)
    }
  }
})

watch(roomId, async () => {
  ws.disconnect()
  await initChat()
})

async function handleImageSelect(e: Event) {
  // BYOK：未配置 Key 时禁止上传图片（输入框已禁用，这里再防御一次）
  if (!apiKeyReady.value) return
  const file = (e.target as HTMLInputElement).files?.[0]
  if (!file) return
  // 覆盖前 revoke 旧 blob URL，避免内存泄漏
  if (pendingImage.value) URL.revokeObjectURL(pendingImage.value)
  const localPreview = URL.createObjectURL(file)
  pendingImage.value = localPreview
  try {
    const toUpload = await compressImage(file)
    const res = await chatApi.uploadImage(toUpload)
    pendingImageUrl.value = res.data.image_url
  } catch {
    pendingImage.value = ''
    pendingImageUrl.value = ''
    showToast('图片上传失败')
  }
}

function sendMessage() {
  const text = inputText.value.trim()
  const imageUrl = pendingImageUrl.value || null
  if (!text && !imageUrl) return

  // 连发防抖：上一条发出后 500ms 内不再接受新消息，避免用户瞬间连发触发后端多轮并发（尤其 BYOK 用户消耗自己的 token）
  if (sendingLock.value) return
  sendingLock.value = true
  window.setTimeout(() => { sendingLock.value = false }, 500)

  // 每条消息独立 turnId，后端按 turn_id 路由回复，支持连发
  const turnId = crypto.randomUUID ? crypto.randomUUID() : `t-${Date.now()}-${Math.random().toString(36).slice(2)}`
  // 本地时间戳（epoch 毫秒）作为临时排序键，收到服务器广播（server_ts）后自动校准
  const localTs = Date.now()

  chatStore.addMessage({
    role: 'user',
    content: text,
    image_url: imageUrl,
    sender_id: auth.user?.id,
    sender_name: auth.user?.nickname,
    turnId,
    server_ts: localTs,
  })
  // 不再插入「正在输入…」占位气泡：AI 回复生成完毕后整句上屏（store.flushTurn）
  inputText.value = ''
  pendingImage.value = ''
  pendingImageUrl.value = ''
  nextTick(adjustInputHeight)
  scrollToBottom()

  ws.send(text, imageUrl, turnId)
}

// 上滑即加载：滚到顶部附近自动补更早的消息（没有按钮）。
// 两个保证顺滑的关键：
//  ① 锚定滚动位置——prepend 会把画面往下顶，加载后按「高度差」补偿回去，用户看到的是上面多了一截；
//  ② 内容不足一屏时继续补——否则消息少的时候根本没有滚动空间，想加载都触发不了。
async function loadMoreMessages() {
  if (!pagination) return
  const el = messagesRef.value
  const prevHeight = el?.scrollHeight ?? 0
  const prevTop = el?.scrollTop ?? 0
  const newMsgs = await pagination.loadMore(chatStore.messages)
  if (newMsgs.length) {
    // 一次 unshift 整批：原来 `forEach(m => unshift(m))` 是 25 次逐条前插，
    // 每次都要把整个数组往后挪（O(25n)），长会话里上翻时能明显感到顿挫。
    chatStore.messages.unshift(...newMsgs.reverse())
    chatStore.resort()
    await nextTick()
    if (el) el.scrollTop = el.scrollHeight - prevHeight + prevTop
    if (el && el.scrollHeight <= el.clientHeight + 40 && pagination?.hasMore.value && !pagination.isLoading.value) {
      loadMoreMessages()
    }
  }
}

// 滚动处理器必须**每帧最多跑一次**（原来每个 scroll 事件都读 scrollHeight/clientHeight，
// 那是强制同步布局；滚动一秒能触发几十次「读几何 → 重排 → 再读」，就是「一卡一卡」的主因）。
// 另外去掉了「滚动时关掉 backdrop-filter、停 200ms 再恢复」的开合：
// 那会让几十个气泡在滚动停止的一瞬同时重建模糊层，是另一处明显的掉帧。
let onScrollRaf = 0
function onScroll() {
  if (onScrollRaf) return
  onScrollRaf = window.requestAnimationFrame(() => {
    onScrollRaf = 0
    const el = messagesRef.value
    if (!el) return
    updateNearBottom()   // 读几何只发生在这里，每帧至多一次
    if (el.scrollTop <= 30 && pagination?.hasMore.value && !pagination.isLoading.value) {
      loadMoreMessages()
    }
  })
}

// ===== 移动端键盘适配 =====
// 部分手机浏览器键盘弹出时不会缩小 100vh/100dvh 布局视口（键盘直接盖在页面上），
// 用 visualViewport 的实际高度驱动 .chat-layout 高度，键盘弹出时布局自动收缩到键盘上方。
const isNearBottom = ref(true)

// 进入聊天后的短暂「落定窗口」：窗口期内图片加载导致的高度变化都拉回底部
// （用户此时尚未来得及主动上滑，不视为"正在看历史"）
let settleUntil = 0

// 图片加载完成：内容高度突变会把视口顶离底部，若原本在底部（或仍在落定窗口内）则回到底部
function onImageLoad() {
  if (isNearBottom.value || Date.now() < settleUntil) scrollToBottom()
}

function updateNearBottom() {
  const el = messagesRef.value
  if (!el) return
  isNearBottom.value = el.scrollHeight - el.scrollTop - el.clientHeight < 90
}

// 背景层已改为 fixed 铺满视口（不再依赖高度变量），这里只负责键盘相关的视口适配
function applyChatVH() {
  const vv = (window as any).visualViewport
  if (!vv) return
  // App 内（Android WebView）：键盘高度由原生注入 --kb-height，布局高度走 calc(100dvh - kb)，
  // 不再用 visualViewport 的 --chat-vh（避免与 kb 双重扣除）。
  // 仅浏览器端（无 AndroidUI 桥）用 visualViewport 驱动 --chat-vh。
  const inApp = typeof window !== 'undefined' && !!(window as any).AndroidUI
  if (!inApp) {
    document.documentElement.style.setProperty('--chat-vh', Math.round(vv.height) + 'px')
  }
  // 键盘弹出时浏览器可能自动滚动页面（把输入框滚进可视区），强制归位避免背景跟着动
  if (window.scrollY) window.scrollTo(0, 0)
}

function onVisualViewportResize() {
  applyChatVH()
  // 键盘弹起导致布局收缩后滚到底，保证最新一条消息末尾刚好可见（微信式行为）
  setTimeout(scrollToBottom, 150)
  setTimeout(scrollToBottom, 400)
}

function onInputFocus() {
  // 点击输入框 = 准备打字：键盘弹起后把聊天记录上移到最新消息末尾（不再要求原本在底部）
  setTimeout(scrollToBottom, 300)
  setTimeout(scrollToBottom, 600)
}

// 输入框随内容自动增高（最多 120px，超出内部滚动），不再左右滑动才能看完整内容
function adjustInputHeight() {
  const el = textareaRef.value
  if (!el) return
  el.style.height = 'auto'
  el.style.height = Math.min(el.scrollHeight, 120) + 'px'
}

// 回车发送，Shift+回车换行；中文输入法组词确认（isComposing）时不发送
function handleTextareaEnter(e: KeyboardEvent) {
  if (e.key === 'Enter' && !e.shiftKey && !(e as any).isComposing) {
    e.preventDefault()
    sendMessage()
  }
}

// 群聊：相邻两条消息发送者不同 → 加大间距，让不同角色的聊天记录明显分开
function isSenderChange(i: number) {
  const cur = chatStore.messages[i]
  const prev = chatStore.messages[i - 1]
  if (!cur || !prev) return false
  return cur.sender_name && prev.sender_name && cur.sender_name !== prev.sender_name
}

// 滚动到底：用 rAF 合并同一帧内的多次请求。
// 图片消息批量 onload 时会连续触发十余次，逐次写 scrollTop 会让低端机明显掉帧。
let scrollRaf: number | null = null
function scrollToBottom() {
  nextTick(() => {
    if (scrollRaf != null) return
    scrollRaf = window.requestAnimationFrame(() => {
      scrollRaf = null
      const el = messagesRef.value
      if (el) el.scrollTop = el.scrollHeight
    })
  })
}

// 收到新消息（AI 回复整句上屏 / 群聊 AI 自聊 / 他端消息）时自动下滑，
// 避免输入框挡住最新信息；用户已上滑查看历史时不打扰
watch(() => chatStore.messages.length, () => {
  if (isNearBottom.value) scrollToBottom()
})

// ===== 语音消息：录音 + 播放 + 转文字 =====

function enterVoiceMode() {
  if (!apiKeyReady.value) return
  voiceMode.value = true
}

// 麦克风预授权：App 内先通过原生申请 RECORD_AUDIO，授权后再 getUserMedia。
// 根治「系统授权后 WebView 权限请求已超时取消 → grant 无效 → 仍提示无权限」的时序问题。
function ensureMicPermission(): Promise<boolean> {
  return new Promise((resolve) => {
    const ui = (window as any).AndroidUI
    if (!ui?.requestMicPermission) { resolve(true); return }
    const cbId = '__micCb' + Date.now()
    ;(window as any)[cbId] = (ok: boolean) => { resolve(!!ok); delete (window as any)[cbId] }
    try { ui.requestMicPermission(cbId) } catch { resolve(true) }
    // 兜底超时：用户长时间不响应系统弹窗时不至于永久挂起
    setTimeout(() => { if ((window as any)[cbId]) { delete (window as any)[cbId]; resolve(false) } }, 20000)
  })
}

async function startRecording(e: PointerEvent) {
  if (!apiKeyReady.value || recording.value) return
  e.preventDefault()
  const granted = await ensureMicPermission()
  if (!granted) { showToast('麦克风权限被拒绝，请在系统设置中开启'); return }
  recordStartY = e.clientY
  recordingCancel.value = false
  try { (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId) } catch { /* ignore */ }

  // 优先原生录音（微信式）：绕开 WebView getUserMedia 在该设备上的各种兼容失败
  const ui = (window as any).AndroidUI
  if (ui?.startNativeRecord) {
    let ok = false
    try { ok = !!ui.startNativeRecord() } catch { ok = false }
    if (ok) {
      useNativeRecording = true
      recording.value = true
      recordingDuration = 0
      clearRecordingTimer()
      recordingTimer = window.setInterval(() => { recordingDuration++ }, 1000)
      return
    }
  }

  // 回退：WebView getUserMedia（浏览器端 / 原生录音不可用时）
  const gum = navigator.mediaDevices?.getUserMedia?.bind(navigator.mediaDevices)
  if (!gum) { showToast('当前设备不支持录音'); return }
  try {
    mediaStream = await gum({ audio: true })
    const mime = MediaRecorder.isTypeSupported('audio/webm;codecs=opus') ? 'audio/webm;codecs=opus'
      : (MediaRecorder.isTypeSupported('audio/webm') ? 'audio/webm' : '')
    mediaRecorder = mime ? new MediaRecorder(mediaStream, { mimeType: mime }) : new MediaRecorder(mediaStream)
    audioChunks = []
    mediaRecorder.ondataavailable = (ev) => { if (ev.data.size > 0) audioChunks.push(ev.data) }
    mediaRecorder.start()
    recording.value = true
    recordingDuration = 0
    clearRecordingTimer()
    recordingTimer = window.setInterval(() => { recordingDuration++ }, 1000)
  } catch (err) {
    // 区分失败原因，便于定位：非安全上下文（浏览器 HTTP）Chrome 直接禁录音；NotAllowed=权限被拒
    const e = err as DOMException
    const name = e?.name || 'UnknownError'
    if (!window.isSecureContext) {
      showToast('录音需要在 App 内使用（浏览器 HTTP 环境被禁用）')
    } else if (name === 'NotAllowedError') {
      showToast('麦克风权限被拒绝，请在系统设置中允许')
    } else {
      // 权限已授予但仍失败（NotReadableError=被占用 / NotFoundError / WebView 实现等）：
      // toast 带出具体错误名，并上报服务器 access_log，便于远程定位真实原因
      showToast(`无法访问麦克风（${name}）`)
      try {
        fetch(`${API_BASE}/__appdiag__?stage=micfail&d=${encodeURIComponent(name + '|secure=' + window.isSecureContext + '|md=' + !!navigator.mediaDevices)}`).catch(() => { /* ignore */ })
      } catch { /* ignore */ }
    }
    stopMediaStream()
  }
}

function onRecordingMove(e: PointerEvent) {
  if (!recording.value) return
  recordingCancel.value = (recordStartY - e.clientY) > 60
}

function finishRecording() {
  if (!recording.value) return
  const shouldCancel = recordingCancel.value
  const dur = recordingDuration
  clearRecordingTimer()
  // 原生录音：走原生停止 + 取文件流程
  if (useNativeRecording) { finishNativeRecording(shouldCancel, dur); return }
  if (mediaRecorder && mediaRecorder.state !== 'inactive') {
    mediaRecorder.onstop = () => onRecordingStop(shouldCancel, dur)
    mediaRecorder.stop()
  } else {
    stopMediaStream()
    resetRecordingState()
  }
}

// 原生录音结束：停止并从本地服务取回音频文件，作为语音消息发送
async function finishNativeRecording(shouldCancel: boolean, dur: number) {
  const ui = (window as any).AndroidUI
  useNativeRecording = false
  recordingCancel.value = false
  recording.value = false
  if (shouldCancel) {
    try { ui?.cancelNativeRecord?.() } catch { /* ignore */ }
    return
  }
  try {
    const res = JSON.parse(ui?.stopNativeRecord?.() || '{}')
    if (res?.ok && res.url) {
      const blob = await fetch(location.origin + res.url + '?t=' + Date.now()).then((r) => {
        if (!r.ok) throw new Error('rec fetch ' + r.status)
        return r.blob()
      })
      const file = new File([blob], `voice-${Date.now()}.m4a`, { type: 'audio/mp4' })
      sendVoiceMessage(file, Math.max(1, Math.round((res.durationMs || dur * 1000) / 1000)))
      return
    }
    showToast(dur < 1 ? '说话时间太短' : '录音失败，请重试')
  } catch (err) {
    showToast('录音失败，请重试')
  }
}

function cancelRecording() {
  clearRecordingTimer()
  // 原生录音：取消并丢弃文件
  if (useNativeRecording) {
    useNativeRecording = false
    try { (window as any).AndroidUI?.cancelNativeRecord?.() } catch { /* ignore */ }
    resetRecordingState()
    return
  }
  if (mediaRecorder && mediaRecorder.state !== 'inactive') {
    mediaRecorder.onstop = null
    try { mediaRecorder.stop() } catch { /* ignore */ }
  }
  stopMediaStream()
  resetRecordingState()
}

function onRecordingStop(shouldCancel: boolean, dur: number) {
  const mime = mediaRecorder?.mimeType || 'audio/webm'
  const chunks = audioChunks.slice()
  audioChunks = []
  stopMediaStream()
  resetRecordingState()
  if (shouldCancel || !chunks.length) return
  sendVoiceMessage(new Blob(chunks, { type: mime }), dur)
}

function stopMediaStream() {
  if (mediaStream) { mediaStream.getTracks().forEach(t => t.stop()); mediaStream = null }
}

function resetRecordingState() {
  recording.value = false
  recordingCancel.value = false
  mediaRecorder = null
}

function clearRecordingTimer() {
  if (recordingTimer != null) { clearInterval(recordingTimer); recordingTimer = null }
}

async function sendVoiceMessage(blob: Blob, duration: number) {
  const ext = (blob.type || '').includes('mp4') ? 'm4a' : 'webm'
  const file = new File([blob], `voice-${Date.now()}.${ext}`, { type: blob.type })
  try {
    const res = await chatApi.uploadAudio(file)
    const audioUrl = res.data.audio_url
    const turnId = crypto.randomUUID ? crypto.randomUUID() : `t-${Date.now()}-${Math.random().toString(36).slice(2)}`
    chatStore.addMessage({
      role: 'user', content: '', image_url: null,
      msg_type: 'voice', audio_url: audioUrl, duration,
      sender_id: auth.user?.id, sender_name: auth.user?.nickname,
      turnId, server_ts: Date.now(),
    })
    scrollToBottom()
    voiceMode.value = false
    ws.send('', null, turnId, audioUrl, duration)
  } catch {
    showToast('语音发送失败')
  }
}

function toggleVoice(msg: Message) {
  if (!msg.audio_url || !msg.id) return
  if (currentPlayingId.value === msg.id) { stopVoice(); return }
  playVoice(msg)
}

function playVoice(msg: Message) {
  stopVoice()
  if (!msg.audio_url || !msg.id) return
  try {
    const a = new Audio(resolveAssetUrl('/uploads/' + msg.audio_url))
    audioEl = a
    currentPlayingId.value = msg.id
    a.onended = () => { if (currentPlayingId.value === msg.id) stopVoice() }
    a.onerror = () => { if (currentPlayingId.value === msg.id) stopVoice() }
    a.play().catch(() => showToast('语音加载失败'))
  } catch {
    showToast('语音加载失败')
  }
}

function stopVoice() {
  if (audioEl) { try { audioEl.pause() } catch { /* ignore */ } ; audioEl = null }
  currentPlayingId.value = null
}

function toggleTranscript(msg: Message | null) {
  ctxMenu.value.show = false
  if (!msg?.id) return
  const next = new Set(visibleTranscripts.value)
  if (next.has(msg.id)) next.delete(msg.id)
  else next.add(msg.id)
  visibleTranscripts.value = next
}

function showContextMenu(e: MouseEvent, msg: Message) {
  // user / AI 消息允许暂时没有 id（刚发出、落库回执还在路上）——删除/撤回会等 id 到位再调接口；
  // 只要消息有 turnId 就能定位补 id，允许弹菜单；真正无 id 也无 turnId 的消息（异常）才忽略
  if (!msg.id && !msg.turnId) return
  // 菜单锚定在被点击的消息元素上（相对消息区内容定位），随聊天记录一起滚动
  const el = e.currentTarget as HTMLElement
  const area = messagesRef.value
  const MENU_W = 172 // 竖排菜单宽度
  const itemCount = 3 + (isVoiceMsg(msg) ? 1 : 0) + (msg.role === 'user' ? 1 : 0)
  const MENU_H = itemCount * 42 + 14
  // 垂直定位：优先在消息上方，上方空间不足则向下弹出（iOS 行为）
  const above = el.offsetTop - MENU_H - 8 >= 4
  const top = above ? (el.offsetTop - MENU_H - 8) : (el.offsetTop + el.offsetHeight + 8)
  let left = msg.role === 'user' ? (el.offsetLeft + el.offsetWidth - MENU_W) : el.offsetLeft
  const maxLeft = (area?.clientWidth ?? MENU_W) - MENU_W - 4
  left = Math.max(4, Math.min(left, maxLeft))
  ctxMenu.value = { show: true, top, left, above, msg }
}

function isSelected(msg: Message): boolean {
  return !!msg.id && selectedIds.value.has(msg.id)
}

function onMessageClick(msg: Message) {
  if (!multiSelectMode.value) return
  if (!msg.id) return
  const next = new Set(selectedIds.value)
  if (next.has(msg.id)) next.delete(msg.id)
  else next.add(msg.id)
  selectedIds.value = next
}

function startMultiSelect(msg: Message | null) {
  ctxMenu.value.show = false
  multiSelectMode.value = true
  selectedIds.value = new Set()
  if (msg?.id) selectedIds.value.add(msg.id)
}

function cancelMultiSelect() {
  multiSelectMode.value = false
  selectedIds.value = new Set()
}

function selectedIdList(): number[] {
  return Array.from(selectedIds.value)
}

function removeMessagesByIds(ids: Set<number>) {
  // 统一走 store：记录"最近删除"，防止迟到的落库回执把已删消息重新 append 回来
  chatStore.removeMessagesByIds(ids)
}

// 等待本地临时消息补上服务器 id（message_created 落库回执），最多 timeoutMs 毫秒。
// 刚发出的消息要等后端回执才有 id，期间撤回/删除先等一等，避免"必须刷新才能撤回"
async function waitForMsgId(msg: Message, timeoutMs = 3000): Promise<number | undefined> {
  if (msg.id) return msg.id
  if (!msg.turnId) return undefined
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    await new Promise(r => setTimeout(r, 120))
    const found = chatStore.messages.find(m => m.turnId === msg.turnId && m.role === msg.role)
    if (found?.id) return found.id
  }
  return undefined
}

async function recallMessage() {
  const msg = ctxMenu.value.msg
  ctxMenu.value.show = false
  if (!msg) return
  // 只有自己的 user 消息才能撤回（AI 消息在菜单里已不显示「撤回」）
  if (msg.role !== 'user') return
  const id = await waitForMsgId(msg)
  if (!id) { showToast('消息还在同步中，请稍后重试') ; return }
  try {
    const res = await chatApi.recallMessages(roomId.value, [id])
    // 超时/无权等：后端返回 code=400 + error，提示用户只能删除
    if (res.data.code === 400 || (res.data as any).error) {
      showToast((res.data as any).error || '无法撤回，只能删除')
      return
    }
    // 直接信任后端返回的 message_ids（含连带删除的 AI 回复），避免前端按「下一条」猜测导致前后端不一致
    const ids = res.data.message_ids || [id]
    removeMessagesByIds(new Set<number>(ids))
    // 撤回回填：把被撤回消息的原文放回输入框（图片消息回填图片），便于编辑重发
    const content = res.data.content
    const imageUrl = res.data.image_url
    if (imageUrl) {
      pendingImage.value = resolveAssetUrl('/uploads/' + imageUrl)
      pendingImageUrl.value = imageUrl
      inputText.value = ''
    } else if (content && content !== '（图片）') {
      inputText.value = content
    }
    nextTick(adjustInputHeight)
    showToast(res.data.msg)
  } catch { showToast('撤回失败') }
}

async function deleteMessage() {
  const msg = ctxMenu.value.msg
  ctxMenu.value.show = false
  if (!msg) return
  const id = await waitForMsgId(msg)
  if (!id) { showToast('消息还在同步中，请稍后重试') ; return }
  try {
    const res = await chatApi.deleteMessage(roomId.value, id)
    // 信任后端返回的 message_ids（含连带删除的 AI 回复）
    const ids = res.data.message_ids || [id]
    chatStore.removeMessagesByIds(new Set<number>(ids))
    showToast('已删除')
  } catch { showToast('删除失败') }
}

async function batchRecall() {
  const ids = selectedIdList()
  if (!ids.length) return
  try {
    const res = await chatApi.recallMessages(roomId.value, ids)
    if (res.data.code === 400 || (res.data as any).error) {
      showToast((res.data as any).error || '无法撤回，只能删除')
      return
    }
    // 直接信任后端返回的 message_ids（含连带删除的 AI 回复）
    removeMessagesByIds(new Set<number>(res.data.message_ids || ids))
    // 批量撤回回填：把第一条被撤回消息的原文放回输入框
    const content = res.data.content
    const imageUrl = res.data.image_url
    if (imageUrl) {
      pendingImage.value = resolveAssetUrl('/uploads/' + imageUrl)
      pendingImageUrl.value = imageUrl
      inputText.value = ''
    } else if (content && content !== '（图片）') {
      inputText.value = content
    }
    nextTick(adjustInputHeight)
    cancelMultiSelect()
    showToast(res.data.msg)
  } catch { showToast('撤回失败') }
}

async function batchDelete() {
  const ids = selectedIdList()
  if (!ids.length) return
  try {
    const res = await chatApi.batchDeleteMessages(roomId.value, ids)
    // 信任后端返回的 message_ids（可能因权限过滤掉部分）
    removeMessagesByIds(new Set<number>(res.data.message_ids || ids))
    cancelMultiSelect()
    showToast(res.data.msg)
  } catch { showToast('删除失败') }
}

function openForwardDialog() {
  if (!selectedIds.value.size) return
  forwardDialog.value.show = true
}

// 单条转发：把右键选中的那一条消息作为选中项，复用多选的转发对话框
function forwardSingle(msg: Message | null) {
  ctxMenu.value.show = false
  if (!msg?.id) return
  selectedIds.value = new Set([msg.id])
  multiSelectMode.value = true
  forwardDialog.value.show = true
}

// 群设置页「清空聊天记录」：硬删除、不可恢复，仅房主可见该入口（弹窗在群设置内）
function clearGroupChatHistory() {
  showConfirm({
    title: '清空聊天记录',
    message:
      '将永久删除本群的全部聊天记录（不可恢复），并清空从这些记录里提取的记忆。' +
      '已经生成的故事会保留。确定继续吗？',
    confirmText: '清空',
    cancelText: '取消',
    onConfirm: doClearChatHistory,
  })
}

async function doClearChatHistory() {
  try {
    const res = await chatApi.clearMessages(roomId.value)
    chatStore.clearMessages()
    showToast(res.data?.msg || '已清空聊天记录')
  } catch {
    showToast('清空失败，请稍后再试')
  }
}

// 取消转发：关闭对话框 + 清空选中 + 退出多选模式（避免取消后聊天记录仍高亮）
function cancelForward() {
  forwardDialog.value.show = false
  cancelMultiSelect()
}

async function doForward(targetRoomId: number) {
  forwardDialog.value.show = false
  const ids = selectedIdList()
  if (!ids.length) return
  try {
    const res = await chatApi.forwardMessages(roomId.value, ids, targetRoomId)
    cancelMultiSelect()
    showToast(res.data.msg)
  } catch { showToast('转发失败') }
}

// ===== 群设置 =====
interface GroupChar { id: number; name: string; avatar_url?: string | null; identity?: string }
const groupSettings = ref({ show: false })
const groupNameInput = ref('')
const groupChars = ref<GroupChar[]>([])
const poolSelected = ref(new Set<number>())

// 群内角色列表（来自 roomsStore 最新数据）
const groupCharsFromRoom = computed(() => currentRoom.value?.characters || [])
const groupAvatarUrl = computed(() => currentRoom.value?.avatar_url || '')
const groupBgUrl = computed(() => currentRoom.value?.background_image || '')
const groupAvatarStyle = computed(() =>
  groupAvatarUrl.value ? { backgroundImage: `url('${resolveAssetUrl('/uploads/avatars/' + groupAvatarUrl.value)}')`, backgroundSize: 'cover', backgroundPosition: 'center' } : {}
)
const groupAvatarText = computed(() => (groupAvatarUrl.value ? '' : (currentRoom.value?.name || '群').slice(0, 1)))
const groupBgPreview = computed(() => (groupBgUrl.value ? resolveAssetUrl(`/uploads/backgrounds/${groupBgUrl.value}`) : ''))

// 可拉入的角色池：所有已创建角色中不在群内的
const poolChars = computed(() => {
  const inGroup = new Set(groupCharsFromRoom.value.map((c) => c.id))
  return (charactersStore.characters || []).filter((c) => !inGroup.has(c.id))
})

async function openGroupSettings() {
  groupSettings.value.show = true
  groupNameInput.value = currentRoom.value?.name || ''
  poolSelected.value = new Set()
  if (!charactersStore.characters?.length) {
    try { await charactersStore.fetchCharacters() } catch { showToast('加载角色失败') }
  }
  refreshGroupChars()
}

async function refreshGroupChars() {
  try {
    const res = await roomsApi.listGroupCharacters(roomId.value)
    groupChars.value = Array.isArray(res.data) ? res.data : []
  } catch { showToast('加载群成员失败') }
}

// 刷新 roomsStore 里的当前房间（头像/背景/名称/角色），供弹窗与聊天页即时生效
async function refreshCurrentRoom() {
  try {
    const res = await roomsApi.get(roomId.value)
    if (!res.data) return
    const i = roomsStore.rooms.findIndex((x) => x.id === roomId.value)
    if (i >= 0) roomsStore.rooms[i] = res.data
    else roomsStore.rooms.push(res.data)
    // 背景同步更新（含「移除背景」后的清空/回退到角色背景）
    await loadRoomBackground()
  } catch {}
}

async function saveGroupName() {
  const name = groupNameInput.value.trim()
  if (!name) return
  try {
    await roomsApi.updateProfile(roomId.value, { name })
    await refreshCurrentRoom()
    showToast('群名称已更新')
  } catch { showToast('保存失败') }
}

async function onAvatarFile(e: Event) {
  const file = (e.target as HTMLInputElement).files?.[0]
  if (!file) return
  if (!isSupportedImage(file)) { showToast('仅支持 png/jpg/jpeg/gif/webp/heic 格式的图片'); (e.target as HTMLInputElement).value = ''; return }
  try {
    const toUpload = await compressImage(file)
    await roomsApi.uploadAvatar(roomId.value, toUpload)
    await refreshCurrentRoom()
    showToast('群头像已更新')
  } catch (err) { showToast(uploadErrMsg(err)) }
  ;(e.target as HTMLInputElement).value = ''
}

async function removeGroupAvatar() {
  try {
    await roomsApi.updateProfile(roomId.value, { avatar_url: '' })
    await refreshCurrentRoom()
    showToast('已移除群头像')
  } catch { showToast('操作失败') }
}

async function removeGroupBg() {
  try {
    await roomsApi.updateProfile(roomId.value, { background_image: '' })
    await refreshCurrentRoom()
    showToast('已移除群背景')
  } catch { showToast('操作失败') }
}

async function onBgFile(e: Event) {
  const file = (e.target as HTMLInputElement).files?.[0]
  if (!file) return
  if (!isSupportedImage(file)) { showToast('仅支持 png/jpg/jpeg/gif/webp/heic 格式的图片'); (e.target as HTMLInputElement).value = ''; return }
  try {
    const toUpload = await compressImage(file)
    await roomsApi.uploadBackground(roomId.value, toUpload)
    await refreshCurrentRoom()
    showToast('背景已更新')
  } catch (err) { showToast(uploadErrMsg(err)) }
  ;(e.target as HTMLInputElement).value = ''
}

// 从 axios 上传错误里提取后端返回的具体原因，给用户友好提示（而非笼统的「上传失败」）
function uploadErrMsg(err: unknown): string {
  const detail = (err as any)?.response?.data?.detail
  if (typeof detail === 'string' && detail) return detail
  if (!(err as any)?.response) return '网络连接异常，请检查网络后重试'
  return '上传失败，请重试'
}

function isSupportedImage(file: File): boolean {
  const ext = (file.name.split('.').pop() || '').toLowerCase()
  return ['png', 'jpg', 'jpeg', 'gif', 'webp', 'heic', 'heif'].includes(ext)
}

function togglePool(id: number) {
  const next = new Set(poolSelected.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  poolSelected.value = next
}

async function addPoolToGroup() {
  const ids = [...poolSelected.value]
  if (!ids.length) return
  try {
    await roomsApi.addGroupCharacters(roomId.value, ids)
    poolSelected.value = new Set()
    await refreshGroupChars()
    await refreshCurrentRoom()
    showToast('已拉入群聊')
  } catch { showToast('操作失败') }
}

async function kickCharacter(c: GroupChar) {
  showConfirm({
    title: '移出群聊',
    message: `确定把「${c.name}」移出群聊吗？`,
    confirmText: '移出',
    cancelText: '取消',
    onConfirm: async () => {
      try {
        await roomsApi.removeGroupCharacter(roomId.value, c.id)
        await refreshGroupChars()
        await refreshCurrentRoom()
        showToast('已移出群聊')
      } catch { showToast('操作失败') }
    },
  })
}

// 群设置页删除群聊：硬删除后关闭设置面板并退回群聊列表页
async function deleteGroupFromSettings() {
  const rid = roomId.value
  if (!rid) return
  showConfirm({
    title: '删除群聊',
    message: '确定删除该群聊吗？群聊、聊天记录与派生记忆将一并清除，此操作不可恢复。',
    confirmText: '删除',
    cancelText: '取消',
    onConfirm: async () => {
      try {
        await roomsApi.delete(rid)
        groupSettings.value.show = false
        router.push('/groups')
        showToast('群聊已删除')
      } catch { showToast('删除失败，请重试') }
    },
  })
}

function memberAvatarStyle(c: GroupChar) {
  if (c.avatar_url) return { backgroundImage: `url('${resolveAssetUrl('/uploads/avatars/' + c.avatar_url)}')`, backgroundSize: 'cover', backgroundPosition: 'center' }
  return {}
}

function memberAvatarText(c: GroupChar) {
  return c.avatar_url ? '' : (c.name || '?').slice(0, 1)
}

// Close context menu on click elsewhere（命名函数，onUnmounted 时移除，避免内存泄漏）
function onDocumentClick() { ctxMenu.value.show = false }
if (typeof window !== 'undefined') {
  document.addEventListener('click', onDocumentClick)
}
</script>

<style scoped>
.chat-layout { display: flex; width: 100%; height: 100vh; height: var(--chat-vh, calc(100dvh - var(--kb-height, 0px))); min-height: 0; position: relative; overflow: hidden; /* 微信式键盘避让：App 内键盘高度由原生注入 --kb-height，布局收缩到键盘上方；浏览器端用 visualViewport 驱动的 --chat-vh。header 用 padding-top 避让状态栏 */ }

/* 背景层：相对视口固定铺满 + 独立 GPU 合成层（translateZ）。
   原实现是 absolute + 动态高度（--bg-h），键盘弹出/布局收缩时会随之重绘、裁剪范围变化，观感就是「输入框聚焦时背景图闪」；固定定位 + 合成层后与布局彻底解耦。 */
.chat-bg { position: fixed; top: 0; left: 0; right: 0; bottom: 0; z-index: 0; background-size: cover; background-position: center; opacity: 0; transition: opacity var(--dur-base) var(--ease-ios); transform: translateZ(0); will-change: transform; backface-visibility: hidden; }
/* 预加载完成后再淡入，避免大图边下载边渲染的卡顿感 */
.chat-bg.bg-ready { opacity: 1; }

/* App 内：背景由原生 ImageView 承载 → WebView 与各层背景透明，让下层原生图透出来 */
:global(html.native-chat-bg), :global(html.native-chat-bg body) { background: transparent !important; }
:global(html.native-chat-bg) .chat-main { background-color: transparent !important; }

.chat-main { flex: 1; display: flex; flex-direction: column; min-width: 0; min-height: 0; position: relative; z-index: 1; background-color: var(--color-chat-bg); }
.chat-layout.has-bg .chat-main { background-color: transparent; }
.chat-header { padding: var(--space-4); padding-top: calc(22px + var(--safe-top, 0px)); display: flex; align-items: center; z-index: 5; background-color: var(--color-chat-bar);    backdrop-filter: blur(16px) saturate(1.3); -webkit-backdrop-filter: blur(16px) saturate(1.3); }
.header-left { display: flex; align-items: center; gap: var(--space-2); }
.back-btn { width: 34px; height: 34px; border-radius: 50%; display: flex; align-items: center; justify-content: center; font-size: var(--font-title2); color: var(--color-text); background: transparent; border: none; transition: var(--dur-base); }
.back-btn:hover { transform: translateX(-3px); }
.header-center { flex: 1; text-align: center; }
.header-name { font-size: var(--font-headline); font-weight: bold; cursor: pointer; color: var(--color-text); }
.header-right { display: flex; align-items: center; }
.member-count { font-size: var(--font-footnote); color: var(--color-text-secondary); background: var(--surface-3); padding: 3px var(--space-3); border-radius: 20px; }
.settings-btn { width: 34px; height: 34px; border-radius: 50%; display: flex; align-items: center; justify-content: center; font-size: var(--font-title3); color: var(--color-text-secondary); background: transparent; border: none; transition: var(--dur-base); text-decoration: none; margin-left: var(--space-2); }
.settings-btn:hover { transform: rotate(30deg); }

.messages-area { flex: 1; min-height: 0; padding: var(--space-4) var(--space-4) var(--space-2); overflow-y: auto; display: flex; flex-direction: column; gap: var(--space-3); scrollbar-width: none; position: relative; }
.messages-area::-webkit-scrollbar { display: none; }
/* 注意：这里**不要**再写「滚动时关掉气泡 backdrop-filter」的开合规则（2026-10-06 移除）——
   滚动停止瞬间几十个气泡同时重建模糊层，是肉眼可见的掉帧。

/* 上滑即加载：无需「加载更多」按钮（滚动到顶部附近自动触发，见 onScroll） */

.message { display: flex; max-width: 80%; margin-bottom: var(--space-1); }
/* 换人发言：加大间距，让不同角色的聊天记录明显分开（margin 兜底，兼容 flex gap 不生效的浏览器） */
.message.senderChange { margin-top: var(--space-4); }
.message.user { align-self: flex-end; }
.message.assistant { align-self: flex-start; }
/* 合规系统提示（违规拦截）：居中灰色提示条，无气泡框 */
.message.system { align-self: center; }
.message.system .msg-col { align-items: center; }
.message.system .bubble { background: var(--color-border); border: none; color: var(--color-text-secondary); font-size: var(--font-footnote); padding: var(--space-2) var(--space-4); border-radius: 14px; text-align: center; max-width: 90%; }
/* 名字在气泡外、紧贴气泡（微信样式）：自己的右对齐，AI 的左对齐 */
.msg-col { display: flex; flex-direction: column; max-width: 100%; }
.message.user .msg-col { align-items: flex-end; }
.message.assistant .msg-col { align-items: flex-start; }
/* 气泡毛玻璃：更透但保留磨砂质感（2026-10-06 调）
   做法：底色 alpha 下调 + blur 半径上调（14→18px）做补偿——单纯降 alpha 会变成"纯半透明"，
   把模糊和饱和度一起抬上去才有磨砂的"奶感"；再补一圈内描边（inset hairline）保住玻璃边缘，
   这样即使背景图很花，气泡边界和文字对比度也不会糊掉。
   ⚠️ App 内聊天背景是原生 ImageView、WebView 整体透明，backdrop-filter 的 backdrop 是空的
   → 那种情况下只有半透明、没有真模糊；真模糊只在浏览器/preview（背景是 CSS 层时）可见。 */
/* 2026-10-06：**毛玻璃模糊已整体移除**（用户要求对照测试是否由它引起的卡顿）。
   气泡现在只剩「半透明底色 + 内描边」，没有 backdrop-filter。
   若确认卡顿与此无关，恢复时把下面一行加回 .bubble 即可：
   backdrop-filter: blur(18px) saturate(1.6); -webkit-backdrop-filter: blur(18px) saturate(1.6);
   （App 内本来就没有真模糊——背景是原生 ImageView，backdrop 是空的。） */
.bubble { position: relative; --bubble-hairline: rgba(255, 255, 255, 0.5); padding: var(--space-3) var(--space-4); border-radius: 20px; font-size: var(--font-subhead); line-height: 1.5; word-break: break-word; box-shadow: 0 1px 2px rgba(0,0,0,0.05), inset 0 0 0 0.5px var(--bubble-hairline); -webkit-user-select: none; user-select: none; -webkit-touch-callout: none; }
/* 毛玻璃气泡（微信式，无尾巴）：user=半透明绿，assistant=半透明浅灰
   2026-10-06：应需求回调透明度——比最初(0.78/0.66)透、比上一版(0.50/0.38)实，兼顾可读性 */
.bubble.user { background: rgba(149, 236, 105, 0.66); color: #17200f; border: none; }
.bubble.assistant { background: rgba(229, 229, 234, 0.55); color: #111; border: none; }
/* App 内：backdrop-filter 糊不到原生背景，纯开销 + 滚动开关会造成「一卡一卡」→ 整体关掉。
   只关模糊、不动半透明底色，观感与之前完全一致；CPU/GPU 明显更省，滚动也顺了。 */
:global(html.app-env) .bubble,
:global(html.app-env) .chat-header,
:global(html.app-env) .input-area,
:global(html.app-env) .voice-mode,
:global(html.app-env) .plus-btn,
:global(html.app-env) .input-area textarea,
:global(html.app-env) .voice-transcript { backdrop-filter: none !important; -webkit-backdrop-filter: none !important; }
.sender-label { font-size: var(--font-tag); color: var(--color-text-muted); margin-bottom: var(--space-1); padding: 0 var(--space-1); max-width: 100%; }
/* 图片消息：不套气泡，直接渲染 */
.msg-image { display: block; max-width: 240px; max-height: 320px; border-radius: 12px; margin-bottom: var(--space-2); object-fit: contain; }
.msg-image.bare { margin-bottom: 0; border-radius: 14px; box-shadow: 0 2px 8px rgba(0,0,0,0.14); }

/* 语音条：复用毛玻璃气泡外观，内为 播放按钮 + 声波 + 时长 */
.bubble.voice { padding: var(--space-3) var(--space-4); min-width: 132px; cursor: pointer; }
.bubble.voice.user { color: #17200f; }
.bubble.voice.assistant { color: #111; }
.voice-inner { display: flex; align-items: center; gap: var(--space-2); }
.voice-play { width: 26px; height: 26px; border-radius: 50%; display: flex; align-items: center; justify-content: center; flex-shrink: 0; background: rgba(255,255,255,0.22); }
.voice-play svg { width: 14px; height: 14px; }
.bubble.voice.assistant .voice-play { background: rgba(0,0,0,0.08); }
.voice-wave { display: flex; align-items: center; gap: 2px; height: 26px; flex: 1; }
.voice-wave i { width: 2px; height: 6px; background: currentColor; border-radius: 1px; opacity: 0.7; }
.voice-wave.playing i { animation: wave-bounce 0.9s ease-in-out infinite; }
@keyframes wave-bounce { 0%,100% { height: 5px; } 50% { height: 22px; } }
.voice-duration { font-size: var(--font-caption); opacity: 0.8; flex-shrink: 0; }
.voice-transcript { margin-top: var(--space-2); padding: var(--space-2) var(--space-3); border-radius: 12px; font-size: var(--font-footnote); line-height: 1.5; color: var(--color-text); background: var(--color-glass-strong); backdrop-filter: blur(12px); -webkit-backdrop-filter: blur(12px); border: 1px solid var(--color-border); max-width: 260px; }

/* 深色模式：气泡底色反色 */
:global(html[data-theme="dark"]) .bubble { --bubble-hairline: rgba(255, 255, 255, 0.16); }
:global(html[data-theme="dark"]) .bubble.assistant { background: rgba(58, 58, 62, 0.62); color: #f2f2f4; }
:global(html[data-theme="dark"]) .bubble.user { background: rgba(38, 166, 91, 0.58); color: #f2f2f4; }
:global(html[data-theme="dark"]) .bubble.voice.assistant { color: #f2f2f4; }
:global(html[data-theme="dark"]) .bubble.voice.assistant .voice-play { background: rgba(255,255,255,0.12); }
:global(html[data-theme="dark"]) .bubble.voice.user { color: #f2f2f4; }
:global(html[data-theme="dark"]) .bubble.voice.user .voice-play { background: rgba(255,255,255,0.14); }

.input-area { display: flex; align-items: flex-end; flex-wrap: wrap; padding: var(--space-3) var(--space-4) var(--space-4); gap: var(--space-3); z-index: 5; position: relative; background-color: var(--color-chat-bar); backdrop-filter: blur(16px) saturate(1.3); -webkit-backdrop-filter: blur(16px) saturate(1.3); flex-shrink: 0; }
.pending-image { position: absolute; left: 14px; bottom: 66px; z-index: 6; }
.pending-image img { width: 80px; height: 80px; object-fit: cover; border-radius: 10px; border: 1px solid var(--line); }
.pending-remove { position: absolute; top: -8px; right: -8px; width: 22px; height: 22px; border-radius: 50%; background: rgba(0,0,0,0.65); color: #fff; font-size: var(--font-caption); line-height: 1; }
.plus-btn { display: flex; align-items: center; justify-content: center; width: 42px; height: 42px; border-radius: 50%; background: var(--color-glass); backdrop-filter: blur(8px); border: 1px solid var(--line-soft); cursor: pointer; flex-shrink: 0; transition: background var(--dur-fast); color: var(--color-text-secondary); }
.plus-btn svg { width: 22px; height: 22px; }
.plus-btn:hover { background: var(--color-glass-strong); }
.plus-btn.disabled { opacity: 0.4; cursor: not-allowed; }
.plus-btn.disabled:hover { background: var(--color-glass); }
.btn-icon { width: 22px; height: 22px; object-fit: contain; display: block; }
.input-area textarea { flex: 1; padding: var(--space-3) var(--space-4); border: 1px solid var(--color-green); border-radius: 25px; font-size: var(--font-body); background: var(--color-glass); backdrop-filter: blur(8px); transition: background var(--dur-fast), border-color var(--dur-fast), box-shadow var(--dur-fast); resize: none; line-height: 1.5; max-height: 120px; overflow-y: auto; scrollbar-width: none; min-width: 0; color: var(--color-text); }
.input-area textarea::-webkit-scrollbar { display: none; }
.input-area textarea:focus { background: var(--color-glass-strong); border-color: var(--color-green); box-shadow: 0 0 0 3px rgba(7, 193, 96, 0.14); }
/* 发送按钮：绿色圆形箭头，绿底不变，箭头颜色随外观设置联动（浅色=白、深色=黑） */
.send-btn { display: flex; align-items: center; justify-content: center; width: 42px; height: 42px; border-radius: 50%; background: rgba(149, 236, 105, 0.9); color: #fff; border: none; flex-shrink: 0; cursor: pointer; box-shadow: 0 3px 10px rgba(105, 190, 60, 0.3); transition: transform var(--dur-fast), filter var(--dur-fast); }
.send-btn svg { width: 20px; height: 20px; fill: currentColor; }
/* 深色模式（含跟随系统解析出的深色）：箭头改黑色，绿底不变 */
:global(html[data-theme="dark"]) .send-btn { color: #17200f; }
.send-btn:hover { filter: brightness(1.05); }
.send-btn:active { transform: scale(0.92); }
.send-btn:disabled { opacity: 0.4; cursor: not-allowed; box-shadow: none; }
/* 麦克风按钮：无文字时右侧圆形按钮，点击进入语音模式 */
.mic-btn { display: flex; align-items: center; justify-content: center; width: 42px; height: 42px; border-radius: 50%; background: var(--color-glass); border: 1px solid var(--line-soft); color: var(--color-text-secondary); cursor: pointer; flex-shrink: 0; transition: background var(--dur-fast); }
.mic-btn svg { width: 22px; height: 22px; }
.mic-btn:hover { background: var(--color-glass-strong); }
.mic-btn:disabled { opacity: 0.4; cursor: not-allowed; }
.key-warning { flex-basis: 100%; display: flex; align-items: center; justify-content: space-between; gap: var(--space-3); padding: var(--space-2) var(--space-4); border-radius: 12px; background: var(--color-primary-soft); border: 1px solid var(--line-soft); }
.key-warning-text { font-size: var(--font-footnote); color: var(--text-soft); line-height: 1.5; }
.key-warning-btn { flex-shrink: 0; padding: var(--space-2) var(--space-4) !important; border-radius: 18px !important; background: var(--color-primary) !important; color: #fff !important; border: none !important; font-size: var(--font-footnote) !important; font-weight: 600 !important; }
.key-warning-btn:hover { background: var(--color-primary-strong) !important; }
.input-area textarea:disabled { opacity: 0.5; cursor: not-allowed; }

/* 语音模式：按住说话（上滑取消），松手直接发送语音 */
.voice-mode { display: flex; align-items: center; justify-content: center; padding: var(--space-3) var(--space-4) calc(14px + var(--safe-bottom, 0px)); background-color: var(--color-chat-bar); backdrop-filter: blur(16px); -webkit-backdrop-filter: blur(16px); border-top: 1px solid var(--color-border); z-index: 5; position: relative; flex-shrink: 0; cursor: pointer; user-select: none; -webkit-user-select: none; touch-action: none; }
.voice-mode-text { font-size: var(--font-subhead); color: var(--color-text); padding: var(--space-3) 0; transition: color var(--dur-fast); }
.voice-mode.recording { background-color: rgba(10,132,255,0.08); }
.voice-mode.recording .voice-mode-text { color: #0a84ff; }
.voice-mode.canceling { background-color: rgba(255,59,48,0.1); }
.voice-mode.canceling .voice-mode-text { color: #ff3b30; }

.context-menu { position: absolute; display: flex; flex-direction: column; background: var(--color-glass-strong); backdrop-filter: blur(20px) saturate(1.6); -webkit-backdrop-filter: blur(20px) saturate(1.6); border: 0.5px solid var(--color-border); border-radius: 14px; z-index: 30; padding: var(--space-2); box-shadow: 0 10px 30px rgba(0,0,0,0.18); transform-origin: center bottom; animation: menu-pop var(--dur-fast) var(--ease-spring); }
.context-menu.above { transform-origin: center top; }
@keyframes menu-pop { from { opacity: 0; transform: scale(0.85); } to { opacity: 1; transform: scale(1); } }
.ctx-item { display: flex; align-items: center; gap: var(--space-3); padding: var(--space-3) var(--space-4) var(--space-3) var(--space-3); cursor: pointer; font-size: var(--font-subhead); color: var(--color-text); border-radius: 10px; transition: background var(--dur-fast); white-space: nowrap; }
.ctx-item svg { width: 18px; height: 18px; color: var(--color-text-secondary); flex-shrink: 0; }
.ctx-item.delete { color: #ff3b30; }
.ctx-item.delete svg { color: #ff3b30; }
.ctx-item:hover { background: var(--surface-2); }
.ctx-item:active { background: var(--surface-3); }

.message.selectable { cursor: pointer; }
.select-box { width: 20px; height: 20px; border-radius: 50%; border: 2px solid var(--line); flex-shrink: 0; align-self: center; display: flex; align-items: center; justify-content: center; color: #fff; font-size: var(--font-caption); margin: 0 var(--space-2); background: transparent; transition: background var(--dur-fast), border-color var(--dur-fast); }
.select-box.checked { background: var(--color-primary); border-color: var(--color-primary); }
.message.selected .bubble { outline: 2px solid var(--color-primary); outline-offset: 1px; }

.multi-bar { position: absolute; bottom: 0; left: 0; right: 0; background: var(--color-glass-strong); backdrop-filter: blur(10px); border-top: 1px solid var(--color-border); padding: var(--space-3) var(--space-4); display: flex; align-items: center; gap: var(--space-3); z-index: 20; }
.multi-count { flex: 1; font-size: var(--font-footnote); color: var(--color-text-secondary); }
.multi-btn { padding: var(--space-2) var(--space-4); border-radius: 18px; border: 1px solid var(--color-border); background: var(--color-card); font-size: var(--font-subhead); color: var(--color-text); cursor: pointer; transition: var(--dur-fast); }
.multi-btn:hover { background: var(--surface-3); }
.multi-btn.danger { color: var(--color-danger); }
.multi-btn:disabled { opacity: 0.4; cursor: not-allowed; }

.forward-mask { position: fixed; inset: 0; background: rgba(0,0,0,0.4); z-index: 1000; display: flex; align-items: center; justify-content: center; }
.forward-dialog { width: 320px; max-height: 60vh; background: var(--surface); border-radius: var(--radius-md); padding: var(--space-5); display: flex; flex-direction: column; gap: var(--space-4); box-shadow: var(--shadow-pop); }
.forward-title { font-size: var(--font-body); font-weight: 600; color: var(--text-strong); }
.forward-list { display: flex; flex-direction: column; gap: var(--space-2); overflow-y: auto; }
.forward-item { padding: var(--space-3) var(--space-4); border-radius: 10px; border: 1px solid var(--color-border); background: var(--surface-2); text-align: left; font-size: var(--font-subhead); color: var(--color-text); cursor: pointer; transition: var(--dur-fast); }
.forward-item:hover { background: var(--surface-3); }
.forward-item.disabled { opacity: 0.4; cursor: not-allowed; }
.forward-cancel { padding: var(--space-3); border-radius: 10px; border: none; background: var(--surface-3); font-size: var(--font-subhead); color: var(--color-text-secondary); cursor: pointer; }

.toast { position: fixed; top: calc(70px + var(--safe-top, 0px)); left: 50%; transform: translateX(-50%); background: rgba(0,0,0,0.75); color: #fff; padding: var(--space-2) var(--space-5); border-radius: 20px; font-size: var(--font-subhead); z-index: 1100; }

/* ===== 群设置（参考编辑角色页面的 UI 与配色） ===== */
.gs-page { position: fixed; inset: 0; background: var(--color-bg); z-index: 1000; overflow-y: auto; -webkit-overflow-scrolling: touch; }
.gs-header { position: sticky; top: 0; z-index: 2; display: flex; align-items: center; gap: var(--space-3); padding: var(--space-4) var(--space-5); padding-top: calc(14px + var(--safe-top, 0px)); background: var(--color-glass-strong); backdrop-filter: blur(18px) saturate(1.4); -webkit-backdrop-filter: blur(18px) saturate(1.4); border-bottom: 1px solid var(--color-border); }
.gs-back { width: 36px; height: 36px; border-radius: 50%; background: var(--color-card); font-size: var(--font-title3); color: var(--color-text); border: 1px solid var(--color-border); cursor: pointer; }
.gs-back:hover { background: var(--surface-3); }
.gs-title { flex: 1; text-align: center; font-size: var(--font-title3); font-weight: 600; color: var(--color-text); }
.gs-container { width: 100%; max-width: 520px; margin: 0 auto; padding: var(--space-4); padding-bottom: 96px; display: flex; flex-direction: column; gap: var(--space-4); position: relative; z-index: 1; }
.gs-card { background: var(--color-glass); backdrop-filter: blur(16px) saturate(1.4); -webkit-backdrop-filter: blur(16px) saturate(1.4); border: 1px solid var(--color-border); border-radius: var(--radius-lg); padding: var(--space-5); box-shadow: var(--glass-highlight), var(--shadow-card); display: flex; flex-direction: column; gap: var(--space-3); }
.gs-label { font-size: var(--font-footnote); color: var(--color-text-secondary); font-weight: 500; }
.gs-row { display: flex; align-items: center; gap: var(--space-3); }
.gs-input { flex: 1; padding: var(--space-3) var(--space-4); border: 1px solid var(--color-border); border-radius: var(--radius-md); font-size: var(--font-subhead); background: var(--surface); color: var(--color-text); outline: none; transition: var(--dur-fast); }
.gs-input:focus { border-color: var(--color-primary); }
.gs-btn { padding: var(--space-2) var(--space-4); border-radius: var(--radius-md); border: none; background: var(--color-primary-btn); color: #fff; font-size: var(--font-footnote); cursor: pointer; white-space: nowrap; font-weight: 600; box-shadow: 0 4px 12px rgba(244, 88, 106, 0.22); transition: filter var(--dur-fast); }
.gs-btn:hover { filter: brightness(1.05); }
.gs-btn:disabled { opacity: 0.45; cursor: not-allowed; box-shadow: none; }
.gs-btn.ghost { background: var(--surface-3); color: var(--color-text-secondary); box-shadow: none; }
.gs-btn.danger { background: var(--color-danger-soft); color: var(--color-danger); box-shadow: none; }
.gs-btn.danger.delete-room { margin-top: var(--space-1); background: var(--color-danger); color: #fff; }
.gs-btn.add { align-self: stretch; margin-top: var(--space-1); }
.gs-upload { padding: var(--space-2) var(--space-4); border-radius: var(--radius-md); background: var(--surface-3); color: var(--color-text-secondary); font-size: var(--font-footnote); cursor: pointer; white-space: nowrap; }
.gs-avatar { width: 64px; height: 64px; border-radius: var(--radius-md); background: var(--surface-3); display: flex; align-items: center; justify-content: center; font-size: var(--font-title2); color: var(--color-text-muted); overflow: hidden; flex-shrink: 0; }
.gs-bg-preview { width: 88px; height: 64px; border-radius: var(--radius-md); background-size: cover; background-position: center; border: 1px solid var(--color-border); flex-shrink: 0; }
.gs-members { display: flex; flex-direction: column; gap: var(--space-1); max-height: 220px; overflow-y: auto; padding-right: 2px; }
.gs-member { display: flex; align-items: center; gap: var(--space-3); padding: var(--space-3); border-radius: var(--radius-md); }
.gs-member:hover { background: var(--surface-2); }
.gs-member-avatar { width: 44px; height: 44px; border-radius: var(--radius-md); background: var(--surface-3); display: flex; align-items: center; justify-content: center; font-size: var(--font-body); color: var(--color-text-muted); overflow: hidden; flex-shrink: 0; }
.gs-member-info { flex: 1; min-width: 0; display: flex; flex-direction: column; }
.gs-member-name { font-size: var(--font-subhead); font-weight: 600; color: var(--color-text); }
.gs-member-desc { font-size: var(--font-tag); color: var(--color-text-secondary); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.gs-pool { display: grid; grid-template-columns: 1fr 1fr; gap: var(--space-2); max-height: 240px; overflow-y: auto; padding-right: 2px; }
.gs-pool-item { display: flex; align-items: center; gap: var(--space-2); padding: var(--space-3); border-radius: var(--radius-md); border: 1.5px solid var(--color-border); background: var(--surface); cursor: pointer; transition: var(--dur-fast); }
.gs-pool-item:hover { border-color: var(--color-primary); }
.gs-pool-item.selected { border-color: var(--color-primary); background: var(--surface-3); }
.gs-pool-item .gs-member-name { font-size: var(--font-footnote); }
.gs-pool-check { width: 18px; height: 18px; border-radius: 50%; border: 1.5px solid var(--line); display: flex; align-items: center; justify-content: center; font-size: var(--font-tag); color: #fff; flex-shrink: 0; transition: background var(--dur-fast), border-color var(--dur-fast); }
.gs-pool-item.selected .gs-pool-check { background: var(--color-primary); border-color: var(--color-primary); }
.gs-empty { font-size: var(--font-caption); color: var(--color-text-secondary); padding: var(--space-3) var(--space-1); grid-column: 1 / -1; }
.gs-hint { font-size: var(--font-tag); color: var(--color-text-muted); line-height: 1.5; }

@media (max-width: 768px) {
  .chat-header { padding: var(--space-2) var(--space-3); }
  .back-btn, .expand-btn, .settings-btn { width: 32px; height: 32px; font-size: var(--font-headline); }
  .header-name { font-size: var(--font-body); }
  .member-count { display: none; }

  .messages-area { padding: var(--space-3); gap: var(--space-3); }
  .message { max-width: 86%; }
  .bubble { padding: var(--space-2) var(--space-4); font-size: var(--font-subhead); }
  /* 图片消息按屏幕比例限制，避免大图霸屏 */
  .msg-image { max-width: min(240px, 62vw); max-height: 40vh; }

  .input-area { padding: var(--space-2) var(--space-3); padding-bottom: calc(10px + var(--safe-bottom, 0px)); gap: var(--space-2); }
  .plus-btn, .send-btn, .mic-btn { width: 40px; height: 40px; }
  .input-area textarea { padding: var(--space-3) var(--space-4); font-size: var(--font-body); min-width: 0; }

  .pending-image { left: 10px; bottom: 70px; }

  .multi-bar { padding: var(--space-3); padding-bottom: calc(10px + var(--safe-bottom, 0px)); gap: var(--space-2); }
  .multi-btn { padding: var(--space-2) var(--space-3); font-size: var(--font-footnote); }

  .forward-dialog { width: min(320px, calc(100vw - 32px)); }
  .context-menu { max-width: calc(100vw - 16px); }
}
</style>
