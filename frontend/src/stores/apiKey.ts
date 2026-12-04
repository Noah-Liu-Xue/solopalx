import { defineStore } from 'pinia'
import { ref } from 'vue'
import { apiKeyApi, type ApiKeyStatus } from '../api/apiKey'

// 全局 BYOK（用户自带 API Key）状态：缓存当前用户的 Key 配置状态，
// 供聊天页（禁用输入框/提示）、设置页（展示/同步）复用，避免各页面重复请求。
// 用户配置/删除 Key 后通过 setStatus/reset 即时同步，聊天页输入框自动恢复/禁用。
export const useApiKeyStore = defineStore('apiKey', () => {
  const status = ref<ApiKeyStatus>({ provider: null, keyHint: null, isActive: false })
  const loaded = ref(false)
  let fetchPromise: Promise<void> | null = null

  const hasKey = () => status.value.isActive

  async function fetchStatus(force = false) {
    if (loaded.value && !force) return
    if (fetchPromise) return fetchPromise
    fetchPromise = (async () => {
      try {
        const res = await apiKeyApi.getStatus()
        status.value = res.data
        loaded.value = true
      } catch {
        // 查询失败：保持 loaded=false（乐观策略下输入框维持可用），交由 WS 4002 兜底。
        // 不能把 loaded 置 true，否则已配 Key 用户会因一次网络抖动被误判为未配 Key。
      } finally {
        fetchPromise = null
      }
    })()
    return fetchPromise
  }

  function setStatus(s: ApiKeyStatus) {
    status.value = s
    loaded.value = true
  }

  function reset() {
    status.value = { provider: null, keyHint: null, isActive: false }
    loaded.value = false
  }

  return { status, loaded, hasKey, fetchStatus, setStatus, reset }
})
