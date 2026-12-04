<template>
  <div class="characters-page">
    <div class="container">
      <div class="header-bar">
        <h1>角色</h1>
        <router-link to="/characters/new" class="add-btn">＋ 创建</router-link>
      </div>

      <div v-if="loading" class="skel-list" aria-hidden="true">
        <div v-for="i in 4" :key="i" class="skel-card">
          <div class="skel-circle"></div>
          <div class="skel-lines">
            <div class="skel-bar" style="width: 38%"></div>
            <div class="skel-bar skel-sm" style="width: 68%"></div>
          </div>
        </div>
      </div>
      <div v-else-if="!characters.length" class="empty">
        <p>还没有角色，快来创建一个吧</p>
        <router-link to="/characters/new" class="add-btn">开始创建</router-link>
      </div>

      <div v-else class="character-list">
        <div
          v-for="c in characters" :key="c.id"
          class="character-card"
          :class="{ pinned: !!c.pinned_at }"
          @click="onCardClick(c)"
          @contextmenu.prevent="openPinMenu(c, $event.clientX, $event.clientY)"
          @touchstart="onCardTouchStart(c, $event)"
          @touchend="onCardTouchCancel"
          @touchmove="onCardTouchCancel"
          @touchcancel="onCardTouchCancel"
        >
          <div class="avatar-wrap">
            <div class="avatar" :style="avatarStyle(c)">{{ avatarText(c) }}</div>
            <!-- 未读数字胶囊：贴头像右上角（TA 在想你） -->
            <iOSBadge :count="unread.count(c.room_id)" class="card-badge" />
          </div>
          <div class="info">
            <div class="name-row">
              <span class="name">{{ c.name }}</span>
              <span class="identity-tag">{{ c.identity }}</span>
            </div>
            <div class="desc">{{ c.personality || c.relationship || '还没有性格描述' }}</div>
          </div>
        </div>
      </div>
    </div>

    <!-- 长按角色弹出的菜单（竖排毛玻璃、无图标，与群聊列表交互一致） -->
    <div v-if="pinMenu.show" class="pin-menu-mask" @click="closePinMenu" @contextmenu.prevent="closePinMenu">
      <div class="pin-menu" :style="{ left: pinMenu.x + 'px', top: pinMenu.y + 'px' }" @click.stop>
        <div class="pin-menu-name">{{ pinMenu.char ? pinMenu.char.name : '' }}</div>
        <div class="pin-menu-item" @click="togglePin(pinMenu.char!)">
          {{ pinMenu.char?.pinned_at ? '取消置顶' : '置顶' }}
        </div>
        <div class="pin-menu-item" @click="editCharacter(pinMenu.char!)">编辑</div>
        <div class="pin-menu-item danger" @click="removeCharacter(pinMenu.char!)">删除</div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { useRouter } from 'vue-router'
import { useCharactersStore } from '../stores/characters'
import { useToast } from '../composables/useToast'
import { useUnreadStore } from '../stores/unread'
import { showConfirm } from '../composables/useConfirmDialog'
import iOSBadge from '../components/common/iOSBadge.vue'
import { resolveAssetUrl } from '../api/client'
import type { Character } from '../types'

const router = useRouter()
const store = useCharactersStore()
const unread = useUnreadStore()
const { showToast } = useToast()
const loading = ref(true)
const characters = computed(() => store.characters)

onMounted(async () => {
  try {
    await store.fetchCharacters()
  } catch { showToast('加载角色失败') }
  loading.value = false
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
  if (c.room_id) {
    router.push(`/chat/${c.room_id}`)
  } else {
    router.push(`/characters/${c.id}/edit`)
  }
}

// ===== 长按角色弹菜单（置顶/编辑/删除）：竖排毛玻璃、无图标，交互与群聊列表一致 =====
const pinMenu = ref<{ show: boolean; x: number; y: number; char: Character | null }>({
  show: false, x: 0, y: 0, char: null,
})
let pinMenuOpenedAt = 0
let longPressFired = false
let pressTimer: number | undefined

function openPinMenu(c: Character, cx: number, cy: number) {
  // 安卓上长按会同时触发自研 timer 和原生 contextmenu，菜单已开且同角色就去重
  if (pinMenu.value.show && pinMenu.value.char?.id === c.id) return
  // 定位在长按点附近，并 clamp 到屏幕内（菜单约 170x210：名称+置顶+编辑+删除）
  pinMenu.value = {
    show: true,
    x: Math.max(8, Math.min(cx, window.innerWidth - 180)),
    y: Math.max(8, Math.min(cy, window.innerHeight - 210)),
    char: c,
  }
  pinMenuOpenedAt = Date.now()
}

function closePinMenu() {
  // 弹出后 350ms 内的 click（触摸合成的那次）不关闭
  if (Date.now() - pinMenuOpenedAt < 350) return
  pinMenu.value.show = false
}

function onCardTouchStart(c: Character, e: TouchEvent) {
  longPressFired = false
  const t = e.touches[0]
  if (!t) return
  const cx = t.clientX
  const cy = t.clientY
  pressTimer = window.setTimeout(() => {
    longPressFired = true
    openPinMenu(c, cx, cy)
    navigator.vibrate?.(30)
  }, 500)
}

function onCardTouchCancel() {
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
  // 菜单开着时点击卡片只关菜单
  if (pinMenu.value.show) {
    pinMenu.value.show = false
    return
  }
  enterChat(c)
}

function editCharacter(c: Character) {
  pinMenu.value.show = false
  if (!c) return
  router.push(`/characters/${c.id}/edit`)
}

async function removeCharacter(c: Character) {
  pinMenu.value.show = false
  if (!c) return
  showConfirm({
    title: '删除角色',
    message: `确定删除「${c.name}」吗？\n聊天记录、记忆与所有故事将一并删除，不可恢复。`,
    confirmText: '删除',
    cancelText: '取消',
    onConfirm: async () => {
      try {
        await store.deleteCharacter(c.id)
        showToast(`已删除「${c.name}」`)
      } catch {
        showToast('删除失败，请重试')
      }
    },
  })
}

async function togglePin(c: Character) {
  pinMenu.value.show = false
  if (!c) return
  const target = !c.pinned_at
  try {
    await store.pinCharacter(c.id, target)
    showToast(target ? `已置顶「${c.name}」` : `已取消置顶「${c.name}」`)
  } catch {
    showToast('操作失败，请重试')
  }
}

onUnmounted(() => {
  if (pressTimer != null) window.clearTimeout(pressTimer)
})
</script>

<style scoped>
.characters-page { position: relative; height: 100vh; height: 100dvh; overflow-y: auto; -webkit-overflow-scrolling: touch; background: var(--color-bg); padding: 0 var(--space-4) calc(76px + var(--safe-bottom, 0px)); box-sizing: border-box; }
.container { width: 100%; max-width: 640px; margin: 0 auto; position: relative; }
/* 标题栏固定在滚动容器顶部（微信式）：内容加载/页面切换都不会再让它上下移动。
   不透明底色遮挡下方滚动内容，顶部间距即「离状态栏的距离」。 */
.header-bar { position: sticky; top: 0; z-index: 10; display: flex; align-items: center; gap: var(--space-3); margin-bottom: var(--space-4); padding: calc(6px + var(--safe-top, 0px)) 0 var(--space-3); background: var(--color-bg); }
.back-btn { position: relative; width: var(--tap-min-sm); height: var(--tap-min-sm); border-radius: 50%; background: var(--color-card); font-size: var(--font-title3); color: var(--color-text-secondary); border: 1px solid var(--color-border); cursor: pointer; transition: background var(--dur-fast) var(--ease-ios), transform var(--dur-fast) var(--ease-ios); }
.back-btn::after { content: ''; position: absolute; top: 50%; left: 50%; width: var(--tap-min); height: var(--tap-min); transform: translate(-50%, -50%); }
.back-btn:hover { background: var(--surface-3); }
.back-btn:active { transform: scale(0.94); }
h1 { flex: 1; font-size: var(--font-title2); font-weight: var(--weight-semibold); color: var(--color-text); }
.add-btn { min-height: var(--tap-min); padding: var(--space-3) var(--space-4); border-radius: 20px; background: var(--color-primary-btn); color: #fff; font-size: var(--font-subhead); text-decoration: none; transition: filter var(--dur-fast) var(--ease-ios), transform var(--dur-fast) var(--ease-ios); display: inline-flex; align-items: center; box-shadow: 0 6px 16px rgba(244, 88, 106, 0.28); }
.add-btn:hover { filter: brightness(1.05); }
.add-btn:active { transform: scale(0.97); }
.loading, .empty { text-align: center; padding: 60px; color: var(--color-text-muted); }
.empty p { margin-bottom: var(--space-4); }
.empty .add-btn { display: inline-block; }

.character-list { display: flex; flex-direction: column; gap: var(--space-4); }
.character-card { display: flex; align-items: center; gap: var(--space-4); padding: var(--space-4); background: var(--color-card); border-radius: var(--radius-lg); border: 1px solid var(--color-border); cursor: pointer; box-shadow: var(--shadow-card); transition: transform var(--dur-fast) var(--ease-ios), box-shadow var(--dur-fast) var(--ease-ios); -webkit-user-select: none; user-select: none; -webkit-touch-callout: none; }
@media (hover: hover) {
  .character-card:hover { transform: translateY(-2px); box-shadow: var(--glass-highlight), var(--shadow-card-hover); }
}
/* 微信式点按反馈：按下时整行变灰底（比单纯缩放更符合列表交互习惯） */
.character-card:active { transform: scale(0.99); background: var(--surface-2); }
.avatar-wrap { position: relative; flex-shrink: 0; }
.avatar { width: 56px; height: 56px; border-radius: 50%; background: var(--surface-3); display: flex; align-items: center; justify-content: center; font-size: var(--font-title2); color: var(--color-text-muted); flex-shrink: 0; }
/* 数字胶囊贴头像右上角，与卡片边缘保持优雅间距 */
.card-badge { top: -4px; right: -6px; }
.info { flex: 1; min-width: 0; }
.name-row { display: flex; align-items: center; gap: var(--space-2); }
.name { font-size: var(--font-headline); font-weight: var(--weight-semibold); color: var(--color-text); }
.identity-tag { font-size: var(--font-caption); padding: 2px var(--space-3); border-radius: 20px; background: var(--color-primary-soft); color: var(--color-primary); }
.desc { font-size: var(--font-footnote); color: var(--color-text-secondary); margin-top: var(--space-1); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
/* 置顶角色：淡粉底，与群聊列表置顶态一致 */
/* 置顶标记：左侧一条主题色竖条（克制、不泛红），替代整块红色背景 */
.character-card.pinned { box-shadow: inset 3px 0 0 0 var(--color-primary), var(--shadow-card); }

/* 长按角色菜单：竖排毛玻璃、无图标（样式对齐群聊列表 / 首页角色菜单） */
.pin-menu-mask { position: fixed; inset: 0; z-index: 300; }
.pin-menu { position: fixed; min-width: 168px; background: var(--color-glass-strong); backdrop-filter: blur(16px) saturate(1.4); -webkit-backdrop-filter: blur(16px) saturate(1.4); border: 1px solid var(--color-border); border-radius: var(--radius-md); box-shadow: var(--shadow-pop); padding: 6px; animation: pin-pop var(--dur-fast) var(--ease-ios); }
@keyframes pin-pop { from { opacity: 0; transform: scale(0.92); } to { opacity: 1; transform: scale(1); } }
.pin-menu-name { font-size: var(--font-caption); color: var(--color-text-muted); padding: var(--space-2) var(--space-3) var(--space-1); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 220px; }
.pin-menu-item { min-height: var(--tap-min); display: flex; align-items: center; padding: var(--space-3) var(--space-4); border-radius: 10px; font-size: var(--font-subhead); color: var(--color-text); cursor: pointer; white-space: nowrap; transition: background var(--dur-fast) var(--ease-ios); }
.pin-menu-item:hover, .pin-menu-item:active { background: var(--surface-3); }
.pin-menu-item.danger { color: var(--color-danger); }
</style>
