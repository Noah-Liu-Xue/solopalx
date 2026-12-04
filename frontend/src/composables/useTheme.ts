import { ref } from 'vue'

/**
 * 外观主题：跟随系统 / 浅色 / 深色。
 *
 * 设计：JS 负责把「模式」解析为实际主题（light|dark），写到 <html data-theme>；
 * CSS 只维护两套变量（:root 与 :root[data-theme="dark"]），不再用媒体查询，
 * 这样「跟随系统」与「手动指定」共用同一套样式，避免重复。
 *
 * 首屏无闪烁：index.html 的 <head> 内联脚本会先按同样规则设置一次 data-theme，
 * 本模块只负责后续交互切换与系统变化监听。
 */
export type ThemeMode = 'system' | 'light' | 'dark'

const STORAGE_KEY = 'theme_mode'

function readMode(): ThemeMode {
  try {
    const v = localStorage.getItem(STORAGE_KEY)
    if (v === 'light' || v === 'dark' || v === 'system') return v
  } catch { /* ignore */ }
  return 'system'
}

const mode = ref<ThemeMode>(readMode())

/**
 * 系统深色状态来源优先级：
 * 1) 原生注入 / URL 参数（Android WebView 的 prefers-color-scheme 在部分机型与非 DayNight
 *    主题下不跟随系统，故由 App 通过 ?sd=1|0 与 window.__setSystemDark 显式告知，最可靠）；
 * 2) 浏览器内核的 prefers-color-scheme。
 */
function urlSystemDark(): boolean | null {
  try {
    const v = new URLSearchParams(window.location.search).get('sd')
    if (v === '1') return true
    if (v === '0') return false
  } catch { /* ignore */ }
  return null
}

let nativeSystemDark: boolean | null = urlSystemDark()

/** 供 Android 原生调用：系统深浅色变化时同步（仅「跟随系统」模式会立即重绘）。 */
export function setNativeSystemDark(dark: boolean): void {
  nativeSystemDark = !!dark
  if (mode.value === 'system') applyTheme()
}

function systemPrefersDark(): boolean {
  if (nativeSystemDark !== null) return nativeSystemDark
  try {
    return window.matchMedia('(prefers-color-scheme: dark)').matches
  } catch {
    return false
  }
}

export function resolveTheme(m: ThemeMode): 'light' | 'dark' {
  if (m === 'system') return systemPrefersDark() ? 'dark' : 'light'
  return m
}

/** 把当前模式落到 DOM（供 CSS 变量切换）。 */
export function applyTheme(): void {
  const resolved = resolveTheme(mode.value)
  document.documentElement.dataset.theme = resolved
  // 供原生层/调试读取，也便于个别组件按需分支
  document.documentElement.style.colorScheme = resolved
  // 同步 <meta name="theme-color">：原生状态栏/窗口背景色跟随主题即时变化，避免切换时顶部闪色
  try {
    let mt = document.querySelector('meta[name="theme-color"]')
    if (!mt) {
      mt = document.createElement('meta')
      mt.setAttribute('name', 'theme-color')
      document.head.appendChild(mt)
    }
    mt.setAttribute('content', resolved === 'dark' ? '#17171b' : '#f0f0f0')
  } catch { /* ignore */ }
  // 同步 Android 原生状态栏/导航栏：原生 values-night 只跟随系统，
  // 用户在 App 内手动选主题时需显式告知，否则顶部会与内容不一致。
  try {
    const bridge = (window as unknown as { AndroidUI?: { setDark?: (d: boolean) => void } }).AndroidUI
    bridge?.setDark?.(resolved === 'dark')
  } catch { /* 非 App 环境忽略 */ }
}

let listenersBound = false

/** 初始化：应用主题并监听系统颜色方案变化（仅在「跟随系统」时生效）。 */
export function initTheme(): void {
  // 注册原生钩子：Android 通过 evaluateJavascript 调用 window.__setSystemDark(bool)
  try {
    ;(window as unknown as Record<string, unknown>).__setSystemDark = setNativeSystemDark
  } catch { /* ignore */ }
  applyTheme()
  if (listenersBound) return
  listenersBound = true
  try {
    window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => {
      if (mode.value === 'system') applyTheme()
    })
  } catch { /* 老内核不支持 addEventListener，忽略 */ }
}

export function useTheme() {
  function setMode(m: ThemeMode) {
    mode.value = m
    try { localStorage.setItem(STORAGE_KEY, m) } catch { /* ignore */ }
    applyTheme()
  }
  return { mode, setMode, resolveTheme: () => resolveTheme(mode.value) }
}
