<template>
  <div class="groups-page">
    <div class="groups-container">
      <div class="header-bar">
        <h1>群聊</h1>
        <button class="add-btn" @click="openCreate">+ 创建群聊</button>
      </div>

      <!-- 骨架屏复用群列表的「整块卡片 + 行」结构，加载切换时高度/形状一致，不会「从下跳到上」 -->
      <div v-if="loading" class="group-list" aria-hidden="true">
        <div v-for="i in 4" :key="i" class="group-item">
          <div class="skel-circle" style="width: 48px; height: 48px;"></div>
          <div class="skel-lines">
            <div class="skel-bar" style="width: 44%"></div>
            <div class="skel-bar skel-sm" style="width: 62%"></div>
          </div>
        </div>
      </div>
      <div v-else-if="!groups.length" class="empty">
        还没有群聊
        <div class="empty-hint">点右上角「创建群聊」，选一个角色组建你的群吧</div>
      </div>

      <!-- 微信群样式群列表（与骨架屏/空状态互斥，避免加载中残留旧列表） -->
      <div v-else class="group-list">
        <div v-for="g in groups" :key="g.id" class="group-item" :class="{ pinned: !!g.pinned_at }"
          @click="onGroupClick(g)"
          @contextmenu.prevent="openGroupMenu(g, $event.clientX, $event.clientY)"
          @touchstart="onGroupTouchStart(g, $event)"
          @touchend="onGroupTouchCancel"
          @touchmove="onGroupTouchCancel"
          @touchcancel="onGroupTouchCancel"
        >
          <div class="group-avatar-wrap">
            <div class="group-avatar" :style="avatarStyle(g)">{{ avatarText(g) }}</div>
            <!-- 未读数字胶囊：贴群头像右上角 -->
            <iOSBadge :count="unread.count(g.id)" class="group-badge" />
          </div>
          <div class="group-info">
            <div class="group-name">{{ groupName(g) }}</div>
            <div class="group-last">{{ lastMessageText(g) }}</div>
          </div>
          <div class="group-side">
            <div class="group-time">{{ timeText(g.last_message?.created_at) }}</div>
          </div>
        </div>
      </div>
    </div>

    <!-- 长按群聊弹出的菜单（竖排毛玻璃、无图标，样式对齐聊天长按菜单） -->
    <div v-if="groupMenu.show" class="pin-menu-mask" @click="closeGroupMenu" @contextmenu.prevent="closeGroupMenu">
      <div class="pin-menu" :style="{ left: groupMenu.x + 'px', top: groupMenu.y + 'px' }" @click.stop>
        <div class="pin-menu-name">{{ groupMenu.room ? groupName(groupMenu.room) : '' }}</div>
        <div class="pin-menu-item" @click="togglePin(groupMenu.room!)">
          {{ groupMenu.room?.pinned_at ? '取消置顶' : '置顶' }}
        </div>
        <div class="pin-menu-item" @click="renameGroup(groupMenu.room!)">编辑</div>
        <div class="pin-menu-item danger" @click="removeGroup(groupMenu.room!)">删除</div>
      </div>
    </div>

    <!-- 群聊重命名对话框 -->
    <div v-if="renameTarget" class="dialog-overlay" @click.self="renameTarget = null">
      <div class="rename-dialog">
        <h3>修改群名称</h3>
        <input v-model="renameValue" class="rename-input" maxlength="30" placeholder="输入新的群名称" @keydown.enter="confirmRename" />
        <div class="rename-actions">
          <button class="btn-cancel" @click="renameTarget = null">取消</button>
          <button class="btn-confirm" :disabled="!renameValue.trim()" @click="confirmRename">保存</button>
        </div>
      </div>
    </div>

    <!-- 创建群聊：选择角色 -->
    <div v-if="showCreate" class="dialog-overlay" @click.self="showCreate = false">
      <div class="dialog">
        <h3>创建群聊</h3>
        <p class="dialog-hint">勾选一位或多位角色，拉他们进群（发一句话，通常由最合适的人设角色回复）</p>
        <div v-if="!characters.length" class="empty-hint">还没有角色，请先到「角色管理」创建角色</div>
        <div class="char-list">
          <div v-for="c in characters" :key="c.id" class="char-item" :class="{ selected: isSelected(c.id) }" @click="toggleSelect(c.id)">
            <div class="char-avatar" :style="charAvatarStyle(c)">{{ charAvatarText(c) }}</div>
            <div class="char-info">
              <div class="char-name">{{ c.name }}</div>
              <div class="char-hint">{{ c.identity }}</div>
            </div>
            <span class="check" :class="{ on: isSelected(c.id) }">{{ isSelected(c.id) ? '✓' : '' }}</span>
          </div>
        </div>
        <div class="dialog-actions">
          <button class="btn-cancel" @click="showCreate = false">取消</button>
          <button class="btn-confirm" :disabled="!selectedIds.length || creating" @click="confirmCreate">{{ creating ? '创建中...' : `创建（已选 ${selectedIds.length}）` }}</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted, onUnmounted } from 'vue'
import { useRouter } from 'vue-router'
import { roomsApi } from '../api/rooms'
import { useCharactersStore } from '../stores/characters'
import { useUnreadStore } from '../stores/unread'
import iOSBadge from '../components/common/iOSBadge.vue'
import { useToast } from '../composables/useToast'
import { showConfirm } from '../composables/useConfirmDialog'
import { resolveAssetUrl } from '../api/client'
import type { Room, Character } from '../types'

const router = useRouter()
const charactersStore = useCharactersStore()
const unread = useUnreadStore()
const characters = ref<Character[]>([])

const groups = ref<Room[]>([])
const loading = ref(true)
const showCreate = ref(false)
const { showToast } = useToast()

onMounted(async () => {
  try {
    // 并行加载群聊 + 角色（原串行要等两个请求之和，并行更快；角色失败不拖累群列表）
    const [res] = await Promise.all([
      roomsApi.listGroups(),
      charactersStore.fetchCharacters().catch(() => { /* 角色加载失败不阻塞群列表 */ }),
    ])
    groups.value = Array.isArray(res.data) ? res.data : []
    characters.value = charactersStore.characters || []
  } catch {
    showToast('加载群聊失败')
  } finally {
    loading.value = false
  }
})

// 群名：显式群名优先，否则用绑定角色名
function groupName(g: Room): string {
  if (g.name) return g.name
  return g.character?.name || `群聊(${g.id})`
}

function avatarStyle(g: Room) {
  const url = g.avatar_url || g.characters?.[0]?.avatar_url || g.character?.avatar_url
  if (url) return { backgroundImage: `url('${resolveAssetUrl('/uploads/avatars/' + url)}')`, backgroundSize: 'cover', backgroundPosition: 'center' }
  return {}
}

function avatarText(g: Room) {
  if (g.avatar_url || g.characters?.[0]?.avatar_url || g.character?.avatar_url) return ''
  return (groupName(g) || '群').slice(0, 1)
}

function lastMessageText(g: Room): string {
  const lm = g.last_message
  if (!lm) return '还没有聊天记录'
  const prefix = lm.role === 'assistant'
    ? (g.character?.name || 'AI') + '：'
    : '我：'
  const body = lm.image_url ? '[图片]' : (lm.content || '')
  return prefix + body
}

function timeText(iso?: string): string {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  const now = new Date()
  const sameDay = d.toDateString() === now.toDateString()
  const yesterday = new Date(now.getTime() - 86400000)
  if (sameDay) return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
  if (d.toDateString() === yesterday.toDateString()) return '昨天'
  return `${d.getMonth() + 1}/${d.getDate()}`
}

function charAvatarStyle(c: Character) {
  if (c.avatar_url) return { backgroundImage: `url('${resolveAssetUrl('/uploads/avatars/' + c.avatar_url)}')`, backgroundSize: 'cover', backgroundPosition: 'center' }
  return {}
}

function charAvatarText(c: Character) {
  return c.avatar_url ? '' : (c.name || '?').slice(0, 1)
}

function enterGroup(g: Room) {
  router.push(`/chat/${g.id}`)
}

// ===== 长按群聊弹菜单（置顶/编辑/删除）：竖排毛玻璃、无图标，交互与首页角色菜单一致 =====
const groupMenu = ref<{ show: boolean; x: number; y: number; room: Room | null }>({
  show: false, x: 0, y: 0, room: null,
})
let groupMenuOpenedAt = 0
let groupLongPressFired = false
let groupPressTimer: number | undefined

function openGroupMenu(g: Room, cx: number, cy: number) {
  if (groupMenu.value.show && groupMenu.value.room?.id === g.id) return
  groupMenu.value = {
    show: true,
    x: Math.max(8, Math.min(cx, window.innerWidth - 180)),
    y: Math.max(8, Math.min(cy, window.innerHeight - 200)),
    room: g,
  }
  groupMenuOpenedAt = Date.now()
}

function closeGroupMenu() {
  // 弹出后 350ms 内的 click（触摸合成的那次）不关闭
  if (Date.now() - groupMenuOpenedAt < 350) return
  groupMenu.value.show = false
}

function onGroupTouchStart(g: Room, e: TouchEvent) {
  groupLongPressFired = false
  const t = e.touches[0]
  if (!t) return
  const cx = t.clientX
  const cy = t.clientY
  groupPressTimer = window.setTimeout(() => {
    groupLongPressFired = true
    openGroupMenu(g, cx, cy)
    navigator.vibrate?.(30)
  }, 500)
}

function onGroupTouchCancel() {
  if (groupPressTimer != null) {
    window.clearTimeout(groupPressTimer)
    groupPressTimer = undefined
  }
}

function onGroupClick(g: Room) {
  // 长按弹菜单后的合成 click 不当作点击进群聊
  if (groupLongPressFired) {
    groupLongPressFired = false
    return
  }
  enterGroup(g)
}

async function togglePin(g: Room) {
  groupMenu.value.show = false
  if (!g) return
  const target = !g.pinned_at
  try {
    await roomsApi.pin(g.id, target)
    // 乐观更新：置顶项立即上浮（后端列表已按置顶在前排序）
    g.pinned_at = target ? new Date().toISOString() : null
    const others = groups.value.filter((x) => x.id !== g.id)
    groups.value = target ? [g, ...others] : [...others, g]
    showToast(target ? `已置顶「${groupName(g)}」` : `已取消置顶「${groupName(g)}」`)
  } catch {
    showToast('操作失败，请重试')
  }
}

// 编辑：群聊重命名
const renameTarget = ref<Room | null>(null)
const renameValue = ref('')

function renameGroup(g: Room) {
  groupMenu.value.show = false
  if (!g) return
  renameTarget.value = g
  renameValue.value = g.name || ''
}

async function confirmRename() {
  const g = renameTarget.value
  if (!g || !renameValue.value.trim()) return
  try {
    await roomsApi.updateProfile(g.id, { name: renameValue.value.trim() })
    g.name = renameValue.value.trim()
    renameTarget.value = null
    showToast('已保存')
  } catch {
    showToast('保存失败，请重试')
  }
}

// 删除：硬删除群聊及全部记录（二次确认）
async function removeGroup(g: Room) {
  groupMenu.value.show = false
  if (!g) return
  showConfirm({
    title: '删除群聊',
    message: `确定删除群聊「${groupName(g)}」吗？\n聊天记录将一并删除，不可恢复。`,
    confirmText: '删除',
    cancelText: '取消',
    onConfirm: async () => {
      try {
        await roomsApi.delete(g.id)
        groups.value = groups.value.filter((x) => x.id !== g.id)
        showToast('已删除群聊')
      } catch {
        showToast('删除失败，请重试')
      }
    },
  })
}

onUnmounted(() => {
  if (groupPressTimer != null) window.clearTimeout(groupPressTimer)
})

function openCreate() {
  selectedIds.value = []
  showCreate.value = true
}

// 创建群：可多选角色，一次拉入多个 AI 成员
const selectedIds = ref<number[]>([])
const creating = ref(false) // 创建防抖锁，防快速双击重复建群

function isSelected(id: number): boolean {
  return selectedIds.value.includes(id)
}

function toggleSelect(id: number) {
  const i = selectedIds.value.indexOf(id)
  if (i >= 0) selectedIds.value.splice(i, 1)
  else selectedIds.value.push(id)
}

async function confirmCreate() {
  if (!selectedIds.value.length || creating.value) return
  creating.value = true
  const first = characters.value.find((c) => c.id === selectedIds.value[0])
  try {
    const res = await roomsApi.create({
      type: 'group',
      name: (first?.name || '我的群') + '的群',
      character_ids: selectedIds.value,
    })
    const id = res.data?.data?.id
    showCreate.value = false
    if (id) {
      router.push(`/chat/${id}`)
    } else {
      await refresh()
    }
  } catch {
    showToast('创建群聊失败，请重试')
  } finally {
    creating.value = false
  }
}

async function refresh() {
  try {
    const res = await roomsApi.listGroups()
    groups.value = Array.isArray(res.data) ? res.data : []
  } catch { showToast('刷新失败') }
}
</script>

<style scoped>
.groups-page { height: 100vh; height: 100dvh; overflow-y: auto; -webkit-overflow-scrolling: touch; background: var(--color-bg); padding: 0 var(--space-4) calc(76px + var(--safe-bottom, 0px)); box-sizing: border-box; }
.groups-container { width: 100%; max-width: 640px; margin: 0 auto; }
/* 标题栏固定顶部（微信式），内容加载不再引起跳动 */
.header-bar { position: sticky; top: 0; z-index: 10; display: flex; align-items: center; gap: var(--space-3); margin-bottom: var(--space-4); padding: calc(6px + var(--safe-top, 0px)) 0 var(--space-3); background: var(--color-bg); }
.back-btn { width: 36px; height: 36px; border-radius: 50%; background: var(--color-card); font-size: var(--font-title3); color: var(--color-text-secondary); border: 1px solid var(--color-border); cursor: pointer; transition: background var(--dur-fast); }
@media (hover: hover) {
  .back-btn:hover { background: var(--surface-3); }
  .back-btn:hover { background: var(--surface-3); }
}
h1 { flex: 1; font-size: var(--font-title2); margin: 0; color: var(--color-text); }
.add-btn { min-height: 40px; padding: var(--space-2) var(--space-4); border-radius: 20px; background: var(--color-primary-btn); color: #fff; font-size: var(--font-subhead); border: none; cursor: pointer; transition: background var(--dur-fast), transform var(--dur-fast); }
@media (hover: hover) {
  .add-btn:hover { background: var(--color-primary-strong); }
}
.add-btn:active { transform: scale(0.97); }
.loading, .empty { text-align: center; padding: 60px var(--space-5); color: var(--color-text-muted); font-size: var(--font-subhead); }
.empty-hint { font-size: var(--font-footnote); color: var(--color-text-muted); margin-top: var(--space-2); }

/* 微信群列表样式 */
.group-list { display: flex; flex-direction: column; background: var(--color-card); border-radius: var(--radius-lg); border: 1px solid var(--color-border); overflow: hidden; }
.group-item { display: flex; align-items: center; gap: var(--space-4); padding: var(--space-4); cursor: pointer; transition: background var(--dur-fast); user-select: none; -webkit-user-select: none; -webkit-touch-callout: none; }
.group-item + .group-item { border-top: 1px solid var(--color-border); }
.group-item.pinned { box-shadow: inset 3px 0 0 0 var(--color-primary); }

/* 长按群聊菜单：竖排毛玻璃、无图标（样式对齐聊天长按菜单） */
.pin-menu-mask { position: fixed; inset: 0; z-index: 300; }
.pin-menu { position: fixed; min-width: 168px; background: var(--color-glass-strong); backdrop-filter: blur(16px) saturate(1.4); -webkit-backdrop-filter: blur(16px) saturate(1.4); border: 1px solid var(--color-border); border-radius: 14px; box-shadow: var(--shadow-pop); padding: var(--space-2); animation: pin-pop var(--dur-fast) var(--ease-ios); }
@keyframes pin-pop { from { opacity: 0; transform: scale(0.92); } to { opacity: 1; transform: scale(1); } }
.pin-menu-name { font-size: var(--font-caption); color: var(--color-text-muted); padding: var(--space-2) var(--space-3) var(--space-1); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 220px; }
.pin-menu-item { padding: var(--space-3) var(--space-4); border-radius: 10px; font-size: var(--font-subhead); color: var(--color-text); cursor: pointer; white-space: nowrap; }
@media (hover: hover) {
  .pin-menu-item:hover { background: var(--surface-3); }
}
.pin-menu-item:active { background: var(--surface-3); }
.pin-menu-item.danger { color: var(--color-danger); }

/* 群聊重命名对话框 */
.rename-dialog { background: var(--color-glass-strong); backdrop-filter: blur(16px) saturate(1.4); -webkit-backdrop-filter: blur(16px) saturate(1.4); border-radius: 20px; padding: var(--space-5); box-shadow: var(--shadow-pop); min-width: 280px; }
.rename-dialog h3 { font-size: var(--font-headline); margin-bottom: var(--space-4); color: var(--color-text); }
.rename-input { width: 100%; min-height: var(--tap-min); padding: var(--space-3) var(--space-4); border: 1px solid var(--color-border-input); border-radius: 12px; font-size: var(--font-subhead); background: var(--surface-2); color: var(--color-text); box-sizing: border-box; outline: none; transition: border-color var(--dur-fast), box-shadow var(--dur-fast); }
.rename-input:focus { border-color: var(--color-primary); box-shadow: 0 0 0 3px var(--color-primary-soft); }
.rename-actions { display: flex; gap: var(--space-3); justify-content: flex-end; margin-top: var(--space-4); }
.rename-actions button { min-height: 40px; padding: var(--space-2) var(--space-5); border-radius: 18px; font-size: var(--font-subhead); border: none; cursor: pointer; }
.rename-actions .btn-cancel { background: var(--surface-3); color: var(--color-text-secondary); }
.rename-actions .btn-confirm { background: var(--color-primary-btn); color: #fff; font-weight: var(--weight-semibold); }
.rename-actions .btn-confirm:disabled { opacity: 0.5; cursor: not-allowed; }
@media (hover: hover) {
  .group-item:hover { background: var(--surface-2); }
}
.group-item:active { background: var(--surface-3); }
.group-avatar-wrap { position: relative; flex-shrink: 0; }
.group-avatar { width: 48px; height: 48px; border-radius: 50%; background: var(--color-primary-soft); display: flex; align-items: center; justify-content: center; font-size: var(--font-title3); color: var(--color-primary); flex-shrink: 0; overflow: hidden; }
/* 数字胶囊贴群头像右上角 */
.group-badge { top: -5px; right: -7px; }
.group-info { flex: 1; min-width: 0; }
.group-name { font-size: var(--font-body); font-weight: var(--weight-semibold); color: var(--color-text); }
.group-last { font-size: var(--font-footnote); color: var(--color-text-muted); margin-top: 3px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.group-side { display: flex; flex-direction: column; align-items: flex-end; gap: var(--space-2); flex-shrink: 0; }
.group-time { font-size: var(--font-tag); color: var(--color-text-muted); }

.dialog-overlay { position: fixed; inset: 0; background: rgba(0,0,0,0.3); display: flex; align-items: center; justify-content: center; z-index: 100; }
.dialog { background: var(--color-card); border-radius: var(--radius-lg); padding: var(--space-5) var(--space-5) var(--space-4); width: 460px; max-width: 90vw; max-height: 85vh; display: flex; flex-direction: column; box-shadow: var(--shadow-pop); }
.dialog h3 { margin: 0 0 var(--space-2); font-size: var(--font-headline); color: var(--color-text); }
.dialog-hint { margin: 0 0 var(--space-4); font-size: var(--font-footnote); color: var(--color-text-muted); }
.char-list { overflow-y: auto; flex: 1; }
.char-item { display: flex; align-items: center; gap: var(--space-3); padding: var(--space-3) var(--space-2); border-radius: 10px; cursor: pointer; }
@media (hover: hover) {
  .char-item:hover { background: var(--surface-2); }
}
.char-item.selected { background: var(--color-primary-soft); }
.check { width: 20px; height: 20px; border-radius: 50%; border: 1.5px solid var(--line); display: flex; align-items: center; justify-content: center; font-size: var(--font-caption); color: #fff; flex-shrink: 0; transition: background var(--dur-fast), border-color var(--dur-fast); }
.check.on { background: var(--color-primary); border-color: var(--color-primary); }
.char-avatar { width: 42px; height: 42px; border-radius: 50%; background: var(--color-primary-soft); display: flex; align-items: center; justify-content: center; font-size: var(--font-headline); color: var(--color-primary); flex-shrink: 0; overflow: hidden; }
.char-info { flex: 1; min-width: 0; }
.char-name { font-size: var(--font-subhead); font-weight: var(--weight-semibold); color: var(--color-text); }
.char-hint { font-size: var(--font-caption); color: var(--color-text-muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.arrow { font-size: var(--font-headline); color: var(--color-text-muted); }
.dialog-actions { display: flex; justify-content: flex-end; gap: var(--space-3); margin-top: var(--space-4); }
.btn-cancel { min-height: 40px; padding: var(--space-2) var(--space-5); border-radius: 20px; background: var(--surface-3); color: var(--color-text-secondary); font-size: var(--font-subhead); border: none; cursor: pointer; transition: background var(--dur-fast); }
@media (hover: hover) {
  .btn-cancel:hover { background: var(--line); }
}
.btn-confirm { min-height: 40px; padding: var(--space-2) var(--space-5); border-radius: 20px; background: var(--color-primary-btn); color: #fff; font-size: var(--font-subhead); border: none; cursor: pointer; transition: background var(--dur-fast), transform var(--dur-fast); }
@media (hover: hover) {
  .btn-confirm:hover { background: var(--color-primary-strong); }
}
.btn-confirm:active:not(:disabled) { transform: scale(0.98); }
.btn-confirm:disabled { opacity: 0.5; cursor: not-allowed; }
</style>
