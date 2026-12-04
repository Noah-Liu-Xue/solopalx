<template>
  <div class="apikey-page">
    <div class="apikey-card">
      <div class="header-bar">
        <button class="back-btn" @click="$router.back()">←</button>
        <h1>API Key 设置</h1>
        <div style="width:38px"></div>
      </div>

      <!-- 状态展示 -->
      <div v-if="status.isActive" class="status-box active">
        <div class="status-main">
          <span class="dot"></span>
          <span>Key 已激活</span>
        </div>
        <div class="status-sub">
          服务商：{{ providerLabel }} · 当前 Key：<code>{{ status.keyHint }}</code>
        </div>
      </div>
      <div v-else class="status-box inactive">
        <div class="status-main">
          <span class="dot"></span>
          <span>尚未设置 Key</span>
        </div>
        <div class="status-sub">设置后才能使用 AI 聊天，AI 费用由你自己的 Key 承担。</div>
      </div>

      <!-- 引导申请 -->
      <div class="guide-section">
        <h2>第一步：申请 API Key</h2>
        <p class="hint">本应用不代你申请、不收取任何费用。请前往服务商开放平台自行注册、充值并创建 Key。</p>
        <div class="provider-btns">
          <a class="apply-btn primary" href="https://platform.deepseek.com/" target="_blank" rel="noopener">
            🚀 去 DeepSeek 开放平台申请
          </a>
          <a class="apply-btn" href="https://open.bigmodel.cn/" target="_blank" rel="noopener">
            💡 去智谱 GLM 开放平台申请
          </a>
        </div>
        <ol class="steps">
          <li>打开上面的开放平台并注册 / 登录账号。</li>
          <li>在控制台里充值（按量付费，用多少扣多少）。</li>
          <li>在「API Keys」页面点击创建，生成一个以 <code>sk-</code> 开头的 Key。</li>
          <li>复制完整 Key（注意别漏掉结尾字符、别带空格）。</li>
        </ol>
      </div>

      <!-- 粘贴并验证 -->
      <div class="paste-section">
        <h2>第二步：粘贴并验证</h2>
        <div class="form-group">
          <label>服务商</label>
          <div class="provider-tabs">
            <button
              :class="['tab', provider === 'deepseek' && 'tab-active']"
              @click="provider = 'deepseek'"
            >DeepSeek</button>
            <button
              :class="['tab', provider === 'glm' && 'tab-active']"
              @click="provider = 'glm'"
            >GLM（智谱）</button>
          </div>
        </div>
        <div class="form-group">
          <label>API Key</label>
          <input
            v-model="apiKeyInput"
            type="password"
            placeholder="粘贴 sk- 开头的完整 Key"
            autocomplete="off"
          />
        </div>

        <p v-if="error" class="error-msg">{{ error }}</p>
        <p v-if="success" class="success-msg">{{ success }}</p>

        <button class="save-btn" @click="handleSave" :disabled="saving || !apiKeyInput.trim()">
          {{ saving ? '验证中...' : '验证并保存' }}
        </button>
      </div>

      <!-- 操作区（已设置时显示） -->
      <div v-if="status.isActive" class="ops-section">
        <button class="test-btn" @click="handleTest" :disabled="testing">
          {{ testing ? '测试中...' : '测试连接' }}
        </button>
        <button class="replace-btn" @click="handleDelete" :disabled="deleting">
          {{ deleting ? '删除中...' : '删除 Key' }}
        </button>
        <button class="logout-btn" @click="$router.back()">返回</button>
      </div>

      <p class="foot-note">安全说明：你的 Key 仅用于调用 AI，提交后会以 AES-256-GCM 加密存储在服务器，前端不会长期保存完整 Key，日志不会记录明文。本应用不收取任何使用费，费用完全由你自己的 Key 账户承担。</p>
    </div>
    <div v-if="toast" class="toast">{{ toast }}</div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { apiKeyApi } from '../api/apiKey'
import { useApiKeyStore } from '../stores/apiKey'
import { useToast } from '../composables/useToast'

const apiKeyStore = useApiKeyStore()
// 与聊天页共享同一份 Key 状态：配置/删除后聊天页输入框即时恢复/禁用
const status = computed(() => apiKeyStore.status)
const provider = ref<'deepseek' | 'glm'>('deepseek')
const apiKeyInput = ref('')
const saving = ref(false)
const testing = ref(false)
const deleting = ref(false)
const error = ref('')
const success = ref('')
const { toast, showToast } = useToast()

const providerLabel = computed(() => (status.value.provider === 'glm' ? '智谱 GLM' : 'DeepSeek'))

// 后端错误码 → 用户可读提示
const ERROR_MAP: Record<string, string> = {
  KEY_INVALID: 'Key 无效或已过期，请检查是否完整复制',
  KEY_FORBIDDEN: 'Key 无权限访问，请检查服务商控制台',
  BALANCE_INSUFFICIENT: '账户余额不足，请先充值',
  RATE_LIMITED: '请求过于频繁或超出限额，请稍后再试',
  NETWORK_TIMEOUT: '验证请求超时，请检查网络后重试',
  NETWORK_ERROR: '无法连接服务商，请检查网络',
  PROVIDER_ERROR: '服务商返回错误，请稍后再试',
  VERIFY_FAILED: '验证失败，请检查 Key 是否完整',
}

function toFriendly(msg: string): string {
  // 后端返回形如 "[KEY_INVALID] xxx" 或纯文本
  const m = msg.match(/\[([A-Z_]+)\]\s*(.*)/)
  if (m) {
    return ERROR_MAP[m[1]] || m[2] || msg
  }
  return msg
}

async function loadStatus() {
  await apiKeyStore.fetchStatus(true)
}

async function handleSave() {
  if (!apiKeyInput.value.trim()) return
  saving.value = true
  error.value = ''
  success.value = ''
  try {
    const res = await apiKeyApi.save(provider.value, apiKeyInput.value.trim())
    apiKeyStore.setStatus(res.data.data)
    success.value = res.data.msg || 'Key 有效，已激活'
    apiKeyInput.value = ''
    showToast('Key 有效，已激活')
  } catch (e: any) {
    const msg = e?.response?.data?.detail || '验证失败，请检查 Key 是否完整、是否欠费'
    error.value = toFriendly(msg)
  }
  saving.value = false
}

async function handleTest() {
  testing.value = true
  error.value = ''
  success.value = ''
  try {
    await apiKeyApi.test()
    success.value = '连接正常'
    showToast('连接正常')
  } catch (e: any) {
    const msg = e?.response?.data?.detail || '测试失败'
    error.value = toFriendly(msg)
  }
  testing.value = false
}

async function handleDelete() {
  deleting.value = true
  error.value = ''
  success.value = ''
  try {
    await apiKeyApi.remove()
    apiKeyStore.reset()
    success.value = ''
    showToast('Key 已删除')
  } catch (e: any) {
    const msg = e?.response?.data?.detail || '删除失败'
    error.value = toFriendly(msg)
  }
  deleting.value = false
}

onMounted(loadStatus)
</script>

<style scoped>
.apikey-page { display: flex; align-items: center; justify-content: center; min-height: 100vh; min-height: 100dvh; background: var(--color-bg); padding: calc(20px + var(--safe-top, 0px)) var(--space-4) calc(20px + var(--safe-bottom, 0px)); }
.apikey-card { width: 100%; max-width: 520px; background: var(--color-card); border-radius: var(--radius-lg); padding: 28px; box-shadow: var(--shadow-pop); margin: auto; }
.header-bar { display: flex; align-items: center; margin-bottom: var(--space-5); }
.back-btn { width: 36px; height: 36px; border-radius: 50%; background: var(--surface-2); font-size: var(--font-title3); color: var(--color-text-secondary); transition: var(--dur-base); }
@media (hover: hover) {
  .back-btn:hover { transform: translateX(-3px); background: var(--surface-3); }
}
h1 { flex: 1; text-align: center; font-size: var(--font-title2); color: var(--color-text); }
h2 { font-size: var(--font-subhead); margin: 0 0 var(--space-3); color: var(--color-text); }

.status-box { border-radius: 12px; padding: var(--space-4); margin-bottom: var(--space-5); background: var(--surface-2); border: 1px solid var(--line-soft); border-left-width: 3px; }
.status-box.active { border-left-color: var(--color-primary); }
.status-box.inactive { border-left-color: var(--text-muted); }
.status-main { display: flex; align-items: center; gap: var(--space-2); font-weight: var(--weight-semibold); font-size: var(--font-subhead); color: var(--color-text); }
.dot { width: 8px; height: 8px; border-radius: 50%; }
.active .dot { background: var(--color-primary); }
.inactive .dot { background: var(--text-muted); }
.status-sub { margin-top: var(--space-2); font-size: var(--font-footnote); color: var(--color-text-secondary); }
.status-sub code { background: var(--surface-3); padding: 1px var(--space-2); border-radius: 4px; }

.guide-section, .paste-section, .ops-section { border-top: 1px solid var(--color-border); padding-top: var(--space-5); margin-top: var(--space-2); }
.provider-btns { display: flex; flex-direction: column; gap: var(--space-3); margin-bottom: var(--space-4); }
.apply-btn { display: block; text-align: center; padding: var(--space-3) var(--space-4); border-radius: 12px; font-size: var(--font-subhead); font-weight: var(--weight-semibold); text-decoration: none; transition: var(--dur-base); }
.apply-btn.primary { background: var(--color-primary-btn); color: #fff; }
@media (hover: hover) {
  .apply-btn.primary:hover { background: var(--color-primary-strong); }
}
.apply-btn:not(.primary) { background: var(--surface-2); color: var(--color-text); border: 1px solid var(--color-border-input); }
@media (hover: hover) {
  .apply-btn:not(.primary):hover { background: var(--surface-3); }
}
.steps { margin: 0; padding-left: var(--space-5); font-size: var(--font-footnote); color: var(--color-text-secondary); line-height: 1.9; }
.steps code { background: var(--surface-3); padding: 1px var(--space-1); border-radius: 4px; }

.form-group { margin-bottom: var(--space-4); }
label { display: block; margin-bottom: var(--space-2); font-weight: var(--weight-semibold); font-size: var(--font-subhead); color: var(--color-text); }
input { width: 100%; padding: var(--space-3) var(--space-4); border: 1px solid var(--color-border-input); border-radius: 12px; font-size: var(--font-subhead); background: var(--color-card); color: var(--color-text); box-sizing: border-box; transition: border-color var(--dur-fast), box-shadow var(--dur-fast); }
input:focus { border-color: var(--color-primary); background: var(--color-card); box-shadow: 0 0 0 3px var(--color-primary-soft); }
.provider-tabs { display: flex; gap: var(--space-2); }
.tab { flex: 1; min-height: 44px; padding: var(--space-3); border-radius: 10px; border: 1px solid var(--color-border-input); background: var(--surface-2); font-size: var(--font-subhead); color: var(--color-text-secondary); cursor: pointer; transition: background var(--dur-fast), border-color var(--dur-fast), color var(--dur-fast); }
@media (hover: hover) {
  .tab:hover { border-color: var(--color-primary); color: var(--color-primary); }
}
.tab-active { background: var(--color-primary-btn); color: #fff; border-color: var(--color-primary-btn); }

.error-msg { color: var(--color-danger); font-size: var(--font-footnote); margin: var(--space-1) 0 var(--space-3); }
.success-msg { color: var(--color-primary); font-size: var(--font-footnote); margin: var(--space-1) 0 var(--space-3); }

.save-btn { display: block; min-height: 48px; margin: var(--space-2) auto 0; padding: var(--space-3) 35px; background: var(--color-primary-btn); color: #fff; border-radius: 25px; font-size: var(--font-subhead); font-weight: var(--weight-semibold); transition: background var(--dur-fast), transform var(--dur-fast); }
@media (hover: hover) {
  .save-btn:hover { background: var(--color-primary-strong); }
}
.save-btn:active:not(:disabled) { transform: scale(0.99); }
.save-btn:disabled { opacity: 0.6; }

.ops-section { display: flex; flex-direction: column; gap: var(--space-3); }
.test-btn { min-height: 48px; padding: var(--space-3); border-radius: 25px; background: var(--color-primary-soft); color: var(--color-primary); border: 1px solid var(--color-primary-soft); font-size: var(--font-subhead); font-weight: var(--weight-semibold); cursor: pointer; transition: background var(--dur-fast), transform var(--dur-fast); }
@media (hover: hover) {
  .test-btn:hover { background: var(--surface-3); }
}
.test-btn:active { transform: scale(0.99); }
.replace-btn { min-height: 48px; padding: var(--space-3); border-radius: 25px; background: transparent; color: var(--color-danger); border: 1px solid var(--color-danger); font-size: var(--font-subhead); cursor: pointer; transition: background var(--dur-fast), transform var(--dur-fast); }
@media (hover: hover) {
  .replace-btn:hover { background: var(--color-danger-soft); }
}
.replace-btn:active { transform: scale(0.99); }
.logout-btn { min-height: 48px; padding: var(--space-3); border-radius: 25px; background: transparent; color: var(--color-text-secondary); border: 1px solid var(--color-border-input); font-size: var(--font-subhead); cursor: pointer; transition: background var(--dur-fast); }
@media (hover: hover) {
  .logout-btn:hover { background: var(--surface-2); }
}

.foot-note { font-size: var(--font-tag); color: var(--color-text-muted); line-height: 1.6; margin-top: var(--space-5); }
.hint { font-size: var(--font-caption); color: var(--color-text-muted); margin: -2px 0 var(--space-3); line-height: 1.5; }
.toast { position: fixed; top: 30px; left: 50%; transform: translateX(-50%); background: var(--text-strong); color: var(--surface); padding: var(--space-3) var(--space-5); border-radius: 25px; z-index: 9999; box-shadow: var(--shadow-card); }
</style>
