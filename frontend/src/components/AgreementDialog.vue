<template>
  <!-- 用户协议弹窗 -->
  <div v-if="visible" class="agreement-mask">
    <div class="agreement-dialog" role="dialog" aria-modal="true" aria-label="用户协议与隐私政策">
      <h2 class="dialog-title">用户协议与隐私政策</h2>
      <p class="dialog-lead">欢迎使用本应用。在继续使用前，请仔细阅读并同意以下条款：</p>

      <div class="scroll-wrap">
        <div ref="scrollEl" class="agreement-body" @scroll="onScroll">
          <section v-for="c in clauses" :key="c.title" class="clause">
            <h3>{{ c.title }}</h3>
            <p>{{ c.text }}</p>
          </section>
        </div>
        <div class="fade-bottom" :class="{ hidden: atBottom }" aria-hidden="true"></div>
      </div>

      <label class="check-row">
        <input type="checkbox" v-model="checked" />
        <span>我已阅读并同意以上条款</span>
      </label>
      <label class="check-row subtle">
        <input type="checkbox" v-model="remember" />
        <span>记住我的选择，下次不再提示</span>
      </label>

      <div class="actions">
        <button class="agree-btn" :disabled="!checked" @click="agree">同意并继续</button>
        <button class="disagree-btn" @click="showDecline">不同意</button>
      </div>
    </div>
  </div>

  <!-- 不同意：降级确认 -->
  <div v-if="declineVisible" class="agreement-mask decline-mask">
    <div class="agreement-dialog" role="dialog" aria-modal="true">
      <h2 class="dialog-title">需要你的同意</h2>
      <p class="dialog-lead">未同意《用户协议与隐私政策》将无法使用本应用。你可以返回继续阅读，或退出登录。</p>
      <div class="actions">
        <button class="agree-btn" @click="backToRead">返回阅读</button>
        <button class="disagree-btn" @click="confirmExit">退出登录</button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, watch, onMounted, onUnmounted, nextTick } from 'vue'
import { useRouter } from 'vue-router'
import { useAuthStore } from '../stores/auth'

const router = useRouter()
const auth = useAuthStore()

// 协议版本：条款更新时递增，老用户会重新确认（合规）
const AGREE_VERSION = 'v1'
const AGREE_KEY = `agreement_accepted_${AGREE_VERSION}`

const visible = ref(false)
const declineVisible = ref(false)
const checked = ref(false)
const remember = ref(true)
const atBottom = ref(false)
const scrollEl = ref<HTMLElement | null>(null)

// 弹窗打开时锁定背景滚动（body 已改为可滚动布局，弹窗期间需防滚动穿透）
watch([visible, declineVisible], ([a, b]) => {
  document.body.style.overflow = (a || b) ? 'hidden' : ''
})
onUnmounted(() => { document.body.style.overflow = '' })

const clauses = [
  { title: '一、数据收集', text: '为提供服务，我们会收集你在使用过程中主动提供的信息（如昵称、聊天内容、故事内容、API Key）。API Key 将加密存储，平台不读取明文。' },
  { title: '二、数据使用', text: '你的数据仅用于提供 AI 聊天与故事生成服务。平台不会向第三方出售或共享你的个人信息。' },
  { title: '三、内容合规', text: '平台会对聊天内容进行合规审核，拦截违法违规信息。AI 生成的内容已按法规要求进行标识。' },
  { title: '四、数据存储', text: '你的数据存储于境内服务器。你可随时在「设置」中导出或删除自己的全部数据。' },
]

onMounted(async () => {
  if (!auth.isLoggedIn()) return
  // 已永久同意（勾选「记住我的选择」时写入）或本会话内已确认，则不再提示。
  // key 带版本号：协议条款更新时递增 AGREE_VERSION 即可让老用户重新确认。
  if (localStorage.getItem(AGREE_KEY)) return
  if (sessionStorage.getItem(AGREE_KEY)) return
  visible.value = true
  await nextTick()
  onScroll() // 初始化渐隐层状态（内容不足一屏时不显示渐隐）
})

function onScroll() {
  const el = scrollEl.value
  if (!el) return
  atBottom.value = el.scrollTop + el.clientHeight >= el.scrollHeight - 4
}

function agree() {
  if (remember.value) localStorage.setItem(AGREE_KEY, '1')
  else sessionStorage.setItem(AGREE_KEY, '1')
  visible.value = false
}

function showDecline() {
  declineVisible.value = true
}

function backToRead() {
  declineVisible.value = false
}

function confirmExit() {
  declineVisible.value = false
  visible.value = false
  auth.logout()
  router.push('/login')
}
</script>

<style scoped>
/* ===== 遮罩与容器（轻盈：模糊遮罩 + 柔和双层阴影 + 入场动画） ===== */
.agreement-mask {
  position: fixed; inset: 0; z-index: 2000;
  background: rgba(0, 0, 0, 0.5);
  backdrop-filter: blur(4px);
  display: flex; align-items: center; justify-content: center;
  padding: var(--space-5);
}
.decline-mask { z-index: 2001; }
.agreement-dialog {
  width: 100%; max-width: 440px; max-height: calc(100dvh - 32px); background: var(--surface);
  border-radius: var(--radius-md); padding: 28px var(--space-5) var(--space-5);
  box-shadow: 0 2px 8px rgba(0, 0, 0, .06), 0 12px 48px rgba(0, 0, 0, .18);
  animation: dialog-pop var(--dur-fast) var(--ease-ios); overflow-y: auto; -webkit-overflow-scrolling: touch;
}
@keyframes dialog-pop {
  from { opacity: 0; transform: translateY(12px) scale(.97); }
  to { opacity: 1; transform: none; }
}

/* ===== 标题与导语 ===== */
.dialog-title {
  font-size: var(--font-headline); font-weight: var(--weight-bold); color: var(--text-strong);
  text-align: center; margin: 0 0 var(--space-3); letter-spacing: -0.01em;
}
.dialog-lead { font-size: var(--font-footnote); color: var(--text-muted); line-height: 1.6; margin: 0 0 var(--space-4); }

/* ===== 条款滚动区（底部渐隐，滚到底自动消失） ===== */
.scroll-wrap { position: relative; }
.agreement-body {
  max-height: 46vh; overflow-y: auto;
  padding-right: 6px;
  scrollbar-width: thin; scrollbar-color: var(--line) transparent;
}
.agreement-body::-webkit-scrollbar { width: 4px; }
.agreement-body::-webkit-scrollbar-thumb { background: var(--line); border-radius: 4px; }
.clause { margin-bottom: var(--space-4); }
.clause:last-child { margin-bottom: var(--space-1); }
.clause h3 { font-size: var(--font-footnote); font-weight: var(--weight-bold); color: var(--text-strong); margin: 0 0 var(--space-2); }
.clause p { font-size: var(--font-footnote); color: var(--text-soft); line-height: 1.6; margin: 0; }
.fade-bottom {
  position: absolute; left: 0; right: 0; bottom: 0; height: 44px;
  background: linear-gradient(to bottom, rgba(255, 255, 255, 0), var(--surface) 85%);
  pointer-events: none;
  transition: opacity var(--dur-fast);
}
.fade-bottom.hidden { opacity: 0; }

/* ===== 复选框行 ===== */
.check-row {
  display: flex; align-items: center; gap: var(--space-2);
  margin-top: var(--space-3); cursor: pointer;
  font-size: var(--font-footnote); color: var(--text-soft); user-select: none;
}
.check-row input { width: 16px; height: 16px; accent-color: var(--color-primary); cursor: pointer; flex-shrink: 0; }
.check-row.subtle { margin-top: var(--space-2); font-size: var(--font-caption); color: var(--text-faint); }

/* ===== 按钮：主按钮柔和主色，不同意弱化为细边框 ===== */
.actions { display: flex; gap: var(--space-3); margin-top: var(--space-4); }
.agree-btn {
  flex: 1.6; min-height: 46px; padding: var(--space-3);
  background: var(--color-primary-btn); color: #fff;
  border: none; border-radius: 12px;
  font-size: var(--font-subhead); font-weight: var(--weight-semibold); cursor: pointer;
  box-shadow: 0 4px 14px var(--color-primary-soft);
  transition: background var(--dur-fast), opacity var(--dur-fast), transform var(--dur-fast);
}
@media (hover: hover) {
  .agree-btn:hover:not(:disabled) { background: var(--color-primary-strong); }
}
.agree-btn:active:not(:disabled) { transform: scale(.98); }
.agree-btn:disabled { opacity: .4; cursor: not-allowed; box-shadow: none; }
.disagree-btn {
  flex: 1; min-height: 46px; padding: var(--space-3);
  background: var(--surface); color: var(--text-muted);
  border: 1px solid var(--line); border-radius: 12px;
  font-size: var(--font-footnote); cursor: pointer;
  transition: color var(--dur-fast), border-color var(--dur-fast), background var(--dur-fast), transform var(--dur-fast);
}
@media (hover: hover) {
  .disagree-btn:hover { color: var(--text-soft); border-color: var(--text-muted); background: var(--surface-2); }
}
.disagree-btn:active { transform: scale(.98); }
</style>
