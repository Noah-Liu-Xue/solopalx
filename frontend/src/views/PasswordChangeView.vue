<template>
  <div class="sub-page">
    <div class="header-bar">
      <button class="back-btn" @click="$router.back()" aria-label="返回">←</button>
      <h1>修改密码</h1>
      <div class="header-spacer"></div>
    </div>

    <div class="card">
      <div class="form-group">
        <label>原密码</label>
        <input v-model="oldPwd" type="password" placeholder="输入当前使用的密码"
               autocomplete="current-password" @keyup.enter="submit" />
      </div>
      <div class="form-group">
        <label>新密码（至少 6 位）</label>
        <input v-model="newPwd" type="password" placeholder="输入新密码"
               autocomplete="new-password" @keyup.enter="submit" />
      </div>
      <div class="form-group">
        <label>确认新密码</label>
        <input v-model="newPwd2" type="password" placeholder="再输入一次新密码"
               autocomplete="new-password" @keyup.enter="submit" />
      </div>
      <button class="primary-btn" @click="submit" :disabled="busy || !oldPwd || !newPwd || !newPwd2">
        {{ busy ? '提交中…' : '确认修改' }}
      </button>
      <p class="tip">修改成功后，本次登录仍然有效；其它设备下次需要用新密码登录。</p>
    </div>

    <div v-if="toast" class="toast">{{ toast }}</div>
  </div>
</template>

<script setup lang="ts">
import { ref, onUnmounted } from 'vue'
import { useRouter } from 'vue-router'
import { authApi } from '../api/auth'

const router = useRouter()

const oldPwd = ref('')
const newPwd = ref('')
const newPwd2 = ref('')
const busy = ref(false)
const toast = ref('')
let toastTimer: number | undefined

function showToast(msg: string) {
  toast.value = msg
  if (toastTimer) window.clearTimeout(toastTimer)
  toastTimer = window.setTimeout(() => { toast.value = '' }, 2200)
}

async function submit() {
  if (!oldPwd.value || !newPwd.value) { showToast('请填写原密码与新密码'); return }
  if (newPwd.value.length < 6) { showToast('新密码至少 6 位'); return }
  if (newPwd.value !== newPwd2.value) { showToast('两次输入的新密码不一致'); return }
  if (newPwd.value === oldPwd.value) { showToast('新密码不能与原密码相同'); return }
  busy.value = true
  try {
    const res = await authApi.changePassword(oldPwd.value, newPwd.value)
    showToast(res.data.message || '密码已修改')
    oldPwd.value = ''
    newPwd.value = ''
    newPwd2.value = ''
    setTimeout(() => router.replace('/settings'), 900)
  } catch (e: any) {
    showToast(e.response?.data?.detail || '修改失败')
  } finally {
    busy.value = false
  }
}

onUnmounted(() => {
  if (toastTimer) window.clearTimeout(toastTimer)
})
</script>

<style scoped>
/* 与 SettingsProfile / EmailBindView 同一套子页样式 */
.sub-page {
  min-height: 100vh;
  min-height: 100dvh;
  background: var(--color-bg);
  padding: var(--safe-top, 0px) var(--space-4) calc(32px + var(--safe-bottom, 0px));
  box-sizing: border-box;
}
.header-bar { display: flex; align-items: center; padding: var(--space-4) 0; }
.header-spacer { width: 36px; }
.back-btn {
  width: 36px; height: 36px; border-radius: 10px;
  background: transparent; border: none; font-size: var(--font-title3); color: var(--text-soft);
  cursor: pointer;
}
@media (hover: hover) {
  .back-btn:hover { background: var(--surface-3); }
}
h1 { flex: 1; text-align: center; font-size: var(--font-headline); font-weight: var(--weight-bold); color: var(--text-strong); margin: 0; }
.card { background: var(--surface); border: 1px solid var(--line-soft); border-radius: var(--radius-md); padding: var(--space-5) var(--space-4); }
.form-group { margin-bottom: var(--space-4); }
label { display: block; margin-bottom: var(--space-2); font-size: var(--font-footnote); font-weight: var(--weight-medium); color: var(--text-soft); }
input {
  width: 100%; padding: var(--space-3) var(--space-4); border: 1px solid var(--line); border-radius: 10px;
  font-size: var(--font-subhead); color: var(--text-strong); background: var(--surface); box-sizing: border-box; outline: none;
}
input:focus { border-color: var(--color-primary); box-shadow: 0 0 0 3px var(--color-primary-soft); }
.tip { font-size: var(--font-footnote); color: var(--text-faint); line-height: 1.6; margin: var(--space-3) 0 0; text-align: center; }
.primary-btn {
  width: 100%; min-height: 46px; margin-top: var(--space-2); border: none; border-radius: 10px;
  background: var(--color-primary-btn); color: #fff; font-size: var(--font-subhead); font-weight: var(--weight-semibold); cursor: pointer;
}
.primary-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.toast { position: fixed; top: 30px; left: 50%; transform: translateX(-50%); background: var(--text-strong); color: var(--surface); padding: var(--space-3) var(--space-5); border-radius: 10px; font-size: var(--font-footnote); z-index: 9999; box-shadow: var(--shadow-pop); }
</style>
