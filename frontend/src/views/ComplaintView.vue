<template>
  <div class="complaint-page">
    <div class="card">
      <div class="header-bar">
        <button class="back-btn" @click="$router.back()">←</button>
        <h1>投诉与申诉</h1>
        <div style="width:38px"></div>
      </div>

      <div class="section">
        <h2>提交投诉 / 申诉</h2>
        <div class="form-group">
          <label>类型</label>
          <select v-model="form.type">
            <option value="ai_content">AI 回复内容投诉</option>
            <option value="account">账号处理申诉</option>
            <option value="privacy">隐私问题反馈</option>
            <option value="other">其他</option>
          </select>
        </div>
        <div class="form-group">
          <label>描述</label>
          <textarea v-model="form.description" rows="4" maxlength="1000" placeholder="请详细描述你的问题，我们将尽快处理"></textarea>
        </div>
        <button class="submit-btn" @click="submit" :disabled="submitting">
          {{ submitting ? '提交中...' : '提交' }}
        </button>
        <p class="hint">我们将在 7 个工作日内处理你的投诉或申诉。</p>
      </div>

      <div class="section">
        <h2>我的记录</h2>
        <div v-if="list.length === 0" class="empty">暂无记录</div>
        <div v-for="c in list" :key="c.id" class="complaint-item">
          <div class="c-head">
            <span class="c-type">{{ typeLabel(c.type) }}</span>
            <span class="c-status" :class="c.status">{{ statusLabel(c.status) }}</span>
          </div>
          <div class="c-desc">{{ c.description }}</div>
          <div v-if="c.admin_reply" class="c-reply">官方回复：{{ c.admin_reply }}</div>
          <div class="c-time">{{ formatServerTime(c.created_at) }}</div>
        </div>
      </div>
    </div>
    <div v-if="toast" class="toast">{{ toast }}</div>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { complianceApi, type Complaint } from '../api/compliance'
import { useToast } from '../composables/useToast'
import { formatServerTime } from '../utils/time'

const form = ref({ type: 'ai_content', description: '' })
const list = ref<Complaint[]>([])
const submitting = ref(false)
const { toast, showToast } = useToast()

onMounted(async () => {
  try {
    const res = await complianceApi.listMyComplaints()
    list.value = res.data.items || []
  } catch { showToast('加载记录失败') }
})

async function submit() {
  if (!form.value.description.trim()) {
    showToast('请填写描述')
    return
  }
  submitting.value = true
  try {
    await complianceApi.createComplaint(form.value.type, form.value.description)
    showToast('已提交，我们将尽快处理')
    form.value.description = ''
    const res = await complianceApi.listMyComplaints()
    list.value = res.data.items || []
  } catch {
    showToast('提交失败')
  }
  submitting.value = false
}

function typeLabel(t: string): string {
  return { ai_content: 'AI 内容', account: '账号申诉', privacy: '隐私问题', other: '其他' }[t] || t
}
function statusLabel(s: string): string {
  return { pending: '待处理', processing: '处理中', resolved: '已解决', rejected: '已驳回' }[s] || s
}
</script>

<style scoped>
.complaint-page { display: flex; align-items: center; justify-content: center; min-height: 100vh; min-height: 100dvh; background: var(--color-bg); padding: calc(20px + var(--safe-top, 0px)) var(--space-4) calc(20px + var(--safe-bottom, 0px)); }
.card { width: 100%; max-width: 500px; background: var(--color-card); border-radius: var(--radius-lg); padding: 28px; box-shadow: var(--shadow-pop); margin: auto; }
.header-bar { display: flex; align-items: center; margin-bottom: var(--space-5); }
.back-btn { width: 36px; height: 36px; border-radius: 50%; background: var(--surface-2); font-size: var(--font-title3); color: var(--color-text-secondary); }
h1 { flex: 1; text-align: center; font-size: var(--font-title2); color: var(--color-text); }
.section { border-top: 1px solid var(--color-border); padding-top: var(--space-5); margin-top: var(--space-4); }
.section h2 { font-size: var(--font-subhead); margin: 0 0 var(--space-4); color: var(--color-text); }
.form-group { margin-bottom: var(--space-4); }
label { display: block; margin-bottom: var(--space-2); font-weight: var(--weight-semibold); font-size: var(--font-subhead); color: var(--color-text); }
select, textarea { width: 100%; padding: var(--space-3) var(--space-4); border: 1px solid var(--color-border-input); border-radius: 12px; font-size: var(--font-subhead); background: var(--color-card); color: var(--color-text); box-sizing: border-box; font-family: inherit; transition: border-color var(--dur-fast), box-shadow var(--dur-fast); }
select:focus, textarea:focus { border-color: var(--color-primary); box-shadow: 0 0 0 3px var(--color-primary-soft); }
textarea { resize: vertical; }
.hint { font-size: var(--font-caption); color: var(--color-text-muted); margin-top: var(--space-3); }
.submit-btn { width: 100%; min-height: 48px; padding: var(--space-3); background: var(--color-primary-btn); color: #fff; border-radius: 25px; font-size: var(--font-subhead); font-weight: var(--weight-semibold); transition: background var(--dur-fast), transform var(--dur-fast); }
@media (hover: hover) {
  .submit-btn:hover { background: var(--color-primary-strong); }
}
.submit-btn:active:not(:disabled) { transform: scale(0.99); }
.submit-btn:disabled { opacity: 0.6; }
.empty { color: var(--color-text-muted); text-align: center; padding: var(--space-5); }
.complaint-item { border: 1px solid var(--color-border); border-radius: 12px; padding: var(--space-4); margin-bottom: var(--space-3); }
.c-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: var(--space-2); }
.c-type { font-size: var(--font-footnote); color: var(--color-primary); font-weight: var(--weight-semibold); }
.c-status { font-size: var(--font-caption); padding: 3px var(--space-3); border-radius: 20px; background: var(--surface-3); color: var(--text-muted); }
.c-status.pending { background: var(--color-primary-soft); color: var(--color-primary); }
.c-status.processing { background: var(--surface-3); color: var(--color-text-soft); }
.c-status.resolved { background: var(--color-primary-soft); color: var(--color-primary); }
.c-status.rejected { background: var(--color-danger-soft); color: var(--color-danger); }
.c-desc { font-size: var(--font-subhead); color: var(--color-text); margin-bottom: var(--space-2); line-height: 1.5; }
.c-reply { font-size: var(--font-footnote); color: var(--color-text-soft); background: var(--surface-2); border-left: 3px solid var(--color-primary); padding: var(--space-2) var(--space-3); border-radius: 8px; margin-bottom: var(--space-2); }
.c-time { font-size: var(--font-tag); color: var(--color-text-muted); }
.toast { position: fixed; top: 30px; left: 50%; transform: translateX(-50%); background: var(--color-text); color: var(--color-card); padding: var(--space-3) var(--space-5); border-radius: 25px; z-index: 9999; }
</style>
