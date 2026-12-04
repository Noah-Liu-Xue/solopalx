<template>
  <div class="char-stories-page">
    <div class="container">
      <div class="header-bar">
        <button class="back-btn" @click="$router.push('/stories')">←</button>
        <div class="header-mid">
          <template v-if="editingTitle">
            <input v-model="titleDraft" class="title-input" maxlength="40" @keyup.enter="saveGroupTitle" />
            <button class="edit-title confirm" @click="saveGroupTitle">✓</button>
          </template>
          <template v-else>
            <h1>{{ groupTitle }}</h1>
            <button v-if="character" class="edit-title" @click="startEditGroupTitle" title="修改标题">✎</button>
          </template>
        </div>
        <div style="width:36px"></div>
      </div>

      <div v-if="character" class="stats">
        <span class="stat">共 {{ chapters.length }} 章</span>
        <span v-if="chapters.length" class="stat dot">·</span>
        <span v-if="chapters.length" class="stat">最近更新 {{ formatDate(chapters[0].createdAt) }}</span>
      </div>

      <div v-if="loading" class="loading">加载中...</div>
      <div v-else-if="!chapters.length" class="empty">
        <p class="empty-title">还没有和 TA 的故事</p>
        <p class="empty-sub">去聊天，等一个重要时刻被写进来</p>
      </div>

      <div v-else class="timeline">
        <div
          v-for="(ch, i) in chapters"
          :key="ch.id"
          class="chapter-card"
          @click="$router.push(`/stories/${characterId}/${ch.id}`)"
        >
          <div class="timeline-rail">
            <span class="node" :class="{ first: i === 0 }"></span>
            <span v-if="i !== chapters.length - 1" class="line"></span>
          </div>
          <div class="chapter-body">
            <div class="chapter-head">
              <span class="chapter-no">第{{ ch.chapterNo }}章</span>
              <span class="chapter-date">{{ formatDate(ch.createdAt) }}</span>
            </div>
            <div class="chapter-title">{{ ch.title }}</div>
            <div v-if="ch.summary" class="chapter-summary">{{ ch.summary }}</div>
            <div v-if="ch.keywords.length" class="chapter-tags">
              <span v-for="k in ch.keywords" :key="k" class="tag">{{ k }}</span>
            </div>
            <div v-if="ch.emotion || ch.eventType" class="chapter-meta">
              <span v-if="ch.eventType">{{ ch.eventType }}</span>
              <span v-if="ch.emotion">{{ ch.emotion }}</span>
            </div>
          </div>
        </div>
      </div>
    </div>
    <div v-if="toast" class="toast">{{ toast }}</div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import { storiesApi } from '../api/stories'
import { parseId } from '../composables/useValidId'
import { useToast } from '../composables/useToast'
import type { StoryChapter, StoryGroupInfo } from '../types'

const route = useRoute()
const characterId = parseId(route.params.characterId)

const character = ref<StoryGroupInfo | null>(null)
const chapters = ref<StoryChapter[]>([])
const loading = ref(true)
const { toast, showToast } = useToast()
// 修改标题：内联输入（原生 prompt 在 App WebView 里不弹窗）
const editingTitle = ref(false)
const titleDraft = ref('')

const groupTitle = computed(() => character.value?.groupTitle || '我们的故事')

onMounted(async () => {
  await load()
})

async function load() {
  loading.value = true
  if (characterId == null) {
    character.value = null
    chapters.value = []
    loading.value = false
    return
  }
  try {
    const res = await storiesApi.getChapters(characterId)
    character.value = res.data.character
    chapters.value = res.data.chapters || []
  } catch {
    character.value = null
    chapters.value = []
  } finally {
    loading.value = false
  }
}

function startEditGroupTitle() {
  titleDraft.value = character.value?.groupTitle || ''
  editingTitle.value = true
}

async function saveGroupTitle() {
  if (characterId == null) return
  const title = titleDraft.value.trim()
  if (!title || title === character.value?.groupTitle) { editingTitle.value = false; return }
  try {
    await storiesApi.updateGroupTitle(characterId, title)
    if (character.value) character.value.groupTitle = title
    editingTitle.value = false
  } catch {
    showToast('修改失败，请稍后重试')
  }
}

function formatDate(iso: string | null): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return '—'
  return `${d.getFullYear()}年${d.getMonth() + 1}月${d.getDate()}日`
}
</script>

<style scoped>
.char-stories-page { height: 100vh; height: 100dvh; overflow-y: auto; -webkit-overflow-scrolling: touch; background: var(--color-bg); padding: calc(30px + var(--safe-top, 0px)) var(--space-4) calc(28px + var(--safe-bottom, 0px)); box-sizing: border-box; }
.container { width: 100%; max-width: 640px; margin: 0 auto; }
.header-bar { display: flex; align-items: center; margin-bottom: var(--space-2); gap: var(--space-3); }
.back-btn { width: 36px; height: 36px; border-radius: 50%; background: var(--color-card); font-size: var(--font-title3); color: var(--color-text-secondary); border: 1px solid var(--color-border); cursor: pointer; flex-shrink: 0; }
@media (hover: hover) {
  .back-btn:hover { background: var(--surface-3); }
}
.header-mid { flex: 1; display: flex; align-items: center; justify-content: center; gap: var(--space-2); }
h1 { font-size: var(--font-title2); text-align: center; color: var(--color-text); }
.edit-title { width: 28px; height: 28px; border-radius: 50%; background: var(--surface-3); color: var(--color-text-secondary); font-size: var(--font-subhead); cursor: pointer; border: none; flex-shrink: 0; }
@media (hover: hover) {
  .edit-title:hover { background: var(--color-border); }
}
.edit-title.confirm { background: var(--color-primary-btn); color: #fff; }
.title-input { flex: 1; min-width: 0; padding: var(--space-2) var(--space-3); border: 1px solid var(--color-primary); border-radius: 10px; font-size: var(--font-headline); font-weight: var(--weight-semibold); color: var(--text-strong); background: var(--surface); outline: none; }

.stats { text-align: center; margin-bottom: var(--space-5); font-size: var(--font-footnote); color: var(--color-text-muted); }
.stat { margin: 0 var(--space-1); }

.loading, .empty { text-align: center; padding: 80px var(--space-5); color: var(--color-text-muted); }
.empty-title { font-size: var(--font-headline); color: var(--color-text); font-weight: var(--weight-semibold); margin-bottom: var(--space-2); }
.empty-sub { font-size: var(--font-footnote); }

.timeline { padding-bottom: var(--space-5); }
.chapter-card { display: flex; gap: var(--space-4); cursor: pointer; padding: var(--space-2) 0; }
.timeline-rail { width: 20px; display: flex; flex-direction: column; align-items: center; flex-shrink: 0; }
.node { width: 12px; height: 12px; border-radius: 50%; background: var(--line); margin-top: var(--space-2); flex-shrink: 0; }
.node.first { background: var(--color-primary); box-shadow: 0 0 0 4px var(--color-primary-soft); }
.line { width: 2px; flex: 1; background: var(--line); margin-top: 2px; }

.chapter-body { flex: 1; min-width: 0; background: var(--color-card); border: 1px solid var(--color-border); border-radius: var(--radius-md); padding: var(--space-4); transition: box-shadow var(--dur-fast), transform var(--dur-fast); }
@media (hover: hover) {
  .chapter-card:hover .chapter-body { box-shadow: var(--shadow-card-hover); transform: translateY(-2px); }
}
.chapter-card:active .chapter-body { transform: scale(0.995); }
.chapter-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: var(--space-2); }
.chapter-no { font-size: var(--font-caption); color: var(--color-primary); font-weight: var(--weight-semibold); }
.chapter-date { font-size: var(--font-tag); color: var(--color-text-muted); }
.chapter-title { font-size: var(--font-body); font-weight: var(--weight-semibold); margin-bottom: var(--space-2); color: var(--color-text); }
.chapter-summary { font-size: var(--font-footnote); color: var(--color-text-secondary); line-height: 1.6; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.chapter-tags { display: flex; flex-wrap: wrap; gap: var(--space-2); margin-top: var(--space-3); }
.tag { font-size: var(--font-tag); padding: 2px var(--space-3); border-radius: 20px; background: var(--color-primary-soft); color: var(--color-primary); }
.chapter-meta { display: flex; gap: var(--space-2); margin-top: var(--space-2); font-size: var(--font-caption); color: var(--color-text-muted); }

.toast { position: fixed; top: 30px; left: 50%; transform: translateX(-50%); background: var(--text-strong); color: var(--surface); padding: var(--space-3) var(--space-5); border-radius: 10px; font-size: var(--font-footnote); z-index: 9999; box-shadow: var(--shadow-pop); }
</style>
