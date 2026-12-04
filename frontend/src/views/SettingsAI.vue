<template>
  <div class="sub-page">
    <div class="header-bar">
      <button class="back-btn" @click="$router.back()" aria-label="返回">←</button>
      <h1>AI 自主聊天</h1>
      <div class="header-spacer"></div>
    </div>

    <p class="desc">主动私聊只在长时间未互动时触发（默认 24 小时），回复后自动重置；群聊里 AI 在群沉默后自己接着聊，你一发消息会立即暂停。</p>

    <div class="card">
      <div class="switch-item">
        <span class="switch-label">允许 AI 主动发私聊消息</span>
        <button type="button" class="toggle" :class="{ on: prefs.proactive_private }" role="switch"
          :aria-checked="prefs.proactive_private" @click="prefs.proactive_private = !prefs.proactive_private">
          <span class="knob"></span>
        </button>
      </div>
      <div class="switch-item">
        <span class="switch-label">允许群聊里 AI 自己聊天</span>
        <button type="button" class="toggle" :class="{ on: prefs.group_self_chat }" role="switch"
          :aria-checked="prefs.group_self_chat" @click="prefs.group_self_chat = !prefs.group_self_chat">
          <span class="knob"></span>
        </button>
      </div>

      <div class="grid-2">
        <div class="form-group">
          <label>每天主动私聊上限</label>
          <input type="number" v-model.number="prefs.max_proactive_daily" min="0" max="10" />
        </div>
        <div class="form-group">
          <label>群聊单话题最多轮次</label>
          <input type="number" v-model.number="prefs.max_group_rounds" min="2" max="20" />
        </div>
      </div>

      <div class="form-group">
        <label>免打扰时段<span class="label-note">（此期间不主动发私聊，可留空）</span></label>
        <div class="time-row">
          <input type="time" v-model="prefs.dnd_start" />
          <span class="time-sep">至</span>
          <input type="time" v-model="prefs.dnd_end" />
        </div>
      </div>

      <button class="primary-btn" @click="save" :disabled="saving">{{ saving ? '保存中…' : '保存' }}</button>
    </div>

    <div v-if="toast" class="toast">{{ toast }}</div>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { usersApi } from '../api/users'
import { useToast } from '../composables/useToast'
import type { UserPref } from '../types'

const { toast, showToast } = useToast()
const saving = ref(false)

const prefs = ref<UserPref>({
  proactive_private: true,
  group_self_chat: true,
  dnd_start: '',
  dnd_end: '',
  max_proactive_daily: 3,
  max_group_rounds: 8,
})

function clampInt(v: unknown, min: number, max: number, def: number): number {
  const n = Number(v)
  if (!Number.isFinite(n)) return def
  return Math.max(min, Math.min(max, Math.round(n)))
}

onMounted(async () => {
  try {
    const p = await usersApi.getPrefs()
    if (p.data?.data) {
      const d = p.data.data
      prefs.value = {
        proactive_private: d.proactive_private ?? true,
        group_self_chat: d.group_self_chat ?? true,
        dnd_start: d.dnd_start ?? '',
        dnd_end: d.dnd_end ?? '',
        max_proactive_daily: d.max_proactive_daily ?? 3,
        max_group_rounds: d.max_group_rounds ?? 8,
      }
    }
  } catch { /* 首次无配置时用默认值 */ }
})

async function save() {
  saving.value = true
  prefs.value.max_proactive_daily = clampInt(prefs.value.max_proactive_daily, 0, 10, 3)
  prefs.value.max_group_rounds = clampInt(prefs.value.max_group_rounds, 2, 20, 8)
  const hasStart = !!prefs.value.dnd_start
  const hasEnd = !!prefs.value.dnd_end
  if (hasStart !== hasEnd) {
    showToast('免打扰时段需同时设置开始和结束时间')
    saving.value = false
    return
  }
  try {
    await usersApi.updatePrefs({
      proactive_private: prefs.value.proactive_private,
      group_self_chat: prefs.value.group_self_chat,
      dnd_start: (prefs.value.dnd_start || '') as string,
      dnd_end: (prefs.value.dnd_end || '') as string,
      max_proactive_daily: prefs.value.max_proactive_daily,
      max_group_rounds: prefs.value.max_group_rounds,
    })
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
  background: transparent; border: none; font-size: var(--font-title3); color: var(--text-soft); cursor: pointer;
}
@media (hover: hover) {
  .back-btn:hover { background: var(--surface-3); }
}
h1 { flex: 1; text-align: center; font-size: var(--font-headline); font-weight: var(--weight-bold); color: var(--text-strong); margin: 0; }
.desc { font-size: var(--font-footnote); color: var(--text-muted); line-height: 1.6; margin: var(--space-1) var(--space-2) var(--space-5); }
.card { background: var(--surface); border: 1px solid var(--line-soft); border-radius: var(--radius-md); padding: var(--space-3) var(--space-4) var(--space-4); }
.switch-item {
  display: flex; align-items: center; justify-content: space-between;
  padding: var(--space-4) 0; border-bottom: 0.5px solid var(--line-soft);
}
.switch-label { font-size: var(--font-subhead); font-weight: var(--weight-medium); color: var(--text-soft); }
.toggle {
  position: relative; flex-shrink: 0; width: 44px; height: 26px; border-radius: 999px;
  background: var(--line); border: none; cursor: pointer; transition: background var(--dur-fast); padding: 0;
}
.toggle .knob {
  position: absolute; top: 3px; left: 3px; width: 20px; height: 20px; border-radius: 50%;
  background: #fff; box-shadow: 0 1px 3px rgba(0,0,0,.25); transition: transform var(--dur-fast);
}
.toggle.on { background: var(--color-primary); }
.toggle.on .knob { transform: translateX(18px); }
.grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: var(--space-3); margin-top: var(--space-4); }
.form-group { margin-bottom: var(--space-4); }
label { display: block; margin-bottom: var(--space-2); font-size: var(--font-footnote); font-weight: var(--weight-medium); color: var(--text-soft); }
.label-note { color: var(--text-faint); font-weight: var(--weight-regular); }
input {
  width: 100%; padding: var(--space-3); border: 1px solid var(--line); border-radius: 10px;
  font-size: var(--font-subhead); color: var(--text-strong); background: var(--surface); box-sizing: border-box; outline: none;
}
input:focus { border-color: var(--color-primary); box-shadow: 0 0 0 3px var(--color-primary-soft); }
.time-row { display: flex; align-items: center; gap: var(--space-3); }
.time-row input[type='time'] { flex: 1; }
.time-sep { color: var(--text-faint); font-size: var(--font-footnote); }
.primary-btn {
  width: 100%; min-height: 46px; margin-top: var(--space-3); border: none; border-radius: 10px;
  background: var(--color-primary-btn); color: #fff; font-size: var(--font-subhead); font-weight: var(--weight-semibold); cursor: pointer;
}
.primary-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.toast { position: fixed; top: 30px; left: 50%; transform: translateX(-50%); background: var(--text-strong); color: var(--surface); padding: var(--space-3) var(--space-5); border-radius: 10px; font-size: var(--font-footnote); z-index: 9999; box-shadow: var(--shadow-pop); }
</style>
