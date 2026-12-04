import { ref } from 'vue'

/**
 * 全局模态确认弹窗（单例）。
 * 用于需要用户明确确认的重要提醒（如未配置 API Key、Key 余额不足/失效），
 * 相比 toast 更大、且必须点击按钮才会关闭。
 *
 * 用法：
 *   import { showConfirm } from '../composables/useConfirmDialog'
 *   showConfirm({
 *     title: '提示',
 *     message: '你还没有设置 API Key…',
 *     confirmText: '去设置',
 *     onConfirm: () => router.push('/settings/api-key'),
 *   })
 */

export interface ConfirmOptions {
  title: string
  message: string
  confirmText?: string   // 主按钮文案，默认「我知道了」
  cancelText?: string    // 次按钮文案；不传则只显示一个主按钮
  onConfirm?: () => void
  onCancel?: () => void
}

export interface ConfirmState {
  visible: boolean
  title: string
  message: string
  confirmText: string
  cancelText: string
  onConfirm?: () => void
  onCancel?: () => void
}

const state = ref<ConfirmState>({
  visible: false,
  title: '',
  message: '',
  confirmText: '我知道了',
  cancelText: '',
  onConfirm: undefined,
  onCancel: undefined,
})

/** 打开确认弹窗 */
export function showConfirm(opts: ConfirmOptions) {
  state.value = {
    visible: true,
    title: opts.title,
    message: opts.message,
    confirmText: opts.confirmText || '我知道了',
    cancelText: opts.cancelText || '',
    onConfirm: opts.onConfirm,
    onCancel: opts.onCancel,
  }
}

/** 关闭弹窗（供组件内部调用） */
export function closeConfirm() {
  state.value.visible = false
}

/** 确认：执行回调并关闭 */
export function doConfirm() {
  const cb = state.value.onConfirm
  state.value.visible = false
  cb?.()
}

/** 取消：执行回调并关闭 */
export function doCancel() {
  const cb = state.value.onCancel
  state.value.visible = false
  cb?.()
}

export function useConfirmDialog() {
  return state
}
