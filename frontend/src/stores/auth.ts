import { defineStore } from 'pinia'
import { ref } from 'vue'
import { authApi } from '../api/auth'
import { usersApi } from '../api/users'
import { useApiKeyStore } from './apiKey'
import type { User } from '../types'

export const useAuthStore = defineStore('auth', () => {
  const token = ref(localStorage.getItem('access_token') || '')
  const user = ref<User | null>(null)
  // fetchUser 并发去重：多个守卫/页面同时触发时复用同一 Promise，避免重复请求
  let fetchPromise: Promise<void> | null = null

  const isLoggedIn = () => !!token.value
  const isAdmin = () => user.value?.role === 'admin'

  async function login(username: string, password: string) {
    const res = await authApi.login(username, password)
    token.value = res.data.access_token
    localStorage.setItem('access_token', res.data.access_token)
    localStorage.setItem('refresh_token', res.data.refresh_token)
    await fetchUser()
  }

  async function register(username: string, password: string, nickname?: string) {
    const res = await authApi.register(username, password, nickname)
    token.value = res.data.access_token
    localStorage.setItem('access_token', res.data.access_token)
    localStorage.setItem('refresh_token', res.data.refresh_token)
    await fetchUser()
  }

  // 邮箱 + 验证码登录（无需密码）
  async function loginByCode(email: string, code: string) {
    const res = await authApi.loginByCode(email, code)
    token.value = res.data.access_token
    localStorage.setItem('access_token', res.data.access_token)
    localStorage.setItem('refresh_token', res.data.refresh_token)
    await fetchUser()
  }

  async function fetchUser() {
    if (fetchPromise) return fetchPromise
    fetchPromise = (async () => {
      try {
        const res = await usersApi.getConfig()
        user.value = res.data
      } catch (err: any) {
        // 仅在确认为鉴权失败（401）时才登出；网络抖动/5xx 不误杀登录态
        if (err?.response?.status === 401) {
          logout()
        }
      } finally {
        fetchPromise = null
      }
    })()
    return fetchPromise
  }

  function logout() {
    user.value = null
    token.value = ''
    localStorage.removeItem('access_token')
    localStorage.removeItem('refresh_token')
    // 登出/切换账号时清空 BYOK 状态，避免下一个账号误用上一个账号的 Key 状态
    useApiKeyStore().reset()
  }

  // 多标签页登录态同步：其他标签页登出/刷新 token 时，本页内存态保持一致，
  // 避免「A 页登出后 B 页仍持有旧 token 继续操作」或「token 被刷新后 B 页用旧 token」。
  if (typeof window !== 'undefined') {
    window.addEventListener('storage', (e) => {
      if (e.key === 'access_token') {
        const nt = e.newValue || ''
        token.value = nt
        if (!nt) {
          // access_token 被移除（登出）：同步清空 user 与 refresh_token 引用
          user.value = null
          useApiKeyStore().reset()
        }
      }
    })
    // 静默刷新（client.ts tryRefresh）后同步内存 token：同页 storage 事件不触发，
    // 故由 client.ts 派发自定义事件，避免 WS 仍用旧 token 造成 HTTP/WS 分叉。
    window.addEventListener('auth:token-refreshed', (e) => {
      const t = (e as CustomEvent<string>).detail
      if (t) token.value = t
    })
  }

  return { user, token, isLoggedIn, isAdmin, login, loginByCode, register, fetchUser, logout }
})
