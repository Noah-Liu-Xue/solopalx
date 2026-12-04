import axios from 'axios'
import type { TokenResponse } from '../types'

// 后端基础地址。App 内页面从 http://127.0.0.1:<port> 加载，若用相对路径会把
// /api 打到本地 NanoHTTPD 服务器（无转发），导致登录/聊天全失败；故必须用绝对地址
// 指向真实后端。生产浏览器同源不受影响，App 内跨域由后端 CORS `*` 放行。
export const API_BASE = 'http://YOUR_SERVER_IP'

/**
 * 把后端返回的相对资源路径（如 "/uploads/avatars/xxx.png"）拼成绝对地址。
 * App 内页面从 http://127.0.0.1:<port> 加载，相对路径会打到本地服务器导致 404；
 * 必须用 API_BASE 前缀指向真实后端。浏览器同源场景下 API_BASE 即同源，结果不变。
 * 已是绝对地址（http/https）则原样返回。
 */
export function resolveAssetUrl(path?: string | null): string {
  if (!path) return ''
  if (/^https?:\/\//i.test(path)) return path
  if (path.startsWith('/')) return API_BASE + path
  return API_BASE + '/' + path
}

const client = axios.create({ baseURL: API_BASE, timeout: 30000 })

client.interceptors.request.use((config) => {
  const token = localStorage.getItem('access_token')
  if (token) config.headers.Authorization = `Bearer ${token}`
  return config
})

// 并发刷新锁：多个请求同时 401 时只发一次 refresh，其余等待同一结果，避免刷新风暴
let refreshPromise: Promise<string | null> | null = null

async function tryRefresh(): Promise<string | null> {
  const refreshToken = localStorage.getItem('refresh_token')
  if (!refreshToken) return null
  // 已在进行中的刷新直接复用，不重复发请求
  if (refreshPromise) return refreshPromise
  refreshPromise = (async () => {
    try {
      // 用裸 axios 请求，避免走本拦截器递归触发
      const res = await axios.post<TokenResponse>(`${API_BASE}/api/auth/refresh`, { refresh_token: refreshToken })
      const at = res.data.access_token
      const rt = res.data.refresh_token
      localStorage.setItem('access_token', at)
      localStorage.setItem('refresh_token', rt)
      // 通知 Pinia auth store 同步内存 token：WS 用的是 store.token，
      // 若不同步，静默刷新后 WS 仍持旧 token，HTTP/WS 两个来源分叉。
      if (typeof window !== 'undefined') {
        window.dispatchEvent(new CustomEvent('auth:token-refreshed', { detail: at }))
      }
      return at
    } catch {
      return null
    } finally {
      // 无论成败都释放锁，让后续 401 能重新尝试
      refreshPromise = null
    }
  })()
  return refreshPromise
}

client.interceptors.response.use(
  (res) => res,
  async (error) => {
    const status = error.response?.status
    const config = error.config || {}
    const url: string = config.url || ''
    const isAuthRequest = url.includes('/api/auth/')

    if (status === 401 && !config._retried && !isAuthRequest) {
      // 尝试用 refresh_token 静默续期，成功后重放原请求
      const newToken = await tryRefresh()
      if (newToken) {
        config._retried = true
        config.headers = config.headers || {}
        config.headers.Authorization = `Bearer ${newToken}`
        return client(config)
      }
      // 续期失败：清空并跳登录（登录/注册接口自身 401 不跳转）
      localStorage.removeItem('access_token')
      localStorage.removeItem('refresh_token')
      // 仅跳转一次，避免多个并发 401 各自触发；保留当前路径用于登录后回跳
      if (window.location.pathname !== '/login' && !window.location.pathname.startsWith('/register')) {
        // 归一化：把 %2F 解码成的 // 等异常路径规整为 /，避免登录后回跳到畸形地址
        let p = window.location.pathname
        if (p === '//' || p.startsWith('//') || p.includes('///')) p = '/'
        const redirect = encodeURIComponent(p + window.location.search)
        sessionStorage.setItem('login_redirect', redirect)
        window.location.replace('/login')
      }
    } else if (status && status >= 500) {
      // 服务端错误兜底：页面未 catch 时给用户一个全局提示，避免「点了没反应」
      emitGlobalError('服务器开小差了，请稍后重试')
    } else if (!error.response) {
      // 网络错误（断网/超时）
      emitGlobalError('网络连接异常，请检查网络后重试')
    }

    // 登录/注册/refresh 自身的 401：交给页面展示错误，不跳转（无需额外处理）

    return Promise.reject(error)
  }
)

// 全局错误提示：通过自定义事件派发给 App.vue 的统一 toast，页面级 catch 仍可覆盖
function emitGlobalError(msg: string) {
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent('app:global-error', { detail: msg }))
  }
}

export default client
