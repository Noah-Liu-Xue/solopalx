<template>
  <div class="home-layout">
    <!-- Left: Story Panel -->
    <div class="story-panel">
      <div class="panel-title" @click="$router.push('/stories')">
        <span class="dot"></span>我们的故事<span class="panel-arrow">›</span>
      </div>
      <div class="story-list">
        <div v-if="loading" class="loading">加载中...</div>
        <div v-else-if="!groups.length" class="empty">还没有故事，去聊出第一个吧</div>
        <div
          v-for="g in groups"
          :key="g.characterId"
          class="story-card"
          @click="$router.push(`/stories/${g.characterId}`)"
        >
          <div class="card-header">
            <span class="card-name">{{ g.name }}</span>
            <span class="card-badge">{{ g.chapterCount }} 章</span>
          </div>
          <div class="card-preview">{{ g.latestChapter ? g.latestChapter.title : '还没有故事' }}</div>
        </div>
      </div>
    </div>

    <!-- Right: Character Selection -->
    <div class="main-panel">
      <div class="header">
        <div class="title">选择角色</div>
        <div class="header-actions">
          <div class="more-wrap" ref="moreWrapRef">
            <button class="action-btn" @click.stop="moreOpen = !moreOpen">更多 ▾</button>
            <transition name="more-fade">
              <div v-if="moreOpen" class="more-menu">
                <router-link to="/stories" class="more-item" @click="moreOpen = false">我们的故事</router-link>
                <router-link to="/characters" class="more-item" @click="moreOpen = false">角色管理</router-link>
                <router-link to="/groups" class="more-item" @click="moreOpen = false">群聊</router-link>
                <router-link to="/settings" class="more-item" @click="moreOpen = false">设置</router-link>
                <router-link v-if="auth.isAdmin()" to="/admin" class="more-item" @click="moreOpen = false">管理后台</router-link>
                <div class="more-item logout" @click="askLogout">退出</div>
              </div>
            </transition>
          </div>
        </div>

    <!-- Logout Confirm Dialog -->
    <div v-if="showLogoutConfirm" class="logout-mask" @click.self="showLogoutConfirm = false">
      <div class="logout-dialog">
        <div class="logout-text">确定要退出登录吗？</div>
        <div class="logout-actions">
          <button class="logout-btn cancel" @click="showLogoutConfirm = false">取消</button>
          <button class="logout-btn confirm" @click="handleLogout">退出</button>
        </div>
      </div>
    </div>
      </div>

      <div class="character-list">
        <!-- 我的群聊 -->
        <div v-if="groupRooms.length" class="group-block">
          <div class="group-block-title">我的群聊</div>
          <div v-for="g in groupRooms" :key="g.id" class="group-card" :class="{ pinned: !!g.pinned_at }"
            @click="onGroupCardClick(g)"
            @contextmenu.prevent="openGroupMenu(g, $event.clientX, $event.clientY)"
            @touchstart="onGroupTouchStart(g, $event)"
            @touchend="onGroupTouchCancel"
            @touchmove="onGroupTouchCancel"
            @touchcancel="onGroupTouchCancel"
          >
            <div class="character-avatar" :style="groupAvatarStyle(g)">{{ groupAvatarText(g) }}</div>
            <div class="character-info">
              <div class="character-name">{{ groupName(g) }}</div>
              <div class="character-hint">{{ groupHint(g) }}</div>
            </div>
            <span class="arrow">›</span>
          </div>
        </div>

        <div v-for="c in characters" :key="c.id" class="character-card" :class="{ pinned: !!c.pinned_at }"
          @click="onCardClick(c)"
          @contextmenu.prevent="openPinMenu(c, $event.clientX, $event.clientY)"
          @touchstart="onTouchStart(c, $event)"
          @touchend="onTouchCancel"
          @touchmove="onTouchCancel"
          @touchcancel="onTouchCancel"
        >
          <div class="character-avatar" :style="avatarStyle(c)">{{ avatarText(c) }}</div>
          <div class="character-info">
            <div class="character-name">{{ c.name }}</div>
            <div class="character-hint">{{ c.identity }} · {{ c.personality || '还没有性格描述' }}</div>
          </div>
          <span class="arrow">›</span>
        </div>

        <div class="character-card create-card" @click="$router.push('/characters/new')">
          <div class="create-card-title">创建专属角色</div>
          <div class="create-card-sub">自定义性格和故事线</div>
        </div>
      </div>
    </div>

    <!-- 长按角色卡弹出的菜单（竖排毛玻璃、无图标，样式对齐聊天长按菜单） -->
    <div v-if="pinMenu.show" class="pin-menu-mask" @click="closePinMenu" @contextmenu.prevent="closePinMenu">
      <div class="pin-menu" :style="{ left: pinMenu.x + 'px', top: pinMenu.y + 'px' }" @click.stop>
        <div class="pin-menu-name">{{ pinMenu.char?.name }}</div>
        <div class="pin-menu-item" @click="togglePin(pinMenu.char!)">
          {{ pinMenu.char?.pinned_at ? '取消置顶' : '置顶' }}
        </div>
        <div class="pin-menu-item" @click="editCharacter(pinMenu.char!)">编辑</div>
        <div class="pin-menu-item danger" @click="removeCharacter(pinMenu.char!)">删除</div>
      </div>
    </div>

    <!-- 长按群卡弹出的菜单 -->
    <div v-if="groupMenu.show" class="pin-menu-mask" @click="closeGroupMenu" @contextmenu.prevent="closeGroupMenu">
      <div class="pin-menu" :style="{ left: groupMenu.x + 'px', top: groupMenu.y + 'px' }" @click.stop>
        <div class="pin-menu-name">{{ groupMenu.room ? groupName(groupMenu.room) : '' }}</div>
        <div class="pin-menu-item" @click="toggleGroupPin(groupMenu.room!)">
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

    <transition name="more-fade">
      <div v-if="toast" class="toast">{{ toast }}</div>
    </transition>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { useRouter } from 'vue-router'
import { useAuthStore } from '../stores/auth'
import { useCharactersStore } from '../stores/characters'
import { useToast } from '../composables/useToast'
import { showConfirm } from '../composables/useConfirmDialog'
import { storiesApi } from '../api/stories'
import { roomsApi } from '../api/rooms'
import { resolveAssetUrl } from '../api/client'
import type { Character, StoryGroup, Room } from '../types'

const auth = useAuthStore()
const charactersStore = useCharactersStore()
const router = useRouter()
const { toast, showToast } = useToast()

const groups = ref<StoryGroup[]>([])
const groupRooms = ref<Room[]>([])
const loading = ref(true)

// 「更多」下拉 + 退出确认
const moreOpen = ref(false)
const moreWrapRef = ref<HTMLElement | null>(null)
const showLogoutConfirm = ref(false)

function onDocClick(e: MouseEvent) {
  if (moreOpen.value && moreWrapRef.value && !moreWrapRef.value.contains(e.target as Node)) {
    moreOpen.value = false
  }
}

const characters = computed(() => charactersStore.characters)

onMounted(async () => {
  document.addEventListener('click', onDocClick)
  // 三个请求并行发起，各自独立填充，避免串行等待拖慢首页；角色列表是最主要内容，先请求先渲染
  const loadCharacters = (async () => {
    try {
      await charactersStore.fetchCharacters()
    } catch {}
  })()
  const loadStories = (async () => {
    try {
      const res = await storiesApi.getGroups()
      groups.value = res.data || []
    } catch {}
  })()
  const loadGroups = (async () => {
    try {
      const res = await roomsApi.listGroups()
      groupRooms.value = Array.isArray(res.data) ? res.data : []
    } catch {}
  })()
  // 三个都完成（或失败）后关闭 loading；期间数据已各自提前渲染，用户先看到角色列表
  await Promise.all([loadCharacters, loadStories, loadGroups])
  loading.value = false
})

onUnmounted(() => {
  document.removeEventListener('click', onDocClick)
  if (pressTimer != null) window.clearTimeout(pressTimer)
  if (groupPressTimer != null) window.clearTimeout(groupPressTimer)
})

function avatarStyle(c: Character) {
  if (c.avatar_url) {
    return { backgroundImage: `url('${resolveAssetUrl('/uploads/avatars/' + c.avatar_url)}')`, backgroundSize: 'cover', backgroundPosition: 'center' }
  }
  return {}
}

function avatarText(c: Character) {
  return c.avatar_url ? '' : (c.name || '?').slice(0, 1)
}

function enterChat(c: Character) {
  if (c.room_id) router.push(`/chat/${c.room_id}`)
}

// ===== 置顶：长按（移动端 500ms）/右键（桌面）弹出菜单 =====
const pinMenu = ref<{ show: boolean; x: number; y: number; char: Character | null }>({
  show: false, x: 0, y: 0, char: null,
})
// 打开时刻：遮罩用它忽略 touchend 后的合成 click，避免菜单刚弹出就被关掉
let pinMenuOpenedAt = 0
// 长按已触发标记：touchend 后的合成 click 打到卡片上时要跳过（不进聊天）
let longPressFired = false
let pressTimer: number | undefined

function openPinMenu(c: Character, cx: number, cy: number) {
  // 安卓上长按会同时触发自研 timer 和原生 contextmenu，菜单已开且同角色就去重
  if (pinMenu.value.show && pinMenu.value.char?.id === c.id) return
  // 定位在长按点附近，并 clamp 到屏幕内（菜单约 170x180：名称+置顶+编辑+删除）
  pinMenu.value = {
    show: true,
    x: Math.max(8, Math.min(cx, window.innerWidth - 180)),
    y: Math.max(8, Math.min(cy, window.innerHeight - 200)),
    char: c,
  }
  pinMenuOpenedAt = Date.now()
}

// 角色菜单：编辑（跳角色编辑页）
function editCharacter(c: Character) {
  pinMenu.value.show = false
  if (!c) return
  router.push(`/characters/${c.id}/edit`)
}

// 角色菜单：删除（硬删除角色及其全部数据，二次确认）
async function removeCharacter(c: Character) {
  pinMenu.value.show = false
  if (!c) return
  showConfirm({
    title: '删除角色',
    message: `确定删除「${c.name}」吗？\n聊天记录、记忆、故事将一并删除，不可恢复。`,
    confirmText: '删除',
    cancelText: '取消',
    onConfirm: async () => {
      try {
        await charactersStore.deleteCharacter(c.id)
        showToast(`已删除「${c.name}」`)
      } catch {
        showToast('删除失败，请重试')
      }
    },
  })
}

function closePinMenu() {
  // 弹出后 350ms 内的 click（触摸合成的那次）不关闭
  if (Date.now() - pinMenuOpenedAt < 350) return
  pinMenu.value.show = false
}

function onTouchStart(c: Character, e: TouchEvent) {
  longPressFired = false
  const t = e.touches[0]
  if (!t) return
  const cx = t.clientX
  const cy = t.clientY
  pressTimer = window.setTimeout(() => {
    longPressFired = true
    openPinMenu(c, cx, cy)
    // 轻震动反馈（支持的设备上）
    navigator.vibrate?.(30)
  }, 500)
}

function onTouchCancel() {
  if (pressTimer != null) {
    window.clearTimeout(pressTimer)
    pressTimer = undefined
  }
}

function onCardClick(c: Character) {
  // 长按弹菜单后的合成 click 不当作点击进聊天
  if (longPressFired) {
    longPressFired = false
    return
  }
  enterChat(c)
}

async function togglePin(c: Character) {
  pinMenu.value.show = false
  if (!c) return
  const target = !c.pinned_at
  try {
    await charactersStore.pinCharacter(c.id, target)
    showToast(target ? `已置顶「${c.name}」` : `已取消置顶「${c.name}」`)
  } catch {
    showToast('操作失败，请重试')
  }
}

// ===== 群卡长按菜单（置顶/编辑/删除），交互与角色菜单一致 =====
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

function onGroupCardClick(g: Room) {
  // 长按弹菜单后的合成 click 不当作点击进群聊
  if (groupLongPressFired) {
    groupLongPressFired = false
    return
  }
  router.push(`/chat/${g.id}`)
}

async function toggleGroupPin(g: Room) {
  groupMenu.value.show = false
  if (!g) return
  const target = !g.pinned_at
  try {
    await roomsApi.pin(g.id, target)
    // 乐观更新本地状态，置顶项立即上浮（后端列表排序：置顶在前）
    g.pinned_at = target ? new Date().toISOString() : null
    const others = groupRooms.value.filter((x) => x.id !== g.id)
    groupRooms.value = target ? [g, ...others] : [...others, g]
    showToast(target ? `已置顶「${groupName(g)}」` : `已取消置顶「${groupName(g)}」`)
  } catch {
    showToast('操作失败，请重试')
  }
}

// 群聊重命名（编辑）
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

// 群聊删除（硬删除群聊及全部记录，二次确认）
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
        groupRooms.value = groupRooms.value.filter((x) => x.id !== g.id)
        showToast('已删除群聊')
      } catch {
        showToast('删除失败，请重试')
      }
    },
  })
}

// ===== 我的群聊 =====
function groupName(g: Room): string {
  if (g.name) return g.name
  return g.characters?.[0]?.name ? `${g.characters[0].name}的群` : `群聊(${g.id})`
}

function groupAvatarStyle(g: Room) {
  const url = g.avatar_url || g.characters?.[0]?.avatar_url || g.character?.avatar_url
  if (url) return { backgroundImage: `url('${resolveAssetUrl('/uploads/avatars/' + url)}')`, backgroundSize: 'cover', backgroundPosition: 'center' }
  return {}
}

function groupAvatarText(g: Room) {
  if (g.avatar_url || g.characters?.[0]?.avatar_url || g.character?.avatar_url) return ''
  return (groupName(g) || '群').slice(0, 1)
}

function groupHint(g: Room): string {
  const n = (g.members?.length || 0) + (g.characters?.length || 0)
  return `${n} 位成员 · 点击进入群聊`
}

function handleLogout() {
  showLogoutConfirm.value = false
  auth.logout()
  router.push('/login')
}

function askLogout() {
  moreOpen.value = false
  showLogoutConfirm.value = true
}
</script>

<style scoped>
.home-layout { display: flex; width: 100%; height: 100vh; height: 100dvh; }
.story-panel { width: 340px; flex-shrink: 0; background: var(--color-glass); backdrop-filter: var(--blur); border-right: 1px solid var(--color-border); padding: 28px var(--space-4) var(--space-4); display: flex; flex-direction: column; overflow: hidden; }
.panel-title { font-size: var(--font-title3); font-weight: var(--weight-semibold); margin-bottom: var(--space-4); display: flex; align-items: center; gap: var(--space-3); cursor: pointer; color: var(--color-text); }
@media (hover: hover) {
  .panel-title:hover { color: var(--color-primary); }
}
.panel-arrow { margin-left: auto; font-size: var(--font-title3); color: var(--color-text-muted); }
.dot { width: 8px; height: 8px; border-radius: 50%; background: var(--color-primary); animation: pulse 2s var(--ease-ios) infinite; }
@keyframes pulse { 0%,100% { opacity: 0.4; transform: scale(1); } 50% { opacity: 1; transform: scale(1.5); } }
.story-list { flex: 1; overflow-y: auto; -webkit-overflow-scrolling: touch; display: flex; flex-direction: column; gap: var(--space-3); }
.loading, .empty { text-align: center; padding: 40px; color: var(--color-text-muted); font-size: var(--font-footnote); }
.story-card { background: var(--color-glass); border-radius: var(--radius-md); padding: var(--space-4); cursor: pointer; border: 1px solid var(--color-border); transition: transform var(--dur-fast), box-shadow var(--dur-fast); }
@media (hover: hover) {
  .story-card:hover { transform: translateY(-2px); box-shadow: var(--shadow-card); }
}
.card-header { display: flex; justify-content: space-between; margin-bottom: var(--space-2); }
.card-name { font-weight: var(--weight-semibold); font-size: var(--font-subhead); color: var(--color-text); }
.card-badge { font-size: var(--font-tag); color: var(--color-text-muted); background: var(--color-border); padding: 2px var(--space-2); border-radius: 20px; }
.card-preview { font-size: var(--font-footnote); color: var(--color-text-secondary); }

.main-panel { flex: 1; min-width: 0; padding: 36px var(--space-5); overflow-y: auto; -webkit-overflow-scrolling: touch; display: flex; flex-direction: column; align-items: center; }
.header { text-align: center; margin-bottom: 28px; width: 100%; max-width: 480px; display: flex; flex-direction: column; align-items: center; gap: var(--space-3); }
.title { font-size: var(--font-title1); font-weight: var(--weight-semibold); letter-spacing: 2px; color: var(--color-text); }
.header-actions { position: fixed; top: 16px; right: 20px; display: flex; gap: var(--space-3); z-index: 100; }
.action-btn { padding: var(--space-2) var(--space-4); border-radius: 20px; font-size: var(--font-footnote); background: var(--surface-3); color: var(--color-text-secondary); transition: var(--dur-fast); text-decoration: none; border: none; cursor: pointer; }
@media (hover: hover) {
  .action-btn:hover { background: var(--color-border); }
}
.more-wrap { position: relative; }
.more-menu { position: absolute; top: calc(100% + 8px); right: 0; display: flex; flex-direction: column; min-width: 140px; background: var(--color-glass-strong); backdrop-filter: blur(16px) saturate(1.4); -webkit-backdrop-filter: blur(16px) saturate(1.4); border: 1px solid var(--color-border); border-radius: 16px; box-shadow: var(--shadow-pop); padding: var(--space-2); overflow: hidden; }
.more-item { padding: var(--space-3) var(--space-4); border-radius: 10px; font-size: var(--font-subhead); color: var(--color-text-secondary); text-decoration: none; transition: background var(--dur-fast); white-space: nowrap; }
@media (hover: hover) {
  .more-item:hover { background: var(--surface-3); }
}
.more-item.logout { color: var(--color-danger); }
.logout-mask { position: fixed; inset: 0; background: rgba(0,0,0,0.35); z-index: 200; display: flex; align-items: center; justify-content: center; backdrop-filter: blur(4px); }
.logout-dialog { background: var(--color-glass-strong); backdrop-filter: blur(16px); border-radius: 20px; padding: 28px var(--space-6) var(--space-5); box-shadow: var(--shadow-pop); text-align: center; min-width: 260px; }
.logout-text { font-size: var(--font-body); margin-bottom: var(--space-5); color: var(--color-text); }
.logout-actions { display: flex; gap: var(--space-3); justify-content: center; }
.logout-btn { min-height: 42px; padding: var(--space-3) var(--space-5); border-radius: 20px; font-size: var(--font-subhead); border: none; cursor: pointer; transition: background var(--dur-fast), transform var(--dur-fast); }
.logout-btn.cancel { background: var(--surface-3); color: var(--color-text-secondary); }
@media (hover: hover) {
  .logout-btn.cancel:hover { background: var(--line); }
}
.logout-btn.confirm { background: var(--color-danger); color: #fff; }
@media (hover: hover) {
  .logout-btn.confirm:hover { filter: brightness(0.94); }
}
.logout-btn:active { transform: scale(0.98); }
.more-fade-enter-active, .more-fade-leave-active { transition: opacity var(--dur-fast) var(--ease-ios), transform var(--dur-fast) var(--ease-ios); }
.more-fade-enter-from, .more-fade-leave-to { opacity: 0; transform: translateY(-4px); }

.character-list { width: 100%; max-width: 480px; display: flex; flex-direction: column; gap: var(--space-4); }
.group-block { display: flex; flex-direction: column; gap: var(--space-3); padding-bottom: var(--space-1); border-bottom: 1px dashed var(--line); margin-bottom: var(--space-2); }
.group-block-title { font-size: var(--font-footnote); color: var(--color-text-muted); font-weight: var(--weight-semibold); }
.group-card { display: flex; align-items: center; gap: var(--space-4); padding: var(--space-4) var(--space-5); background: var(--color-primary-soft); border-radius: 20px; cursor: pointer; border: 1px solid var(--line-soft); transition: transform var(--dur-fast), box-shadow var(--dur-fast); user-select: none; -webkit-user-select: none; -webkit-touch-callout: none; }
.group-card.pinned { border-color: var(--color-primary); }
@media (hover: hover) {
  .group-card:hover { transform: translateY(-3px); box-shadow: var(--shadow-card); }
}
.group-card:active { transform: scale(0.99); }
.character-card { display: flex; align-items: center; gap: var(--space-4); padding: var(--space-4) var(--space-5); background: var(--color-glass); backdrop-filter: blur(16px) saturate(1.4); -webkit-backdrop-filter: blur(16px) saturate(1.4); border-radius: 20px; cursor: pointer; border: 1px solid var(--color-border); box-shadow: var(--glass-highlight), var(--shadow-card); transition: transform var(--dur-fast), box-shadow var(--dur-fast); user-select: none; -webkit-user-select: none; -webkit-touch-callout: none; }
@media (hover: hover) {
  .character-card:hover { transform: translateY(-3px); box-shadow: var(--glass-highlight), var(--shadow-card-hover); }
}
.character-card:active { transform: scale(0.99); }
.character-card.pinned { border-color: var(--color-primary); }

/* 创建角色卡片：极简 · 无图标 · 纯文字排版（与上方角色卡同圆角/同左右内边距） */
.create-card {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: var(--space-1);
  /* 与上方角色卡一致的圆角与左右内边距；上下加高留白营造极简呼吸感 */
  border-radius: 20px;
  padding: var(--space-5);
  /* 弱化表面 + 虚线边框，暗示「空白待填」的创造感（深色/浅色自适应） */
  background: var(--surface-2);
  border: 1px dashed var(--line);
  transition: border-color var(--dur-fast) var(--ease-ios), background-color var(--dur-fast) var(--ease-ios), transform var(--dur-fast) var(--ease-ios);
}
@media (hover: hover) {
  .create-card:hover {
    border-color: var(--color-primary);
    background: var(--surface-3);
    transform: translateY(-3px);
    box-shadow: none;
  }
}
.create-card:active {
  transform: scale(0.98);
  transition-duration: 0.08s;
}
.create-card-title {
  font-size: var(--font-body);
  font-weight: var(--weight-semibold);
  color: var(--text-strong);
  letter-spacing: 0.5px;
  line-height: 1.3;
}
.create-card-sub {
  font-size: var(--font-caption);
  color: var(--text-muted);
  letter-spacing: 0.2px;
  line-height: 1.3;
}
.character-avatar { width: 52px; height: 52px; border-radius: 50%; background: var(--surface-3); display: flex; align-items: center; justify-content: center; font-size: var(--font-title2); color: var(--color-text-muted); flex-shrink: 0; overflow: hidden; }
.character-info { flex: 1; min-width: 0; }
.character-name { font-size: var(--font-headline); font-weight: var(--weight-semibold); }
.character-hint { font-size: var(--font-footnote); color: var(--color-text-muted); margin-top: 2px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.arrow { font-size: var(--font-title3); color: var(--text-faint); }

/* 置顶菜单：透明遮罩 + 跟随长按点的浮层 */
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
.dialog-overlay { position: fixed; inset: 0; background: rgba(0, 0, 0, 0.35); z-index: 400; display: flex; align-items: center; justify-content: center; backdrop-filter: blur(4px); }
.rename-dialog { background: var(--color-glass-strong); backdrop-filter: blur(16px) saturate(1.4); -webkit-backdrop-filter: blur(16px) saturate(1.4); border-radius: 20px; padding: var(--space-5); box-shadow: var(--shadow-pop); min-width: 280px; }
.rename-dialog h3 { font-size: var(--font-headline); margin-bottom: var(--space-4); color: var(--color-text); }
.rename-input { width: 100%; min-height: var(--tap-min); padding: var(--space-3) var(--space-4); border: 1px solid var(--color-border-input); border-radius: 12px; font-size: var(--font-subhead); background: var(--surface-2); color: var(--color-text); box-sizing: border-box; outline: none; transition: border-color var(--dur-fast), box-shadow var(--dur-fast); }
.rename-input:focus { border-color: var(--color-primary); box-shadow: 0 0 0 3px var(--color-primary-soft); }
.rename-actions { display: flex; gap: var(--space-3); justify-content: flex-end; margin-top: var(--space-4); }
.rename-actions button { min-height: 40px; padding: var(--space-2) var(--space-5); border-radius: 18px; font-size: var(--font-subhead); border: none; cursor: pointer; transition: filter var(--dur-fast); }
.rename-actions .btn-cancel { background: var(--surface-3); color: var(--color-text-secondary); }
.rename-actions .btn-confirm { background: var(--color-primary-btn); color: #fff; font-weight: var(--weight-semibold); }
.rename-actions .btn-confirm:disabled { opacity: 0.5; cursor: not-allowed; }

/* toast 提示 */
.toast { position: fixed; left: 50%; bottom: calc(64px + var(--safe-bottom, 0px)); transform: translateX(-50%); background: rgba(30,30,30,0.88); color: #fff; font-size: var(--font-subhead); padding: var(--space-3) var(--space-5); border-radius: 22px; z-index: 400; pointer-events: none; max-width: 80vw; text-align: center; }

@media (max-width: 768px) {
  .home-layout { flex-direction: column; }
  .story-panel { width: 100%; height: 200px; border-right: none; border-bottom: 1px solid var(--color-border); }
}

/* 横向宽度不足时收起左侧「我们的故事」面板，只留选择角色主面板（放在末尾以覆盖基础规则） */
@media (max-width: 960px) {
  .story-panel { display: none !important; }
  /* 手机：压缩留白、加大底部安全区，保证最后一行角色卡不被浏览器工具栏/手势条遮住 */
  .main-panel { padding: calc(24px + var(--safe-top, 0px)) var(--space-4) calc(28px + var(--safe-bottom, 0px)); }
}
</style>
