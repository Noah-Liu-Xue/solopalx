<template>
  <div class="admin-page">
    <div class="admin-header">
      <button class="back-btn" @click="$router.push('/')">←</button>
      <h1>管理后台</h1>
      <div class="admin-tag">Admin</div>
    </div>

    <!-- Tab 切换 -->
    <div class="tabs">
      <button :class="['tab', tab === 'overview' && 'active']" @click="tab = 'overview'">概览</button>
      <button :class="['tab', tab === 'users' && 'active']" @click="switchUsers()">用户</button>
      <button :class="['tab', tab === 'logs' && 'active']" @click="switchLogs()">审计日志</button>
      <button :class="['tab', tab === 'compliance' && 'active']" @click="switchCompliance()">合规</button>
    </div>

    <!-- 概览 -->
    <div v-if="tab === 'overview'" class="panel">
      <div v-if="loadingStats" class="loading">加载中...</div>
      <div v-else class="stats-grid">
        <div class="stat-card"><div class="stat-num">{{ stats.total_users }}</div><div class="stat-label">总用户</div></div>
        <div class="stat-card"><div class="stat-num">{{ stats.total_messages }}</div><div class="stat-label">总消息</div></div>
        <div class="stat-card"><div class="stat-num">{{ stats.total_characters }}</div><div class="stat-label">角色</div></div>
        <div class="stat-card"><div class="stat-num">{{ stats.total_rooms }}</div><div class="stat-label">会话</div></div>
        <div class="stat-card"><div class="stat-num">{{ stats.total_chapters }}</div><div class="stat-label">故事章节</div></div>
        <div class="stat-card"><div class="stat-num">{{ stats.total_api_keys }}</div><div class="stat-label">已配 Key</div></div>
        <div class="stat-card"><div class="stat-num">{{ stats.today_users }}</div><div class="stat-label">今日新增用户</div></div>
        <div class="stat-card"><div class="stat-num">{{ stats.today_messages }}</div><div class="stat-label">今日消息</div></div>
        <div class="stat-card"><div class="stat-num">{{ stats.banned_users }}</div><div class="stat-label">封禁用户</div></div>
      </div>
      <button class="primary-btn" @click="switchUsers()">管理用户 →</button>
    </div>

    <!-- 用户列表 -->
    <div v-if="tab === 'users'" class="panel">
      <div class="search-bar">
        <input v-model="keyword" placeholder="搜索用户名 / 昵称" @keyup.enter="loadUsers(1)" />
        <button class="small-btn" @click="loadUsers(1)">搜索</button>
      </div>
      <div v-if="loadingUsers" class="loading">加载中...</div>
      <div v-else-if="!users.length" class="empty">暂无用户</div>
      <div v-else class="user-list">
        <div v-for="u in users" :key="u.id" class="user-row" @click="viewUser(u.id)">
          <div class="user-avatar">{{ (u.nickname || u.username).slice(0, 1) }}</div>
          <div class="user-info">
            <div class="user-name">
              {{ u.nickname || u.username }}
              <span v-if="u.role === 'admin'" class="badge admin">管理员</span>
              <span v-if="u.is_banned" class="badge banned">已封禁</span>
            </div>
            <div class="user-sub">@{{ u.username }} · {{ u.message_count }} 条消息</div>
          </div>
          <span class="arrow">›</span>
        </div>
      </div>
      <div class="pager">
        <button class="small-btn" :disabled="page <= 1" @click="loadUsers(page - 1)">上一页</button>
        <span class="page-info">{{ page }} / {{ totalPages || 1 }}</span>
        <button class="small-btn" :disabled="page >= totalPages" @click="loadUsers(page + 1)">下一页</button>
      </div>
    </div>

    <!-- 用户详情弹层 -->
    <div v-if="detailUser" class="detail-mask" @click.self="detailUser = null">
      <div class="detail-card">
        <div class="detail-header">
          <div class="user-avatar big">{{ (detailUser.nickname || detailUser.username).slice(0, 1) }}</div>
          <div>
            <div class="user-name">{{ detailUser.nickname || detailUser.username }}</div>
            <div class="user-sub">@{{ detailUser.username }} · ID {{ detailUser.id }}</div>
          </div>
          <button class="close-btn" @click="detailUser = null">✕</button>
        </div>
        <div class="detail-body">
          <div class="detail-row"><span>角色</span><span>{{ detailUser.role }}</span></div>
          <div class="detail-row"><span>状态</span><span>{{ detailUser.is_banned ? '已封禁' : '正常' }}</span></div>
          <div class="detail-row"><span>消息数</span><span>{{ detailUser.message_count }}</span></div>
          <div class="detail-row"><span>角色数</span><span>{{ detailUser.character_count }}</span></div>
          <div class="detail-row"><span>会话数</span><span>{{ detailUser.room_count }}</span></div>
          <div class="detail-row"><span>API Key</span><span>{{ detailUser.api_key_hint || '未设置' }}</span></div>
          <div class="detail-row"><span>注册时间</span><span>{{ formatServerTime(detailUser.created_at) }}</span></div>
          <div v-if="detailUser.characters.length" class="detail-chars">
            <div class="detail-label">角色列表</div>
            <div v-for="c in detailUser.characters" :key="c.id" class="char-tag">
              {{ c.name }}（{{ c.identity }}）<span v-if="!c.is_active" class="muted">已删除</span>
            </div>
          </div>
        </div>
        <div class="detail-actions">
          <button class="primary-btn" @click="toggleBan(detailUser)">{{ detailUser.is_banned ? '解封' : '封禁' }}</button>
          <button class="danger-btn" @click="confirmDelete(detailUser)">删除</button>
        </div>
      </div>
    </div>

    <!-- 审计日志 -->
    <div v-if="tab === 'logs'" class="panel">
      <div v-if="loadingLogs" class="loading">加载中...</div>
      <div v-else-if="!logs.length" class="empty">暂无日志</div>
      <div v-else class="log-list">
        <div v-for="l in logs" :key="l.id" class="log-row">
          <div class="log-action">{{ actionLabel(l.action) }}</div>
          <div class="log-meta">
            {{ l.admin_username }} · {{ l.target_type }} {{ l.target_id || '' }} · {{ formatServerTime(l.created_at) }}
          </div>
        </div>
      </div>
      <div class="pager">
        <button class="small-btn" :disabled="logPage <= 1" @click="loadLogs(logPage - 1)">上一页</button>
        <span class="page-info">{{ logPage }}</span>
        <button class="small-btn" @click="loadLogs(logPage + 1)">下一页</button>
      </div>
    </div>

    <!-- 合规 -->
    <div v-if="tab === 'compliance'" class="panel">
      <div v-if="loadingCompliance" class="loading">加载中...</div>
      <template v-else>
        <h3 class="section-title">合规信息</h3>
        <div class="compliance-info">
          <div class="c-row"><span>应用名称</span><span>{{ compliance.app_name }}</span></div>
          <div class="c-row"><span>数据存储</span><span>{{ compliance.data_location }}</span></div>
          <div class="c-row"><span>内容审核</span><span>{{ compliance.moderation_enabled ? '已启用' : '未启用' }}</span></div>
          <div class="c-row"><span>AI 语义审核</span><span>{{ compliance.ai_moderation_enabled ? '已启用' : '关闭' }}</span></div>
          <div class="c-row"><span>违规封禁阈值</span><span>{{ compliance.violation_ban_threshold }} 次</span></div>
          <div class="c-row" v-for="m in compliance.ai_models" :key="m.provider">
            <span>模型 {{ m.provider }}</span><span>{{ m.model }}（备案号：{{ m.filing_no || '待登记' }}）</span>
          </div>
          <div class="c-row"><span>算法备案号</span><span>{{ compliance.algorithm_filing_no || '待备案' }}</span></div>
        </div>
        <p class="c-note">注：调用已备案大模型 API 需完成大模型登记；具有舆论属性时需完成算法备案。请通过主管部门系统填报。</p>

        <h3 class="section-title">违规记录</h3>
        <div v-if="!violations.length" class="empty">暂无违规记录</div>
        <div v-else class="v-list">
          <div v-for="v in violations" :key="v.user_id" class="v-row">
            <div class="v-user">{{ v.username || ('用户' + v.user_id) }}</div>
            <div class="v-count">违规 {{ v.total_violations }} 次</div>
            <button v-if="v.is_banned" class="small-btn" @click="unban(v.user_id)">解封</button>
            <span v-else class="muted">正常</span>
          </div>
        </div>

        <h3 class="section-title">投诉与申诉</h3>
        <div v-if="!complaints.length" class="empty">暂无投诉</div>
        <div v-else class="c-list">
          <div v-for="c in complaints" :key="c.id" class="c-item">
            <div class="c-head">
              <span class="c-type">{{ c.type }}</span>
              <span class="c-status">{{ c.status }}</span>
            </div>
            <div class="c-desc">{{ c.description }}</div>
            <div class="c-user">{{ c.username }} · {{ formatServerTime(c.created_at) }}</div>
            <div v-if="c.status === 'pending'" class="c-actions">
              <button class="small-btn" @click="resolveComplaint(c.id, 'resolved')">标记已解决</button>
              <button class="small-btn" @click="resolveComplaint(c.id, 'rejected')">驳回</button>
            </div>
          </div>
        </div>
      </template>
    </div>
    <div v-if="toast" class="toast">{{ toast }}</div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { adminApi, type AdminStats, type AdminUserItem, type AdminUserDetail, type AdminAuditLogItem, type ViolationItem, type AdminComplaintItem, type ComplianceInfo } from '../api/admin'
import { formatServerTime } from '../utils/time'
import { useToast } from '../composables/useToast'
import { showConfirm } from '../composables/useConfirmDialog'

const { toast, showToast } = useToast()

const tab = ref<'overview' | 'users' | 'logs' | 'compliance'>('overview')

const stats = ref<AdminStats>({
  total_users: 0, total_admins: 0, banned_users: 0, total_characters: 0,
  total_rooms: 0, total_messages: 0, total_chapters: 0, total_api_keys: 0,
  today_users: 0, today_messages: 0,
})
const loadingStats = ref(false)

const users = ref<AdminUserItem[]>([])
const loadingUsers = ref(false)
const page = ref(1)
const pageSize = 20
const totalUsers = ref(0)
const keyword = ref('')
const totalPages = computed(() => Math.max(1, Math.ceil(totalUsers.value / pageSize)))

const detailUser = ref<AdminUserDetail | null>(null)

const logs = ref<AdminAuditLogItem[]>([])
const loadingLogs = ref(false)
const logPage = ref(1)

// 合规
const compliance = ref<ComplianceInfo>({
  app_name: '', ai_models: [], algorithm_filing_no: '', security_assessment: '',
  data_location: '', moderation_enabled: true, ai_moderation_enabled: false,
  violation_ban_threshold: 10,
})
const violations = ref<ViolationItem[]>([])
const complaints = ref<AdminComplaintItem[]>([])
const loadingCompliance = ref(false)

const ACTION_LABELS: Record<string, string> = {
  view_stats: '查看统计', view_users: '查看用户列表', view_user: '查看用户详情',
  ban: '封禁用户', unban: '解封用户', change_role: '修改角色', delete_user: '删除用户',
}

function actionLabel(a: string) { return ACTION_LABELS[a] || a }

async function loadStats() {
  loadingStats.value = true
  try {
    const res = await adminApi.getStats()
    stats.value = res.data
  } catch { /* 403 等由路由守卫兜底 */ }
  loadingStats.value = false
}

async function loadUsers(p: number) {
  loadingUsers.value = true
  page.value = p
  try {
    const res = await adminApi.listUsers({ page: p, page_size: pageSize, keyword: keyword.value || undefined })
    users.value = res.data.items
    totalUsers.value = res.data.total
  } catch { /* ignore */ }
  loadingUsers.value = false
}

async function switchUsers() {
  tab.value = 'users'
  await loadUsers(1)
}

async function viewUser(id: number) {
  try {
    const res = await adminApi.getUserDetail(id)
    detailUser.value = res.data
  } catch { /* ignore */ }
}

async function toggleBan(u: AdminUserDetail) {
  const target = !u.is_banned
  showConfirm({
    title: target ? '封禁用户' : '解封用户',
    message: `确定要${target ? '封禁' : '解封'}用户 ${u.username} 吗？`,
    confirmText: target ? '封禁' : '解封',
    cancelText: '取消',
    onConfirm: async () => {
      try {
        await adminApi.banUser(u.id, target)
        u.is_banned = target
        loadStats()
      } catch (e: any) {
        showToast(e?.response?.data?.detail || '操作失败')
      }
    },
  })
}

async function confirmDelete(u: AdminUserDetail) {
  showConfirm({
    title: '删除用户',
    message: `确定要删除用户 ${u.username} 吗？（软删除，可恢复）`,
    confirmText: '删除',
    cancelText: '取消',
    onConfirm: async () => {
      try {
        await adminApi.deleteUser(u.id)
        detailUser.value = null
        loadUsers(page.value)
        loadStats()
      } catch (e: any) {
        showToast(e?.response?.data?.detail || '操作失败')
      }
    },
  })
}

async function loadLogs(p: number) {
  loadingLogs.value = true
  logPage.value = p
  try {
    const res = await adminApi.listAuditLogs({ page: p, page_size: 50 })
    logs.value = res.data.items
  } catch { /* ignore */ }
  loadingLogs.value = false
}

async function switchLogs() {
  tab.value = 'logs'
  await loadLogs(1)
}

async function switchCompliance() {
  tab.value = 'compliance'
  await loadCompliance()
}

async function loadCompliance() {
  loadingCompliance.value = true
  try {
    const [infoRes, vioRes, compRes] = await Promise.all([
      adminApi.getComplianceInfo(),
      adminApi.listViolations({ page: 1, page_size: 50 }),
      adminApi.listComplaints({ page: 1, page_size: 50 }),
    ])
    compliance.value = infoRes.data
    violations.value = vioRes.data.items
    complaints.value = compRes.data.items
  } catch { /* ignore */ }
  loadingCompliance.value = false
}

async function unban(userId: number) {
  try {
    await adminApi.unbanViolation(userId)
    await loadCompliance()
  } catch (e: any) {
    showToast(e?.response?.data?.detail || '操作失败')
  }
}

async function resolveComplaint(id: number, status: string) {
  try {
    await adminApi.resolveComplaint(id, status)
    await loadCompliance()
  } catch (e: any) {
    showToast(e?.response?.data?.detail || '操作失败')
  }
}

onMounted(loadStats)
</script>

<style scoped>
.admin-page { min-height: 100vh; min-height: 100dvh; background: var(--color-bg); padding: calc(16px + var(--safe-top, 0px)) var(--space-4) calc(16px + var(--safe-bottom, 0px)); max-width: 720px; margin: 0 auto; }
.admin-header { display: flex; align-items: center; gap: var(--space-3); margin-bottom: var(--space-4); }
.back-btn { width: 36px; height: 36px; border-radius: 50%; background: var(--surface-3); font-size: var(--font-headline); color: var(--color-text); cursor: pointer; transition: background var(--dur-fast); }
@media (hover: hover) {
  .back-btn:hover { background: var(--line); }
}
h1 { flex: 1; font-size: var(--font-title3); color: var(--color-text); }
.admin-tag { font-size: var(--font-caption); color: var(--color-primary); background: var(--color-primary-soft); padding: 3px var(--space-3); border-radius: 20px; font-weight: var(--weight-semibold); }

.tabs { display: flex; gap: var(--space-2); margin-bottom: var(--space-4); }
.tab { flex: 1; min-height: 44px; padding: var(--space-3); border-radius: 12px; border: 1px solid var(--color-border-input); background: var(--color-card); font-size: var(--font-subhead); cursor: pointer; color: var(--color-text-secondary); transition: background var(--dur-fast), border-color var(--dur-fast); }
@media (hover: hover) {
  .tab:hover { border-color: var(--color-primary); color: var(--color-primary); }
}
.tab.active { background: var(--color-primary-btn); color: #fff; border-color: var(--color-primary-btn); }

.panel { background: var(--color-card); border-radius: 16px; padding: var(--space-4); min-height: 200px; }
.loading, .empty { text-align: center; padding: 40px; color: var(--color-text-muted); font-size: var(--font-footnote); }

.stats-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: var(--space-3); }
.stat-card { background: var(--surface-2); border-radius: 12px; padding: var(--space-4); text-align: center; }
.stat-num { font-size: var(--font-title2); font-weight: var(--weight-bold); color: var(--color-text); }
.stat-label { font-size: var(--font-caption); color: var(--color-text-muted); margin-top: var(--space-1); }

.primary-btn { margin-top: var(--space-4); min-height: 44px; padding: var(--space-3) var(--space-5); background: var(--color-primary-btn); color: #fff; border-radius: 20px; font-size: var(--font-subhead); cursor: pointer; width: 100%; transition: background var(--dur-fast), transform var(--dur-fast); }
@media (hover: hover) {
  .primary-btn:hover { background: var(--color-primary-strong); }
}
.primary-btn:active { transform: scale(0.99); }
.danger-btn { min-height: 44px; padding: var(--space-3) var(--space-5); background: var(--color-danger); color: #fff; border-radius: 20px; font-size: var(--font-subhead); cursor: pointer; transition: filter var(--dur-fast), transform var(--dur-fast); }
@media (hover: hover) {
  .danger-btn:hover { filter: brightness(0.94); }
}
.danger-btn:active { transform: scale(0.99); }

.search-bar { display: flex; gap: var(--space-2); margin-bottom: var(--space-3); }
.search-bar input { flex: 1; padding: var(--space-3) var(--space-4); border: 1px solid var(--color-border-input); border-radius: 10px; font-size: var(--font-subhead); background: var(--color-card); color: var(--color-text); transition: border-color var(--dur-fast), box-shadow var(--dur-fast); }
.search-bar input:focus { border-color: var(--color-primary); box-shadow: 0 0 0 3px var(--color-primary-soft); }
.small-btn { min-height: 40px; padding: var(--space-2) var(--space-4); border-radius: 10px; border: 1px solid var(--color-border-input); background: var(--color-card); font-size: var(--font-footnote); cursor: pointer; color: var(--color-text); transition: background var(--dur-fast), border-color var(--dur-fast); }
@media (hover: hover) {
  .small-btn:hover:not(:disabled) { border-color: var(--color-primary); color: var(--color-primary); }
}
.small-btn:disabled { opacity: 0.5; cursor: not-allowed; }

.user-list { display: flex; flex-direction: column; gap: var(--space-2); }
.user-row { display: flex; align-items: center; gap: var(--space-3); padding: var(--space-3); border-radius: 12px; background: var(--surface-2); cursor: pointer; transition: var(--dur-fast); }
@media (hover: hover) {
  .user-row:hover { background: var(--surface-3); }
}
.user-avatar { width: 40px; height: 40px; border-radius: 50%; background: var(--surface-3); display: flex; align-items: center; justify-content: center; font-size: var(--font-headline); color: var(--color-text-secondary); flex-shrink: 0; }
.user-avatar.big { width: 56px; height: 56px; font-size: var(--font-title2); }
.user-info { flex: 1; min-width: 0; }
.user-name { font-size: var(--font-subhead); font-weight: var(--weight-semibold); display: flex; align-items: center; gap: var(--space-2); flex-wrap: wrap; color: var(--color-text); }
.user-sub { font-size: var(--font-caption); color: var(--color-text-muted); margin-top: 2px; }
.badge { font-size: var(--font-tag); padding: 2px var(--space-2); border-radius: 10px; }
.badge.admin { background: var(--color-primary-soft); color: var(--color-primary); }
.badge.banned { background: var(--color-danger-soft); color: var(--color-danger); }
.arrow { font-size: var(--font-headline); color: var(--color-text-muted); }

.pager { display: flex; align-items: center; justify-content: center; gap: var(--space-3); margin-top: var(--space-4); }
.page-info { font-size: var(--font-footnote); color: var(--color-text-secondary); }

.detail-mask { position: fixed; inset: 0; background: rgba(0,0,0,0.4); z-index: 300; display: flex; align-items: center; justify-content: center; padding: var(--space-5); }
.detail-card { background: var(--color-card); border-radius: 16px; padding: var(--space-5); width: 100%; max-width: 480px; max-height: 85vh; overflow-y: auto; }
.detail-header { display: flex; align-items: center; gap: var(--space-3); margin-bottom: var(--space-4); }
.detail-header .user-name { font-size: var(--font-headline); }
.close-btn { margin-left: auto; width: 32px; height: 32px; border-radius: 50%; background: var(--surface-3); color: var(--color-text); cursor: pointer; }
.detail-row { display: flex; justify-content: space-between; padding: var(--space-2) 0; border-bottom: 1px solid var(--color-border); font-size: var(--font-subhead); color: var(--color-text-secondary); }
.detail-label { font-size: var(--font-footnote); font-weight: var(--weight-semibold); color: var(--color-text); margin: var(--space-3) 0 var(--space-2); }
.char-tag { font-size: var(--font-footnote); color: var(--color-text-secondary); padding: var(--space-1) 0; }
.muted { color: var(--color-text-muted); }
.detail-actions { display: flex; gap: var(--space-3); margin-top: var(--space-4); }
.detail-actions .primary-btn, .detail-actions .danger-btn { width: auto; flex: 1; margin-top: 0; }

.log-list { display: flex; flex-direction: column; gap: var(--space-2); }
.log-row { padding: var(--space-3); border-radius: 10px; background: var(--surface-2); }
.log-action { font-size: var(--font-subhead); font-weight: var(--weight-semibold); color: var(--color-text); }
.log-meta { font-size: var(--font-caption); color: var(--color-text-muted); margin-top: 2px; }

.section-title { font-size: var(--font-subhead); margin: var(--space-4) 0 var(--space-3); color: var(--color-text); }
.compliance-info { background: var(--surface-2); border-radius: 12px; padding: var(--space-3); }
.c-row { display: flex; justify-content: space-between; padding: var(--space-2) 0; font-size: var(--font-footnote); color: var(--color-text-secondary); border-bottom: 1px solid var(--color-border); }
.c-row:last-child { border-bottom: none; }
.c-note { font-size: var(--font-tag); color: var(--color-text-muted); margin-top: var(--space-3); line-height: 1.5; }
.v-list, .c-list { display: flex; flex-direction: column; gap: var(--space-2); }
.v-row { display: flex; align-items: center; gap: var(--space-3); padding: var(--space-3); border-radius: 10px; background: var(--surface-2); }
.v-user { flex: 1; font-size: var(--font-subhead); font-weight: var(--weight-semibold); color: var(--color-text); }
.v-count { font-size: var(--font-caption); color: var(--color-danger); }
.c-item { padding: var(--space-3); border-radius: 10px; background: var(--surface-2); }
.c-head { display: flex; justify-content: space-between; margin-bottom: var(--space-2); }
.c-type { font-size: var(--font-caption); color: var(--color-primary); font-weight: var(--weight-semibold); }
.c-status { font-size: var(--font-tag); color: var(--color-text-muted); }
.c-desc { font-size: var(--font-footnote); color: var(--color-text); margin-bottom: var(--space-1); }
.c-user { font-size: var(--font-tag); color: var(--color-text-muted); }
.c-actions { display: flex; gap: var(--space-2); margin-top: var(--space-2); }

.toast { position: fixed; top: calc(30px + var(--safe-top, 0px)); left: 50%; transform: translateX(-50%); background: var(--text-strong); color: var(--surface); padding: var(--space-3) var(--space-5); border-radius: 10px; font-size: var(--font-footnote); z-index: 9999; box-shadow: var(--shadow-pop); }
</style>
