<template>
  <div class="auth-page">
    <div class="auth-card">
      <!-- 登录（密码 / 验证码两种方式） -->
      <template v-if="mode === 'login' || mode === 'code'">
        <h1>登录</h1>
        <div class="tabs">
          <button class="tab" :class="{ active: mode === 'login' }" @click="mode = 'login'">密码登录</button>
          <button class="tab" :class="{ active: mode === 'code' }" @click="mode = 'code'">验证码登录</button>
        </div>

        <template v-if="mode === 'login'">
          <div class="form-group">
            <label>用户名</label>
            <input v-model="username" type="text" placeholder="输入用户名" @keyup.enter="handleLogin" />
          </div>
          <div class="form-group">
            <label>密码</label>
            <input v-model="password" type="password" placeholder="输入密码" @keyup.enter="handleLogin" />
          </div>
          <button class="btn" @click="handleLogin" :disabled="loading">{{ loading ? '登录中...' : '登录' }}</button>
          <p class="link link-row">
            <a href="javascript:void(0)" @click="mode = 'forgot'">忘记密码？</a>
            <span>还没有账号？<router-link to="/register">注册</router-link></span>
          </p>
        </template>

        <template v-else>
          <p class="tip">使用登录时绑定的邮箱接收验证码（老用户请先在设置里绑定邮箱）</p>
          <div class="form-group">
            <label>邮箱</label>
            <input v-model="email" type="email" placeholder="输入绑定邮箱" @keyup.enter="handleCodeLogin" />
          </div>
          <div class="form-group code-row">
            <input v-model="code" type="text" inputmode="numeric" maxlength="6" placeholder="6 位验证码" @keyup.enter="handleCodeLogin" />
            <button class="send-btn" :disabled="countdown > 0 || sending" @click="handleSendCode('login')">
              {{ countdown > 0 ? countdown + 's' : (sending ? '...' : '获取验证码') }}
            </button>
          </div>
          <button class="btn" @click="handleCodeLogin" :disabled="loading">{{ loading ? '登录中...' : '登录' }}</button>
          <p class="link link-row">
            <a href="javascript:void(0)" @click="mode = 'forgot'">忘记密码？</a>
            <span>还没有账号？<router-link to="/register">注册</router-link></span>
          </p>
        </template>
      </template>

      <!-- 忘记密码：邮箱验证码重置 -->
      <template v-else>
        <h1>找回密码</h1>
        <template v-if="!resetOk">
          <p class="tip">输入注册时绑定的邮箱，我们会发送验证码；老用户若未绑定邮箱，请先登录后在设置里绑定。</p>
          <div class="form-group">
            <label>邮箱</label>
            <input v-model="email" type="email" placeholder="输入绑定邮箱" />
          </div>
          <div class="form-group code-row">
            <input v-model="code" type="text" inputmode="numeric" maxlength="6" placeholder="6 位验证码" />
            <button class="send-btn" :disabled="countdown > 0 || sending" @click="handleSendCode('reset')">
              {{ countdown > 0 ? countdown + 's' : (sending ? '...' : '获取验证码') }}
            </button>
          </div>
          <div class="form-group">
            <label>新密码（至少 6 位）</label>
            <input v-model="newPassword" type="password" placeholder="输入新密码" @keyup.enter="handleReset" />
          </div>
          <button class="btn" @click="handleReset" :disabled="loading">{{ loading ? '提交中...' : '重置密码' }}</button>
          <p class="link"><a href="javascript:void(0)" @click="mode = 'login'">返回登录</a></p>
        </template>
        <template v-else>
          <p class="ok">{{ okMsg }}</p>
          <button class="btn" @click="mode = 'login'">去登录</button>
        </template>
      </template>

      <p v-if="error" class="error">{{ error }}</p>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { useAuthStore } from '../stores/auth'
import { authApi } from '../api/auth'

const auth = useAuthStore()
const router = useRouter()

const mode = ref<'login' | 'code' | 'forgot'>('login')
const username = ref('')
const password = ref('')
const email = ref('')
const code = ref('')
const newPassword = ref('')
const loading = ref(false)
const sending = ref(false)
const error = ref('')
const countdown = ref(0)
const resetOk = ref(false)
const okMsg = ref('')

let timer: number | undefined

function startCountdown() {
  countdown.value = 60
  if (timer) window.clearInterval(timer)
  timer = window.setInterval(() => {
    countdown.value -= 1
    if (countdown.value <= 0 && timer) {
      window.clearInterval(timer)
      timer = undefined
    }
  }, 1000)
}

function afterLogin() {
  // token 过期刷新失败被踢到登录页时，登录成功后回跳原页面
  const redirect = sessionStorage.getItem('login_redirect')
  if (redirect) {
    sessionStorage.removeItem('login_redirect')
    // 归一化：过滤 //、%2F 等畸形回跳地址，确保登录后进入干净的根路径
    const decoded = decodeURIComponent(redirect)
    const safe = (decoded === '//' || decoded.startsWith('//') || decoded.includes('///')) ? '/' : decoded
    router.push(safe)
  } else {
    router.push('/')
  }
}

async function handleLogin() {
  if (!username.value || !password.value) return
  loading.value = true
  error.value = ''
  try {
    await auth.login(username.value, password.value)
    afterLogin()
  } catch (e: any) {
    error.value = e.response?.data?.detail || '登录失败'
  } finally {
    loading.value = false
  }
}

async function handleSendCode(purpose: 'login' | 'reset' | 'bind') {
  if (!email.value) { error.value = '请输入邮箱'; return }
  sending.value = true
  error.value = ''
  try {
    const res = await authApi.sendCode(email.value, purpose)
    okMsg.value = res.data.message || ''
    startCountdown()
  } catch (e: any) {
    error.value = e.response?.data?.detail || '验证码发送失败'
  } finally {
    sending.value = false
  }
}

async function handleCodeLogin() {
  if (!email.value || !code.value) return
  loading.value = true
  error.value = ''
  try {
    await auth.loginByCode(email.value, code.value)
    afterLogin()
  } catch (e: any) {
    error.value = e.response?.data?.detail || '登录失败'
  } finally {
    loading.value = false
  }
}

async function handleReset() {
  if (!email.value || !code.value) return
  if (!newPassword.value || newPassword.value.length < 6) { error.value = '新密码至少 6 位'; return }
  loading.value = true
  error.value = ''
  try {
    const res = await authApi.resetPassword(email.value, code.value, newPassword.value)
    okMsg.value = res.data.message || '密码已重置'
    resetOk.value = true
    mode.value = 'forgot'
  } catch (e: any) {
    error.value = e.response?.data?.detail || '重置失败'
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.auth-page { position: relative; display: flex; align-items: center; justify-content: center; min-height: 100vh; min-height: 100dvh; background: var(--color-bg); padding: calc(20px + var(--safe-top, 0px)) var(--space-4) calc(20px + var(--safe-bottom, 0px)); box-sizing: border-box; overflow: hidden; }
.auth-card { position: relative; width: 100%; max-width: 400px; padding: 40px var(--space-6); background: var(--color-glass); backdrop-filter: blur(20px) saturate(1.4); -webkit-backdrop-filter: blur(20px) saturate(1.4); border: 1px solid var(--color-border); border-radius: var(--radius-lg); box-shadow: var(--glass-highlight), var(--shadow-pop); margin: auto; }
h1 { text-align: center; margin-bottom: 28px; font-size: var(--font-title1); font-weight: var(--weight-bold); letter-spacing: 1px; color: var(--color-text); }
.form-group { margin-bottom: var(--space-5); }
label { display: block; margin-bottom: var(--space-2); font-weight: var(--weight-semibold); font-size: var(--font-subhead); color: var(--color-text-secondary); }
input { width: 100%; padding: var(--space-3) var(--space-4); border: 1px solid var(--color-border-input); border-radius: 12px; font-size: var(--font-subhead); background: var(--color-card); color: var(--color-text); caret-color: var(--color-primary); transition: var(--dur-base); box-sizing: border-box; }
input::placeholder { color: var(--color-text-muted); }
input:focus { border-color: var(--color-primary-light); box-shadow: 0 0 0 4px var(--color-primary-soft); }
/* 验证码行：输入框 + 发送按钮并排 */
.code-row { display: flex; gap: var(--space-2); align-items: stretch; }
.code-row input { flex: 1; min-width: 0; }
.send-btn { flex-shrink: 0; min-width: 108px; border: 1px solid var(--color-border-input); border-radius: 12px; background: var(--color-card); color: var(--color-primary); font-size: var(--font-subhead); font-weight: var(--weight-medium); cursor: pointer; padding: 0 var(--space-3); transition: var(--dur-fast); }
.send-btn:disabled { opacity: 0.55; cursor: not-allowed; }
/* 登录方式切换 tab */
.tabs { display: flex; gap: var(--space-2); margin-bottom: var(--space-5); background: var(--color-card); border: 1px solid var(--color-border-input); border-radius: 12px; padding: 4px; }
.tab { flex: 1; min-height: 38px; border: none; border-radius: 9px; background: transparent; color: var(--color-text-secondary); font-size: var(--font-subhead); cursor: pointer; transition: var(--dur-fast); }
.tab.active { background: var(--color-primary-btn); color: #fff; font-weight: var(--weight-semibold); }
.tip { font-size: var(--font-footnote); color: var(--color-text-muted); margin: 0 0 var(--space-4); line-height: 1.6; }
.ok { text-align: center; color: var(--color-success, #2f9e44); font-size: var(--font-subhead); line-height: 1.6; margin-bottom: var(--space-4); }
.btn { width: 100%; min-height: 48px; padding: var(--space-3); background: var(--color-primary-btn); color: #fff; border-radius: 25px; font-size: var(--font-subhead); font-weight: var(--weight-semibold); margin-top: var(--space-2); border: none; box-shadow: 0 8px 20px rgba(201, 55, 74, 0.3); transition: filter var(--dur-fast), transform var(--dur-fast), box-shadow var(--dur-fast); }
@media (hover: hover) {
  .btn:hover { filter: brightness(1.05); box-shadow: 0 10px 24px rgba(244, 88, 106, 0.4); }
}
.btn:active:not(:disabled) { transform: scale(0.99); }
.btn:disabled { opacity: 0.6; cursor: not-allowed; box-shadow: none; }
.link { text-align: center; margin-top: var(--space-4); font-size: var(--font-subhead); color: var(--color-text-secondary); }
.link a { color: var(--color-primary); font-weight: var(--weight-medium); }
.link-row { display: flex; justify-content: space-between; gap: var(--space-2); }
.error { text-align: center; margin-top: var(--space-3); color: var(--color-danger); font-size: var(--font-subhead); }
</style>
