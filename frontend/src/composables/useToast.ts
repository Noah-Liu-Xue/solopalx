import { ref, onUnmounted } from 'vue'

/**
 * 轻量 toast：内部管理定时器，组件卸载时自动清理，避免 setTimeout 泄漏。
 * 连续调用会覆盖上一条（重置计时），而非叠加多个 timer。
 */
export function useToast(duration = 2500) {
  const toast = ref('')
  let timer: number | undefined

  function showToast(msg: string) {
    toast.value = msg
    if (timer != null) window.clearTimeout(timer)
    timer = window.setTimeout(() => { toast.value = '' }, duration)
  }

  onUnmounted(() => {
    if (timer != null) window.clearTimeout(timer)
  })

  return { toast, showToast }
}
