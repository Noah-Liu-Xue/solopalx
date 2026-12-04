<template>
  <div class="settings-page">
    <div class="page-header">
      <h1>设置</h1>
    </div>

    <!-- 账号 -->
    <section class="group">
      <h2 class="group-label">账号</h2>
      <div class="group-card">
        <router-link to="/settings/profile" class="row">
          <span class="row-icon" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="8" r="4" /><path d="M4 21c0-4 3.6-6 8-6s8 2 8 6" /></svg>
          </span>
          <span class="row-text">
            <span class="row-title">个人信息</span>
            <span class="row-sub">{{ nickname || username || '未设置昵称' }}</span>
          </span>
          <span class="row-arrow">›</span>
        </router-link>
        <!-- 账号安全：绑定邮箱（独立页面）+ 修改密码 -->
        <router-link to="/settings/email" class="row">
          <span class="row-icon" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="5" width="18" height="14" rx="2" /><path d="m3 7 9 6 9-6" /></svg>
          </span>
          <span class="row-text">
            <span class="row-title">绑定邮箱</span>
            <span class="row-sub">{{ (auth.user as any)?.email || '未绑定（绑定后可找回密码）' }}</span>
          </span>
          <span class="row-arrow">›</span>
        </router-link>
        <!-- 账号安全：修改密码（独立页面） -->
        <router-link to="/settings/password" class="row">
          <span class="row-icon" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="10" width="16" height="10" rx="2" /><path d="M8 10V7a4 4 0 0 1 8 0v3" /></svg>
          </span>
          <span class="row-text">
            <span class="row-title">修改密码</span>
            <span class="row-sub">使用原密码修改</span>
          </span>
          <span class="row-arrow">›</span>
        </router-link>
      </div>
    </section>

    <!-- 通用 -->
    <section class="group">
      <h2 class="group-label">通用</h2>
      <div class="group-card">
        <router-link to="/settings/appearance" class="row">
          <span class="row-icon" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12.8A9 9 0 1 1 11.2 3 7 7 0 0 0 21 12.8Z" /></svg>
          </span>
          <span class="row-text">
            <span class="row-title">外观</span>
            <span class="row-sub">{{ themeLabel }}</span>
          </span>
          <span class="row-arrow">›</span>
        </router-link>
        <button class="row" @click="checkUpdate">
          <span class="row-icon" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M21 4a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h5" /><path d="M7 14l4-4 4 4 5-5" /><path d="M17 4v16" /></svg>
          </span>
          <span class="row-text">
            <span class="row-title">检查版本更新</span>
            <span class="row-sub">获取最新功能与修复</span>
          </span>
          <span class="row-arrow">›</span>
        </button>
      </div>
    </section>

    <!-- AI 聊天 -->
    <section class="group">
      <h2 class="group-label">AI 聊天</h2>
      <div class="group-card">
        <router-link to="/settings/ai" class="row">
          <span class="row-icon" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="8" width="16" height="12" rx="3" /><path d="M8 4h8M12 8v12" /></svg>
          </span>
          <span class="row-text">
            <span class="row-title">AI 自主聊天</span>
            <span class="row-sub">主动私聊、群内自聊、免打扰</span>
          </span>
          <span class="row-arrow">›</span>
        </router-link>
      </div>
    </section>

    <!-- 接口与费用 -->
    <section class="group">
      <h2 class="group-label">接口与费用</h2>
      <div class="group-card">
        <router-link to="/settings/api-key" class="row">
          <span class="row-icon" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="7.5" cy="15.5" r="4.5" /><path d="M11 12 21 2" /><path d="M15 6l3 3" /></svg>
          </span>
          <span class="row-text">
            <span class="row-title">API Key</span>
            <span class="row-sub">AI 调用由你自己的 Key 承担</span>
          </span>
          <span class="row-arrow">›</span>
        </router-link>
      </div>
    </section>

    <!-- 合规与数据 -->
    <section class="group">
      <h2 class="group-label">合规与数据</h2>
      <div class="group-card">
        <router-link to="/settings/complaint" class="row">
          <span class="row-icon" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3l7 3v5c0 4.5-3 7.5-7 9-4-1.5-7-4.5-7-9V6z" /></svg>
          </span>
          <span class="row-text">
            <span class="row-title">投诉与申诉</span>
          </span>
          <span class="row-arrow">›</span>
        </router-link>
        <button class="row" @click="exportData">
          <span class="row-icon" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v12" /><path d="M7 10l5 5 5-5" /><path d="M4 21h16" /></svg>
          </span>
          <span class="row-text"><span class="row-title">导出我的数据</span></span>
          <span class="row-arrow">›</span>
        </button>
        <button class="row" @click="askDeleteData">
          <span class="row-icon" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18" /><path d="M8 6V4h8v2" /><path d="M6 6l1 14h10l1-14" /></svg>
          </span>
          <span class="row-text"><span class="row-title danger">删除我的所有数据</span></span>
          <span class="row-arrow">›</span>
        </button>
      </div>
    </section>

    <!-- 管理后台（仅管理员） -->
    <section v-if="auth.isAdmin()" class="group">
      <h2 class="group-label">管理</h2>
      <div class="group-card">
        <router-link to="/admin" class="row">
          <span class="row-icon" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3" /><path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M19.1 4.9 17 7M7 17l-2.1 2.1" /></svg>
          </span>
          <span class="row-text">
            <span class="row-title">管理后台</span>
            <span class="row-sub">用户、审核与统计</span>
          </span>
          <span class="row-arrow">›</span>
        </router-link>
      </div>
    </section>

    <button class="logout-btn" @click="askLogout">退出登录</button>

    <div v-if="toast" class="toast">{{ toast }}</div>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { useAuthStore } from '../stores/auth'
import { usersApi } from '../api/users'
import { complianceApi } from '../api/compliance'
import { useToast } from '../composables/useToast'
import { showConfirm } from '../composables/useConfirmDialog'
import { useTheme, type ThemeMode } from '../composables/useTheme'

const router = useRouter()
const auth = useAuthStore()
const { toast, showToast } = useToast()
const { mode: themeMode } = useTheme()

const username = ref('')
const nickname = ref('')

const THEME_LABEL: Record<ThemeMode, string> = { system: '跟随系统', light: '浅色', dark: '深色' }
const themeLabel = ref('')

onMounted(async () => {
  try {
    const res = await usersApi.getConfig()
    username.value = res.data.username || ''
    nickname.value = res.data.nickname || ''
  } catch { /* 加载失败不阻塞页面 */ }
  themeLabel.value = THEME_LABEL[themeMode.value] || '跟随系统'
})

// 检查版本更新：App 内交给原生检查并弹提示；浏览器（网页版）总是最新
function checkUpdate() {
  const bridge = (window as unknown as { AndroidUI?: { checkUpdate?: () => void } }).AndroidUI
  if (bridge && typeof bridge.checkUpdate === 'function') {
    bridge.checkUpdate()
    return
  }
  showToast('当前已是最新版本')
}

async function exportData() {
  try {
    const res = await complianceApi.exportData()
    const json = JSON.stringify(res.data, null, 2)
    const d = new Date()
    const dateStr = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
    const filename = `SoloPalX数据导出-${dateStr}.json`

    // App 内：交给原生保存到系统「下载」目录，并明确告知保存位置
    const bridge = (window as unknown as { AndroidUI?: { saveTextFile?: (name: string, content: string) => string } }).AndroidUI
    if (bridge && typeof bridge.saveTextFile === 'function') {
      const saved = bridge.saveTextFile(filename, json)
      if (saved && !saved.startsWith('ERROR')) {
        showToast(`已导出到 ${saved}`)
      } else {
        showToast('导出失败，请稍后重试')
      }
      return
    }

    // 浏览器：触发下载到浏览器默认下载目录
    const blob = new Blob([json], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = filename
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
    showToast('已导出，请查看浏览器下载目录')
  } catch { showToast('导出失败') }
}

function askDeleteData() {
  showConfirm({
    title: '删除所有数据',
    message: '将删除你的所有数据（聊天记录、故事、角色、记忆），此操作不可恢复，确定继续吗？',
    confirmText: '删除',
    cancelText: '取消',
    onConfirm: async () => {
      try {
        const res = await complianceApi.deleteData()
        showToast(res.data.msg || '数据已删除')
      } catch { showToast('删除失败') }
    },
  })
}

function askLogout() {
  showConfirm({
    title: '退出登录',
    message: '确定要退出当前账号吗？',
    confirmText: '退出',
    cancelText: '取消',
    onConfirm: () => {
      auth.logout()
      router.push('/login')
    },
  })
}
</script>

<style scoped>
.settings-page {
  height: 100vh;
  height: 100dvh;
  overflow-y: auto;
  -webkit-overflow-scrolling: touch;
  background: var(--color-bg);
  padding: 0 var(--space-4) calc(76px + var(--safe-bottom, 0px));
  box-sizing: border-box;
}
/* 标题栏固定顶部（微信式），加载/切页不再上下跳 */
.page-header {
  position: sticky;
  top: 0;
  z-index: 10;
  padding: calc(6px + var(--safe-top, 0px)) var(--space-2) var(--space-4);
  background: var(--color-bg);
}
.page-header h1 {
  font-size: var(--font-title2);
  font-weight: var(--weight-bold);
  letter-spacing: 0.5px;
  color: var(--text-strong);
  margin: 0;
}
.group {
  margin-bottom: var(--space-4);
}
.group-label {
  font-size: var(--font-caption);
  font-weight: var(--weight-semibold);
  color: var(--text-muted);
  margin: 0 var(--space-2) var(--space-2);
}
.group-card {
  background: var(--surface);
  border-radius: var(--radius-sm);
  overflow: hidden;
  border: 1px solid var(--line-soft);
}
.row {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  width: 100%;
  padding: var(--space-3) var(--space-4);
  background: transparent;
  border: none;
  border-bottom: 0.5px solid var(--line-soft);
  font-size: var(--font-subhead);
  color: var(--text-strong);
  text-align: left;
  cursor: pointer;
  text-decoration: none;
  box-sizing: border-box;
}
.row:last-child {
  border-bottom: none;
}
.row:active {
  background: var(--surface-2);
}
.row-icon {
  width: 30px;
  height: 30px;
  border-radius: 8px;
  background: var(--surface-3);
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--color-primary);
  flex-shrink: 0;
}
.row-icon svg {
  width: 18px;
  height: 18px;
}
.row-text {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
}
.row-title {
  font-size: var(--font-subhead);
  font-weight: var(--weight-medium);
  color: var(--text-strong);
}
.row-title.danger {
  color: var(--color-danger);
}
.row-sub {
  font-size: var(--font-caption);
  color: var(--text-muted);
  margin-top: 2px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.row-arrow {
  color: var(--text-faint);
  font-size: var(--font-headline);
  line-height: 1;
}
.logout-btn {
  display: block;
  width: 100%;
  margin-top: var(--space-3);
  padding: var(--space-4);
  background: var(--surface);
  border: 1px solid var(--line-soft);
  border-radius: var(--radius-sm);
  color: var(--color-danger);
  font-size: var(--font-subhead);
  font-weight: var(--weight-medium);
  cursor: pointer;
}
.logout-btn:active {
  background: var(--surface-2);
}
.toast {
  position: fixed;
  top: 30px;
  left: 50%;
  transform: translateX(-50%);
  background: var(--text-strong);
  color: var(--surface);
  padding: var(--space-3) var(--space-5);
  border-radius: 10px;
  font-size: var(--font-footnote);
  z-index: 9999;
  box-shadow: var(--shadow-pop);
}
/* 账号安全：绑定邮箱 / 修改密码 的内联表单 */
.pwd-form { display: flex; flex-direction: column; gap: 10px; padding: 4px 0 8px; }
.pwd-form input { width: 100%; box-sizing: border-box; padding: 12px 14px; border: 1px solid var(--color-border-input); border-radius: 12px; font-size: 15px; background: var(--color-card); color: var(--color-text); }
.pwd-form input:focus { border-color: var(--color-primary-light); outline: none; }
.email-row { display: flex; gap: 10px; }
.email-row input { flex: 1; min-width: 0; }
.email-send { flex-shrink: 0; min-width: 104px; border: 1px solid var(--color-border-input); border-radius: 12px; background: var(--color-card); color: var(--color-primary); font-size: 14px; cursor: pointer; padding: 0 10px; }
.email-send:disabled { opacity: 0.55; cursor: not-allowed; }
.pwd-btn { width: 100%; min-height: 44px; border: none; border-radius: 22px; background: var(--color-primary-btn); color: #fff; font-size: 15px; font-weight: 600; cursor: pointer; }
.pwd-btn:disabled { opacity: 0.6; }
</style>
