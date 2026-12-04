<template>
  <div class="stories-page">
    <div class="container">
      <div class="header-bar">
        <h1>我们的故事</h1>
      </div>

      <div class="search-box">
        <input v-model="keyword" type="text" placeholder="搜索角色名…" />
      </div>

      <div v-if="loading" class="skel-grid" aria-hidden="true">
        <div v-for="i in 6" :key="i" class="skel-card-grid">
          <div class="skel-circle skel-center"></div>
          <div class="skel-bar skel-center" style="width: 52%"></div>
          <div class="skel-bar skel-sm skel-center" style="width: 38%"></div>
        </div>
      </div>
      <div v-else-if="!groups.length" class="empty">
        <p class="empty-title">还没有和 TA 的故事</p>
        <p class="empty-sub">去聊天，等一个重要时刻被写进来</p>
        <router-link to="/" class="go-chat">去聊天</router-link>
      </div>
      <div v-else-if="!filtered.length" class="empty">
        <p class="empty-sub">没有找到叫「{{ keyword }}」的角色</p>
      </div>

      <div v-else class="character-grid">
        <div
          v-for="g in filtered"
          :key="g.characterId"
          class="character-card"
          :class="{ 'long-pressed': pressedId === g.characterId }"
          @click="onCardClick(g)"
          @pointerdown="startPress(g)"
          @pointerup="cancelPress"
          @pointercancel="cancelPress"
          @pointerleave="cancelPress"
        >
          <button
            v-if="pressedId === g.characterId"
            class="delete-btn"
            title="删除该角色"
            @click.stop="removeGroup(g)"
          >×</button>
          <div class="avatar-wrap">
            <div class="avatar-halo"></div>
            <div class="avatar" :style="avatarStyle(g)">{{ avatarText(g) }}</div>
            <span v-if="g.chapterCount > 0" class="count-badge">{{ g.chapterCount }} 章</span>
            <!-- 小红点：有新章节时安静地悬浮在头像右上角，等待被发现 -->
            <iOSBadge mode="dot" :visible="unread.isStoryNew(g.lastUpdatedAt)" class="story-dot" />
          </div>
          <div class="card-name">{{ g.name }}</div>
          <div class="card-title">{{ g.groupTitle }}</div>
          <div class="card-meta">
            <span v-if="g.latestChapter" class="latest-title">最近 · {{ g.latestChapter.title }}</span>
            <span v-else class="latest-title muted">还没有故事</span>
          </div>
          <div class="card-foot">
            <span class="update">{{ formatDate(g.lastUpdatedAt) }}</span>
          </div>
        </div>
      </div>
    </div>
    <div v-if="toast" class="toast">{{ toast }}</div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { storiesApi } from '../api/stories'
import { resolveAssetUrl } from '../api/client'
import { useToast } from '../composables/useToast'
import { useUnreadStore } from '../stores/unread'
import iOSBadge from '../components/common/iOSBadge.vue'
import { showConfirm } from '../composables/useConfirmDialog'
import { useCharactersStore } from '../stores/characters'
import type { StoryGroup } from '../types'

const router = useRouter()
const { toast, showToast } = useToast()
const charactersStore = useCharactersStore()
const unread = useUnreadStore()

const groups = ref<StoryGroup[]>([])
const loading = ref(true)
const keyword = ref('')

// 长按出现删除按钮
const pressedId = ref<number | null>(null)
let pressTimer: number | null = null
let justLongPressed = false

function startPress(g: StoryGroup) {
  justLongPressed = false
  cancelPress()
  pressTimer = window.setTimeout(() => {
    pressedId.value = g.characterId
    justLongPressed = true
    if (navigator.vibrate) navigator.vibrate(40)
  }, 500)
}

function cancelPress() {
  if (pressTimer !== null) {
    clearTimeout(pressTimer)
    pressTimer = null
  }
}

function onCardClick(g: StoryGroup) {
  if (justLongPressed) {
    justLongPressed = false
    return
  }
  if (pressedId.value !== null) {
    pressedId.value = null
    return
  }
  router.push(`/stories/${g.characterId}`)
}

const filtered = computed(() => {
  const kw = keyword.value.trim()
  if (!kw) return groups.value
  return groups.value.filter((g) => g.name.includes(kw))
})

onMounted(async () => {
  try {
    const res = await storiesApi.getGroups()
    groups.value = res.data || []
  } catch {
    groups.value = []
  } finally {
    loading.value = false
  }
  // 进入故事页 = 红点被发现：稍等片刻（让溶解动画被看见）再统一标记已读（Tab 光晕随之熄灭）
  unread.markStoriesSeen()
})

function avatarStyle(g: StoryGroup) {
  if (g.avatarUrl) {
    return { backgroundImage: `url('${resolveAssetUrl('/uploads/avatars/' + g.avatarUrl)}')`, backgroundSize: 'cover', backgroundPosition: 'center' }
  }
  return {}
}

function avatarText(g: StoryGroup) {
  return g.avatarUrl ? '' : (g.name || '?').slice(0, 1)
}

async function removeGroup(g: StoryGroup) {
  showConfirm({
    title: '删除角色',
    message: `确定删除角色「${g.name}」吗？删除后其聊天记录、记忆与所有故事会一并清除，此操作不可恢复。`,
    confirmText: '删除',
    cancelText: '取消',
    onConfirm: async () => {
      try {
        // 删除角色本身（后端硬删除：角色 + 私聊房 + 消息 + 记忆 + 故事等），
        // 避免只删故事导致刷新后角色卡片仍出现。
        await charactersStore.deleteCharacter(g.characterId)
        groups.value = groups.value.filter((x) => x.characterId !== g.characterId)
        if (pressedId.value === g.characterId) pressedId.value = null
        showToast('已删除')
      } catch {
        showToast('删除失败，请稍后重试')
      }
    },
  })
}

function formatDate(iso: string | null): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return '—'
  const now = new Date()
  const sameDay = d.toDateString() === now.toDateString()
  if (sameDay) return '今天'
  const diff = Math.floor((now.getTime() - d.getTime()) / 86400000)
  if (diff === 1) return '昨天'
  if (d.getFullYear() === now.getFullYear()) {
    return `${d.getMonth() + 1}月${d.getDate()}日`
  }
  return `${d.getFullYear()}年${d.getMonth() + 1}月${d.getDate()}日`
}
</script>

<style scoped>
.stories-page { height: 100vh; height: 100dvh; overflow-y: auto; -webkit-overflow-scrolling: touch; background: var(--color-bg); padding: 0 var(--space-4) calc(76px + var(--safe-bottom, 0px)); box-sizing: border-box; }
.container { width: 100%; max-width: 760px; margin: 0 auto; }
/* 标题栏固定顶部（微信式）并保持水平居中，加载/切页不再上下跳 */
.header-bar { position: sticky; top: 0; z-index: 10; display: flex; align-items: center; justify-content: center; min-height: 36px; margin-bottom: var(--space-4); padding: calc(6px + var(--safe-top, 0px)) 0 var(--space-3); background: var(--color-bg); gap: var(--space-3); }
.back-btn { width: 36px; height: 36px; border-radius: 50%; background: var(--color-card); font-size: var(--font-title3); color: var(--color-text-secondary); border: 1px solid var(--color-border); cursor: pointer; flex-shrink: 0; }
@media (hover: hover) {
  .back-btn:hover { background: var(--surface-3); }
}
h1 { font-size: var(--font-title2); text-align: center; color: var(--color-text); margin: 0; }

.search-box { margin-bottom: var(--space-5); }
.search-box input { width: 100%; padding: var(--space-3) var(--space-4); border-radius: 24px; border: 1px solid var(--color-border); background: var(--color-card); color: var(--color-text); font-size: var(--font-subhead); transition: border-color var(--dur-fast), box-shadow var(--dur-fast); }
.search-box input:focus { border-color: var(--color-primary); box-shadow: 0 0 0 3px var(--color-primary-soft); }

.loading, .empty { text-align: center; padding: 80px var(--space-5); color: var(--color-text-muted); }
.empty-title { font-size: var(--font-headline); color: var(--color-text); font-weight: var(--weight-semibold); margin-bottom: var(--space-2); }
.empty-sub { font-size: var(--font-footnote); margin-bottom: var(--space-5); }
.go-chat { display: inline-block; min-height: var(--tap-min); padding: var(--space-3) var(--space-5); border-radius: 24px; background: var(--color-primary-btn); color: #fff; font-size: var(--font-subhead); text-decoration: none; transition: background var(--dur-fast), transform var(--dur-fast); }
.toast { position: fixed; top: 30px; left: 50%; transform: translateX(-50%); background: var(--text-strong); color: var(--surface); padding: var(--space-3) var(--space-5); border-radius: 10px; font-size: var(--font-footnote); z-index: 9999; box-shadow: var(--shadow-pop); }
@media (hover: hover) {
  .go-chat:hover { background: var(--color-primary-strong); }
}
.go-chat:active { transform: scale(0.97); }

.character-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(160px, 1fr)); gap: var(--space-4); padding-bottom: var(--space-5); }
.character-card {
  position: relative;
  border-radius: 20px; padding: var(--space-5) var(--space-4) var(--space-4); cursor: pointer;
  background: var(--color-card);
  box-shadow: var(--shadow-card);
  border: 1px solid var(--color-border);
  transition: transform var(--dur-fast) var(--ease-ios), box-shadow var(--dur-fast) var(--ease-ios);
  display: flex; flex-direction: column; align-items: center; text-align: center;
  -webkit-touch-callout: none;
  -webkit-user-select: none;
  user-select: none;
}
.character-card:active { transform: scale(0.97); }
@media (hover: hover) {
  .character-card:hover { transform: translateY(-3px); box-shadow: var(--shadow-card-hover); }
}
.character-card.long-pressed { box-shadow: 0 0 0 2px var(--color-primary) inset; }

.delete-btn {
  position: absolute; top: 8px; right: 8px;
  width: 26px; height: 26px; border-radius: 50%;
  border: none; background: var(--color-danger-soft); color: var(--color-danger);
  font-size: var(--font-body); line-height: 1; cursor: pointer;
  display: flex; align-items: center; justify-content: center;
  z-index: 1;
  animation: pop-in var(--dur-fast) var(--ease-ios);
}
@media (hover: hover) {
  .delete-btn:hover { filter: brightness(0.95); }
}
@keyframes pop-in {
  from { transform: scale(0.4); opacity: 0; }
  to { transform: scale(1); opacity: 1; }
}

.avatar-wrap { position: relative; width: 76px; height: 76px; margin-bottom: var(--space-3); }
.avatar-halo {
  position: absolute; inset: -6px; border-radius: 50%;
  background: conic-gradient(from 0deg, var(--color-primary), var(--color-primary-light), var(--color-primary-strong), var(--color-primary));
  animation: spin 6s linear infinite;
}
@keyframes spin { to { transform: rotate(360deg); } }
.avatar {
  position: relative; width: 76px; height: 76px; border-radius: 50%;
  background: var(--surface-3); border: 3px solid var(--color-card);
  display: flex; align-items: center; justify-content: center;
  font-size: var(--font-title1); color: var(--color-text-muted); overflow: hidden;
}
.count-badge {
  position: absolute; bottom: -2px; right: -4px;
  font-size: var(--font-tag); padding: 2px var(--space-2); border-radius: 20px;
  background: var(--color-primary-btn); color: #fff; white-space: nowrap;
}
/* 新章节红点：头像右上角，与「N 章」徽标错开 */
.story-dot { top: 0; right: 4px; }

.card-name { font-size: var(--font-body); font-weight: var(--weight-semibold); color: var(--color-text); }
.card-title { font-size: var(--font-caption); color: var(--color-text-secondary); margin-top: 2px; }
.card-meta { margin-top: var(--space-3); width: 100%; }
.latest-title { display: block; font-size: var(--font-caption); color: var(--color-text-secondary); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.latest-title.muted { color: var(--color-text-muted); }
.card-foot { margin-top: var(--space-3); }
.update { font-size: var(--font-tag); color: var(--color-text-muted); }
</style>
