<template>
  <!-- 路由转场：新页面淡入（120ms）。
       只做 enter、不做 leave，旧页立即移除，避免两页重叠导致的 fixed 背景层/布局抖动。 -->
  <router-view v-slot="{ Component }">
    <transition name="page">
      <component :is="Component" />
    </transition>
  </router-view>
  <BottomTabBar v-if="showTabBar" />
  <AgreementDialog />
  <ConfirmDialog />
  <AiNotifyBanner />
  <!-- 全局错误提示：由 client.ts 响应拦截器派发 app:global-error 事件触发 -->
  <div v-if="globalError" class="global-error-toast">{{ globalError }}</div>
</template>

<script setup lang="ts">
import { ref, onMounted, onUnmounted, watch, computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AgreementDialog from './components/AgreementDialog.vue'
import ConfirmDialog from './components/ConfirmDialog.vue'
import AiNotifyBanner from './components/AiNotifyBanner.vue'
import BottomTabBar from './components/BottomTabBar.vue'
import { useAuthStore } from './stores/auth'
import { useGlobalNotify } from './composables/useGlobalNotify'
import { useUnreadStore } from './stores/unread'
import { storiesApi } from './api/stories'

const globalError = ref('')

// ---- 全局消息提醒（AI 主动消息「微信式」横幅）----
// 登录后建立用户级 WS；在任意页面/房间都能收到 TA 主动发来的消息提醒
const auth = useAuthStore()
const route = useRoute()
const router = useRouter()
const unread = useUnreadStore()
const { connect, disconnect, setPath } = useGlobalNotify()

// ---- 底部导航：只在 4 个主 tab 页显示；聊天/编辑/详情/登录/管理后台等二级页不显示（微信式） ----
const TAB_PATHS = ['/characters', '/groups', '/stories', '/settings']
const showTabBar = computed(() => TAB_PATHS.includes(route.path))
// 通知点击时若尚未登录，先把目标房间存下来，登录完成后再跳
let pendingRoomId = 0
watch(() => auth.token, (t) => {
  if (t) {
    connect(t)
    // App 内：拉起原生前台服务，退到后台（甚至被划掉）也能收到 AI 主动消息的系统通知
    try {
      const bridge = (window as unknown as { AndroidUI?: { startNotify?: (tk: string) => void } }).AndroidUI
      bridge?.startNotify?.(t)
    } catch { /* 非 App 环境忽略 */ }
    // 登录完成后补跳「通知点击」的目标会话
    if (pendingRoomId > 0) {
      const rid = pendingRoomId
      pendingRoomId = 0
      router.push(`/chat/${rid}`)
    }
    // 故事未读同步：与服务器比对各角色故事的最后更新时间（force 绕过 60s 节流）
    unread.refreshStories(() => storiesApi.getGroups().then((r) => r.data || []), true)
  } else {
    disconnect()
    // 登出：清空未读状态（徽标/光晕/故事红点全部归零）
    unread.reset()
    try {
      const bridge = (window as unknown as { AndroidUI?: { stopNotify?: () => void } }).AndroidUI
      bridge?.stopNotify?.()
    } catch { /* 非 App 环境忽略 */ }
  }
}, { immediate: true })
// 记录当前路径：正在查看的房间不弹横幅（聊天页自身会显示该消息）
// 【2026-10-09 重要修复】首次解析不再清通知：
// 原来 `{ immediate: true }` 让 App 一启动、路由恢复到上次所在的聊天页时立刻 clearNotify(roomId)，
// 而离线补拉恰好也在「打开 App」这一刻弹出通知 → **弹出来瞬间就被抹掉**，
// 表现就是"服务端日志 shown=1、手机通知栏却什么都没有"（排查了很久的元凶）。
// 语义修正：只有用户**主动切换会话**才算"已读"；启动自动恢复的那次不算。
let routeInited = false
watch(() => route.path, (p) => {
  setPath(p)
  if (routeInited) clearNativeNotify(p)
  routeInited = true
}, { immediate: true })

/**
 * 微信式「进会话即已读」：App 内进入某个聊天页时，通知栏里该会话的提醒也要消失。
 * 仅在有原生桥（Android 壳）时生效；浏览器里 window.AndroidUI 不存在，静默跳过。
 */
function clearNativeNotify(path: string) {
  try {
    const bridge = (window as unknown as {
      AndroidUI?: { clearNotify?: (id: number) => void }
    }).AndroidUI
    if (!bridge?.clearNotify) return
    const m = /^\/chat\/(\d+)$/.exec(path)
    if (m) bridge.clearNotify(Number(m[1]))
  } catch { /* 非 App 环境忽略 */ }
}

let timer: number | undefined

function onGlobalError(e: Event) {
  const detail = (e as CustomEvent).detail as string
  if (!detail) return
  globalError.value = detail
  if (timer != null) window.clearTimeout(timer)
  timer = window.setTimeout(() => { globalError.value = '' }, 3000)
}

onMounted(() => {
  window.addEventListener('app:global-error', onGlobalError)
  // 原生通知点击直达会话：Android 端通过 window.__openRoom(roomId) 调用（见 MainActivity.deliverRoom）。
  // 做一层登录态保护：未登录时等登录成功后再跳（watch 下面兜底）。
  ;(window as unknown as { __openRoom?: (roomId: number) => void }).__openRoom = (roomId: number) => {
    if (!roomId || roomId <= 0) return
    if (auth.token) router.push(`/chat/${roomId}`)
    else pendingRoomId = roomId
  }
})

onUnmounted(() => {
  window.removeEventListener('app:global-error', onGlobalError)
  if (timer != null) window.clearTimeout(timer)
})
</script>

<style scoped>
/* 页面转场：仅淡入，时长取最短档（--dur-micro），几乎无延迟感 */
.page-enter-active { transition: opacity var(--dur-micro) var(--ease-ios); }
.page-enter-from { opacity: 0; }
@media (prefers-reduced-motion: reduce) {
  .page-enter-active { transition: none; }
}

.global-error-toast {
  position: fixed;
  top: 30px;
  left: 50%;
  transform: translateX(-50%);
  background: rgba(51, 51, 51, 0.92);
  color: #fff;
  padding: var(--space-3) var(--space-5);
  border-radius: 10px;
  font-size: var(--font-footnote);
  z-index: 99999;
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.2);
  max-width: 85vw;
  text-align: center;
  pointer-events: none;
}
</style>
