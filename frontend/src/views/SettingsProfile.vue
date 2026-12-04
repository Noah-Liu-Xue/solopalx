<template>
  <div class="sub-page">
    <div class="header-bar">
      <button class="back-btn" @click="$router.back()" aria-label="返回">←</button>
      <h1>个人信息</h1>
      <div class="header-spacer"></div>
    </div>

    <div class="card">
      <div class="form-group">
        <label>用户名</label>
        <input :value="username" disabled />
      </div>
      <div class="form-group">
        <label>昵称</label>
        <input v-model="form.nickname" placeholder="群聊里显示的昵称" maxlength="20" />
      </div>
      <div class="form-group">
        <label>城市</label>
        <input v-model="form.city" placeholder="用于天气显示" maxlength="30" />
      </div>
      <button class="primary-btn" @click="save" :disabled="saving">{{ saving ? '保存中…' : '保存' }}</button>
    </div>

    <div v-if="toast" class="toast">{{ toast }}</div>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useAuthStore } from '../stores/auth'
import { usersApi } from '../api/users'
import { useToast } from '../composables/useToast'

const auth = useAuthStore()
const { toast, showToast } = useToast()

const form = ref({ nickname: '', city: '' })
const username = ref('')
const saving = ref(false)

onMounted(async () => {
  try {
    const res = await usersApi.getConfig()
    username.value = res.data.username || ''
    form.value = { nickname: res.data.nickname || '', city: res.data.city || '' }
  } catch { showToast('加载失败') }
})

async function save() {
  saving.value = true
  try {
    await usersApi.updateConfig({ ...form.value })
    if (auth.user) {
      auth.user.nickname = form.value.nickname
      auth.user.city = form.value.city
    }
    showToast('已保存')
  } catch {
    showToast('保存失败，请重试')
  }
  saving.value = false
}
</script>

<style scoped>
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
input:disabled { color: var(--text-faint); background: var(--surface-2); }
.primary-btn {
  width: 100%; min-height: 46px; margin-top: var(--space-2); border: none; border-radius: 10px;
  background: var(--color-primary-btn); color: #fff; font-size: var(--font-subhead); font-weight: var(--weight-semibold); cursor: pointer;
}
.primary-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.toast { position: fixed; top: 30px; left: 50%; transform: translateX(-50%); background: var(--text-strong); color: var(--surface); padding: var(--space-3) var(--space-5); border-radius: 10px; font-size: var(--font-footnote); z-index: 9999; box-shadow: var(--shadow-pop); }
</style>
