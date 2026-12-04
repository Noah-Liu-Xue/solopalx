<template>
  <div class="detail-page">
    <div class="container">
      <div class="header-bar">
        <button class="back-btn" @click="goBack">←</button>
        <div class="header-mid">
          <span class="chapter-no">第{{ chapter?.chapterNo }}章</span>
        </div>
        <div style="width:36px"></div>
      </div>

      <div v-if="loading" class="loading">加载中...</div>
      <div v-else-if="!chapter" class="empty">故事不存在或已删除</div>

      <div v-else class="article">
        <div v-if="editingTitle" class="title-edit">
          <input v-model="titleDraft" class="title-input" maxlength="60" @keyup.enter="saveTitle" />
          <div class="title-edit-actions">
            <button class="mini-btn" @click="editingTitle = false">取消</button>
            <button class="mini-btn primary" @click="saveTitle">保存</button>
          </div>
        </div>
        <h1 v-else class="title">{{ chapter.title }}</h1>
        <div class="meta-row">
          <span v-if="chapter.createdAt" class="date">{{ formatDate(chapter.createdAt) }}</span>
          <span v-if="chapter.eventType" class="meta">{{ chapter.eventType }}</span>
          <span v-if="chapter.emotion" class="meta">{{ chapter.emotion }}</span>
        </div>

        <div v-if="chapter.keywords.length" class="tags">
          <span v-for="k in chapter.keywords" :key="k" class="tag">{{ k }}</span>
        </div>

        <div class="content">{{ chapter.content }}</div>

        <div class="actions">
          <button class="action-btn" :class="{ active: favorited }" @click="toggleFavorite">
            {{ favorited ? '已收藏' : '收藏' }}
          </button>
          <button class="action-btn" @click="editTitle">编辑标题</button>
          <button class="action-btn danger" @click="removeChapter">删除</button>
        </div>
      </div>
    </div>
    <div v-if="toast" class="toast">{{ toast }}</div>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { storiesApi } from '../api/stories'
import { parseId } from '../composables/useValidId'
import { useToast } from '../composables/useToast'
import { showConfirm } from '../composables/useConfirmDialog'
import type { StoryChapterDetail } from '../types'

const route = useRoute()
const router = useRouter()
const characterId = parseId(route.params.characterId)
const chapterId = parseId(route.params.chapterId)

const chapter = ref<StoryChapterDetail | null>(null)
const loading = ref(true)
const favorited = ref(false)
const { toast, showToast } = useToast()
// 编辑标题：内联输入（原生 prompt 在 App WebView 里不弹窗）
const editingTitle = ref(false)
const titleDraft = ref('')

onMounted(async () => {
  if (characterId == null || chapterId == null) {
    chapter.value = null
    loading.value = false
    return
  }
  try {
    const res = await storiesApi.getChapter(characterId, chapterId)
    chapter.value = res.data
    favorited.value = !!res.data.favorited
  } catch {
    chapter.value = null
  } finally {
    loading.value = false
  }
})

function goBack() {
  router.push(`/stories/${characterId}`)
}

async function toggleFavorite() {
  if (characterId == null || chapterId == null) return
  const action = favorited.value ? 'unfavorite' : 'favorite'
  try {
    await storiesApi.feedback(characterId, chapterId, action)
    favorited.value = !favorited.value
  } catch {
    showToast('操作失败，请稍后重试')
  }
}

function editTitle() {
  titleDraft.value = chapter.value?.title || ''
  editingTitle.value = true
}

async function saveTitle() {
  if (characterId == null || chapterId == null) return
  const title = titleDraft.value.trim()
  if (!title || title === chapter.value?.title) { editingTitle.value = false; return }
  try {
    await storiesApi.editTitle(characterId, chapterId, title)
    if (chapter.value) chapter.value.title = title
    editingTitle.value = false
  } catch {
    showToast('修改失败，请稍后重试')
  }
}

function removeChapter() {
  if (characterId == null || chapterId == null) return
  showConfirm({
    title: '删除章节',
    message: '确定删除这一章吗？删除后无法恢复。',
    confirmText: '删除',
    cancelText: '取消',
    onConfirm: async () => {
      try {
        await storiesApi.removeChapter(characterId, chapterId)
        router.push(`/stories/${characterId}`)
      } catch {
        showToast('删除失败，请稍后重试')
      }
    },
  })
}

function formatDate(iso: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return `${d.getFullYear()}年${d.getMonth() + 1}月${d.getDate()}日`
}
</script>

<style scoped>
.detail-page { height: 100vh; height: 100dvh; overflow-y: auto; -webkit-overflow-scrolling: touch; background: var(--color-bg); padding: calc(30px + var(--safe-top, 0px)) var(--space-4) calc(28px + var(--safe-bottom, 0px)); box-sizing: border-box; }
.container { width: 100%; max-width: 640px; margin: 0 auto; }
.header-bar { display: flex; align-items: center; margin-bottom: var(--space-5); gap: var(--space-3); }
.back-btn { width: 36px; height: 36px; border-radius: 50%; background: var(--color-card); font-size: var(--font-title3); color: var(--color-text-secondary); border: 1px solid var(--color-border); cursor: pointer; flex-shrink: 0; }
@media (hover: hover) {
  .back-btn:hover { background: var(--surface-3); }
}
.header-mid { flex: 1; text-align: center; }
.chapter-no { font-size: var(--font-footnote); color: var(--color-text-muted); }

.loading, .empty { text-align: center; padding: 80px var(--space-5); color: var(--color-text-muted); }

.article { background: var(--color-card); border: 1px solid var(--color-border); border-radius: var(--radius-lg); padding: 28px var(--space-5); box-shadow: var(--shadow-card); }
.title { font-size: var(--font-title2); font-weight: var(--weight-semibold); line-height: 1.4; margin-bottom: var(--space-3); color: var(--color-text); }
.meta-row { display: flex; flex-wrap: wrap; gap: var(--space-3); font-size: var(--font-footnote); color: var(--color-text-muted); margin-bottom: var(--space-4); }
.meta { padding: 2px var(--space-3); border-radius: 20px; background: var(--surface-3); }
.tags { display: flex; flex-wrap: wrap; gap: var(--space-2); margin-bottom: var(--space-5); }
.tag { font-size: var(--font-tag); padding: 2px var(--space-3); border-radius: 20px; background: var(--color-primary-soft); color: var(--color-primary); }

.content { font-size: var(--font-subhead); line-height: 1.9; color: var(--color-text); white-space: pre-wrap; word-break: break-word; }

.actions { display: flex; gap: var(--space-3); margin-top: 28px; padding-top: var(--space-5); border-top: 1px solid var(--color-border); }
.action-btn { flex: 1; min-height: 46px; padding: var(--space-3) 0; border-radius: 20px; font-size: var(--font-subhead); background: var(--surface-3); color: var(--color-text-secondary); cursor: pointer; transition: background var(--dur-fast), transform var(--dur-fast); }
@media (hover: hover) {
  .action-btn:hover { background: var(--line); }
}
.action-btn:active { transform: scale(0.98); }
.action-btn.active { background: var(--color-primary-soft); color: var(--color-primary); }
.action-btn.danger { background: var(--color-danger-soft); color: var(--color-danger); }
@media (hover: hover) {
  .action-btn.danger:hover { filter: brightness(0.95); }
}

/* 内联编辑标题 */
.title-edit { display: flex; flex-direction: column; gap: var(--space-3); margin-bottom: var(--space-3); }
.title-input { width: 100%; padding: var(--space-3) var(--space-4); border: 1px solid var(--color-primary); border-radius: 10px; font-size: var(--font-headline); font-weight: var(--weight-semibold); color: var(--text-strong); background: var(--surface); box-sizing: border-box; outline: none; }
.title-edit-actions { display: flex; gap: var(--space-2); justify-content: flex-end; }
.mini-btn { padding: var(--space-2) var(--space-4); border-radius: 16px; border: none; font-size: var(--font-footnote); background: var(--surface-3); color: var(--text-soft); cursor: pointer; }
.mini-btn.primary { background: var(--color-primary-btn); color: #fff; }

.toast { position: fixed; top: 30px; left: 50%; transform: translateX(-50%); background: var(--text-strong); color: var(--surface); padding: var(--space-3) var(--space-5); border-radius: 10px; font-size: var(--font-footnote); z-index: 9999; box-shadow: var(--shadow-pop); }
</style>
