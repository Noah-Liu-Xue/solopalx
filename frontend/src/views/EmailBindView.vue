<template>
  <div class="sub-page">
    <div class="header-bar">
      <button class="back-btn" @click="$router.back()" aria-label="返回">←</button>
      <h1>绑定邮箱</h1>
      <div class="header-spacer"></div>
    </div>

    <div class="card">
      <div class="form-group">
        <label>当前绑定</label>
        <input :value="boundEmail || '未绑定'" disabled />
      </div>
      <p class="tip">绑定后可用于「忘记密码」找回与「验证码登录」，无需再记密码。</p>

      <div class="form-group">
        <label>邮箱地址</label>
        <input v-model="email" type="email" placeholder="输入要绑定的邮箱" maxlength="255" />
      </div>
      <div class="form-group">
        <label>验证码</label>
        <div class="code-row">
          <input v-model="code" type="text" inputmode="numeric" maxlength="6" placeholder="6 位验证码"
                 @keyup.enter="submit" />
          <button class="send-btn" :disabled="countdown > 0 || sending" @click="sendCode">
            {{ countdown > 0 ? countdown + 's' : (sending ? '发送中…' : '获取验证码') }}
          </button>
        </div>
      </div>
      <button class="primary-btn" @click="submit" :disabled="busy || !email || !code">
        {{ busy ? '绑定中…' : '确认绑定' }}
      </button>
    </div>

    <div v-if="toast" class="toast">{{ toast }}</div>
  </div>
</template>

<script setup lang="ts">
import { ref, onUnmounted } from 'vue'
import { useRouter } from 'vue-router'
import { useAuthStore } from '../stores/auth'
import { authApi } from '../api/auth'

const auth = useAuthStore()
const router = useRouter()

// 展示与提交都用 store 里的最新值（设置页/本页绑定成功后都会同步到这里）
const boundEmail = ref(((auth.user as any)?.email as string) || '')
const email = ref('')
const code = ref('')
const busy = ref(false)
const sending = ref(false)
const countdown = ref(0)
const toast = ref('')
let timer: number | undefined
let toastTimer: number | undefined

function showToast(msg: string) {
  toast.value = msg
  if (toastTimer) window.clearTimeout(toastTimer)
  toastTimer = window.setTimeout(() => { toast.value = '' }, 2200)
}

function startCountdown() {
  countdown.value = 60
  if (timer) window.clearInterval(timer)
  timer = window.setInterval(() => {
    countdown.value -= 1
    if (countdown.value <= 0 && timer) { window.clearInterval(timer); timer = undefined }
  }, 1000)
}

async function sendCode() {
  if (!email.value) { showToast('请输入邮箱地址'); return }
  sending.value = true
  try {
    const res = await authApi.sendCode(email.value, 'bind')
    showToast(res.data.message || '验证码已发送')
    startCountdown()
  } catch (e: any) {
    showToast(e.response?.data?.detail || '验证码发送失败')
  } finally {
    sending.value = false
  }
}

async function submit() {
  if (!email.value || !code.value) { showToast('请填写邮箱与验证码'); return }
  busy.value = true
  try {
    const res = await authApi.bindEmail(email.value, code.value)
    showToast(res.data.message || '绑定成功')
    boundEmail.value = email.value.trim().toLowerCase()
    if (auth.user) (auth.user as any).email = boundEmail.value
    email.value = ''
    code.value = ''
    // 绑定成功回设置页，让「绑定邮箱」那行立刻显示新邮箱
    setTimeout(() => router.replace('/settings'), 900)
  } catch (e: any) {
    showToast(e.response?.data?.detail || '绑定失败')
  } finally {
    busy.value = false
  }
}

onUnmounted(() => {
  if (timer) window.clearInterval(timer)
  if (toastTimer) window.clearTimeout(toastTimer)
})
</script>

<style scoped>
/* 与 SettingsProfile 同一套子页样式，保证视觉一致 */
.sub-page {
  min-height: 100vh;
  min-height: 100dvh;
  background: var(--color-bg);
  padding: var(--safe-top, 0px) var(--space-4) calc(32px + var(--safe-bottom, 0px));
  box-sizing: border-box;
}
.header-bar { display: flex; align-items: center; padding: var(--space-4) 0; }
.header-spacer { width: 36px; }
.back-btn {
  width: 36px; height: 36px; border-radius: 10px;
  background: transparent; border: none; font-size: var(--font-title3); color: var(--text-soft);
  cursor: pointer;
}
@media (hover: hover) {
  .back-btn:hover { background: var(--surface-3); }
}
h1 { flex: 1; text-align: center; font-size: var(--font-headline); font-weight: var(--weight-bold); color: var(--text-strong); margin: 0; }
.card { background: var(--surface); border: 1px solid var(--line-soft); border-radius: var(--radius-md); padding: var(--space-5) var(--space-4); }
.form-group { margin-bottom: var(--space-4); }
label { display: block; margin-bottom: var(--space-2); font-size: var(--font-footnote); font-weight: var(--weight-medium); color: var(--text-soft); }
input {
  width: 100%; padding: var(--space-3) var(--space-4); border: 1px solid var(--line); border-radius: 10px;
  font-size: var(--font-subhead); color: var(--text-strong); background: var(--surface); box-sizing: border-box; outline: none;
}
input:focus { border-color: var(--color-primary); box-shadow: 0 0 0 3px var(--color-primary-soft); }
input:disabled { color: var(--text-faint); background: var(--surface-2); }
.tip { font-size: var(--font-footnote); color: var(--text-faint); line-height: 1.6; margin: 0 0 var(--space-4); }
.code-row { display: flex; gap: var(--space-2); align-items: stretch; }
.code-row input { flex: 1; min-width: 0; }
.send-btn {
  flex-shrink: 0; min-width: 104px; border: 1px solid var(--line); border-radius: 10px;
  background: var(--surface); color: var(--color-primary); font-size: var(--font-subhead); font-weight: var(--weight-medium);
  cursor: pointer; padding: 0 var(--space-3); transition: var(--dur-fast);
}
.send-btn:disabled { opacity: 0.55; cursor: not-allowed; }
.primary-btn {
  width: 100%; min-height: 46px; margin-top: var(--space-2); border: none; border-radius: 10px;
  background: var(--color-primary-btn); color: #fff; font-size: var(--font-subhead); font-weight: var(--weight-semibold); cursor: pointer;
}
.primary-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.toast { position: fixed; top: 30px; left: 50%; transform: translateX(-50%); background: var(--text-strong); color: var(--surface); padding: var(--space-3) var(--space-5); border-radius: 10px; font-size: var(--font-footnote); z-index: 9999; box-shadow: var(--shadow-pop); }
</style>
