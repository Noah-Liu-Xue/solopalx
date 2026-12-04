<template>
  <div class="auth-page">
    <div class="auth-card">
      <h1>注册</h1>
      <div class="form-group">
        <label>用户名</label>
        <input v-model="username" type="text" placeholder="输入用户名" />
      </div>
      <div class="form-group">
        <label>昵称（可选）</label>
        <input v-model="nickname" type="text" placeholder="你的昵称" />
      </div>
      <div class="form-group">
        <label>密码</label>
        <input v-model="password" type="password" placeholder="输入密码" @keyup.enter="handleRegister" />
      </div>
      <button class="btn" @click="handleRegister" :disabled="loading">{{ loading ? '注册中...' : '注册' }}</button>
      <p class="link">已有账号？<router-link to="/login">登录</router-link></p>
      <p v-if="error" class="error">{{ error }}</p>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { useAuthStore } from '../stores/auth'

const auth = useAuthStore()
const router = useRouter()
const username = ref('')
const nickname = ref('')
const password = ref('')
const loading = ref(false)
const error = ref('')

async function handleRegister() {
  if (!username.value || !password.value) return
  loading.value = true
  error.value = ''
  try {
    await auth.register(username.value, password.value, nickname.value || undefined)
    router.push('/')
  } catch (e: any) {
    error.value = e.response?.data?.detail || '注册失败'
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
input { width: 100%; padding: var(--space-3) var(--space-4); border: 1px solid var(--color-border-input); border-radius: 12px; font-size: var(--font-subhead); background: var(--color-card); color: var(--color-text); caret-color: var(--color-primary); transition: var(--dur-base); }
input::placeholder { color: var(--color-text-muted); }
input:focus { border-color: var(--color-primary-light); box-shadow: 0 0 0 4px var(--color-primary-soft); }
.btn { width: 100%; min-height: 48px; padding: var(--space-3); background: var(--color-primary-btn); color: #fff; border-radius: 25px; font-size: var(--font-subhead); font-weight: var(--weight-semibold); margin-top: var(--space-2); border: none; box-shadow: 0 8px 20px rgba(201, 55, 74, 0.3); transition: filter var(--dur-fast), transform var(--dur-fast), box-shadow var(--dur-fast); }
@media (hover: hover) {
  .btn:hover { filter: brightness(1.05); box-shadow: 0 10px 24px rgba(244, 88, 106, 0.4); }
}
.btn:active:not(:disabled) { transform: scale(0.99); }
.btn:disabled { opacity: 0.6; cursor: not-allowed; box-shadow: none; }
.link { text-align: center; margin-top: var(--space-4); font-size: var(--font-subhead); color: var(--color-text-secondary); }
.link a { color: var(--color-primary); font-weight: var(--weight-medium); }
.error { text-align: center; margin-top: var(--space-3); color: var(--color-danger); font-size: var(--font-subhead); }
</style>
