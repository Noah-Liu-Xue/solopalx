<template>
  <div class="edit-page">
    <div class="container">
      <div class="header-bar">
        <button class="back-btn" @click="$router.back()">←</button>
        <h1>{{ editingId ? '编辑角色' : '创建角色' }}</h1>
        <div style="width:36px"></div>
      </div>

      <div v-if="templates.length" class="templates">
        <div class="templates-title">从模板开始（点击套用）</div>
        <div class="template-list">
          <div v-for="(t, i) in templates" :key="t.name + '-' + i" class="template-chip" @click="applyTemplate(t)">
            <span class="tpl-name">{{ t.name }}</span>
            <span class="tpl-identity">{{ t.identity }}</span>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="form-group">
          <label>名字 *</label>
          <input v-model="form.name" placeholder="角色叫什么" maxlength="30" />
        </div>
        <div class="form-group">
          <label>身份标签</label>
          <input v-model="form.identity" list="identity-options" placeholder="如：女友 / 导师 / 医生，也可自由填" maxlength="20" />
          <datalist id="identity-options">
            <option v-for="tag in identityTags" :key="tag" :value="tag"></option>
          </datalist>
        </div>
        <div class="form-group">
          <label>我们的关系</label>
          <input v-model="form.relationship" placeholder="例如：我是你的男朋友 / 我是来请教你的学生" maxlength="50" />
        </div>
        <div class="form-group">
          <label>性格</label>
          <textarea v-model="form.personality" placeholder="温柔、毒舌、热血……" maxlength="200"></textarea>
        </div>
        <div class="form-group">
          <label>经历 / 背景</label>
          <textarea v-model="form.background_story" placeholder="TA 的故事、设定……" maxlength="2000"></textarea>
        </div>
        <div class="form-group">
          <label>说话风格</label>
          <textarea v-model="form.speaking_style" placeholder="语气词、口头禅、爱用梗……" maxlength="500"></textarea>
        </div>
        <div class="form-group">
          <label>语音音色</label>
          <!-- 二级标签：这里只显示当前音色，点进去在底部面板里换（微信式） -->
          <button type="button" class="voice-entry" @click="voicePickerOpen = true">
            <span class="voice-entry-main">
              <span class="voice-entry-name">{{ currentVoice.name }}</span>
              <span class="voice-entry-desc">{{ currentVoice.desc }}</span>
            </span>
            <span class="voice-entry-arrow">›</span>
          </button>
        </div>
        <div class="form-group">
          <label>开场白</label>
          <input v-model="form.greeting" placeholder="进入聊天时 TA 主动说的第一句话" maxlength="200" />
        </div>
        <div class="form-group">
          <label>头像</label>
          <div class="avatar-row">
            <div class="avatar-preview" :style="avatarStyle">
              <span v-if="!avatarPreview">{{ (form.name || '?').slice(0, 1) }}</span>
            </div>
            <label class="upload-label" for="avatarFile">上传本地图片</label>
            <input id="avatarFile" type="file" accept="image/*" @change="handleAvatarSelect" hidden />
          </div>
        </div>
        <div class="form-group">
          <label>聊天背景图</label>
          <div class="bg-row">
            <label class="upload-label" for="bgFile">选择图片</label>
            <input id="bgFile" type="file" accept="image/*" @change="handleBgSelect" hidden />
            <span class="bg-file-name">{{ bgFileName }}</span>
          </div>
          <div v-if="bgPreview" class="bg-preview">
            <img :src="bgPreview" alt="背景预览" />
            <button type="button" class="remove-btn" title="移除背景图" @click="removeBg">✕</button>
          </div>
        </div>
      </div>

      <button v-if="editingId" class="delete-btn" @click="askDelete" :disabled="deleting">
        {{ deleting ? '删除中…' : '删除角色' }}
      </button>

      <button v-if="editingId && privateRoomId" class="clear-chat-btn" @click="askClearChat" :disabled="clearingChat">
        {{ clearingChat ? '清空中…' : '清空聊天记录' }}
      </button>

      <button class="save-btn" @click="save" :disabled="saving || !form.name">
        {{ saving ? '保存中...' : (editingId ? '保存' : '创建并开始聊天') }}
      </button>
      <div v-if="toast" class="toast">{{ toast }}</div>
    </div>

    <!-- 音色选择：底部升起的二级面板（单选，微信式） -->
    <div v-if="voicePickerOpen" class="voice-sheet-mask" @click="voicePickerOpen = false">
      <div class="voice-sheet" @click.stop>
        <div class="voice-sheet-title">选择语音音色</div>
        <div class="voice-sheet-sub">TA 发语音消息时用的声音，文字回复不受影响</div>
        <div class="voice-sheet-list">
          <button
            v-for="v in VOICE_OPTIONS"
            :key="v.id"
            type="button"
            class="voice-sheet-item"
            :class="{ active: form.voice === v.id }"
            @click="pickVoice(v.id)"
          >
            <span class="voice-sheet-item-main">
              <span class="voice-name">{{ v.name }}</span>
              <span class="voice-desc">{{ v.desc }}</span>
            </span>
            <span v-if="form.voice === v.id" class="voice-check">✓</span>
          </button>
        </div>
        <button type="button" class="voice-sheet-cancel" @click="voicePickerOpen = false">取消</button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useCharactersStore } from '../stores/characters'
import { charactersApi } from '../api/characters'
import { chatApi } from '../api/chat'
import { parseId } from '../composables/useValidId'
import { useToast } from '../composables/useToast'
import { showConfirm } from '../composables/useConfirmDialog'
import { compressImage } from '../utils/imageCompress'
import { resolveAssetUrl } from '../api/client'
import type { CharacterTemplate } from '../types'

const route = useRoute()
const router = useRouter()
const store = useCharactersStore()

const editingId = computed(() => (route.params.id ? parseId(route.params.id) : null))
const templates = computed(() => store.templates)
const identityTags = computed(() => store.identityTags)

const form = ref({
  name: '',
  identity: '朋友',
  relationship: '',
  personality: '',
  background_story: '',
  speaking_style: '',
  greeting: '',
  voice: '',
})

// 内置音色（与后端 speech_service.VOICE_PRESETS 保持一致；未选则后端用默认「晓晓」）
const VOICE_OPTIONS = [
  { id: 'zh-CN-XiaoxiaoNeural', name: '晓晓', desc: '温柔女声' },
  { id: 'zh-CN-XiaoyiNeural', name: '晓伊', desc: '活泼女声' },
  { id: 'zh-CN-liaoning-XiaobeiNeural', name: '晓北', desc: '东北女声' },
  { id: 'zh-CN-shaanxi-XiaoniNeural', name: '晓妮', desc: '陕西女声' },
  { id: 'zh-CN-YunxiNeural', name: '云希', desc: '清朗男声' },
  { id: 'zh-CN-YunjianNeural', name: '云健', desc: '沉稳男声' },
  { id: 'zh-CN-YunyangNeural', name: '云扬', desc: '正派男声' },
  { id: 'zh-CN-YunxiaNeural', name: '云夏', desc: '少年音' },
]

// 音色二级选择面板开关；入口行只展示当前音色
const voicePickerOpen = ref(false)
const currentVoice = computed(
  () => VOICE_OPTIONS.find((v) => v.id === form.value.voice) || VOICE_OPTIONS[0],
)
// 面板里点选：再点一次已选项 = 恢复默认（晓晓）
function pickVoice(id: string) {
  form.value.voice = form.value.voice === id ? '' : id
  voicePickerOpen.value = false
}
const avatarPreview = ref('')
const selectedFile = ref<File | null>(null)
const selectedBgFile = ref<File | null>(null)
const bgPreview = ref('')
const bgFileName = ref('未选择文件')
// 后端已保存的背景图文件名（'' = 当前没有背景）。用于判断「移除」时要不要同步清库
const savedBg = ref('')
const removingBg = ref(false)
const saving = ref(false)
const deleting = ref(false)
const clearingChat = ref(false)
const privateRoomId = ref<number | null>(null)
const { toast, showToast } = useToast()

const avatarStyle = computed(() => {
  if (avatarPreview.value) {
    return { backgroundImage: `url(${avatarPreview.value})`, backgroundSize: 'cover', backgroundPosition: 'center' }
  }
  return {}
})

onMounted(async () => {
  await Promise.all([store.fetchTemplates(), store.fetchIdentityTags()])
  if (editingId.value) {
    try {
      const res = await charactersApi.get(editingId.value)
      const c = res.data
      privateRoomId.value = c.room_id ?? null
      form.value = {
        name: c.name || '',
        identity: c.identity || '朋友',
        relationship: c.relationship || '',
        personality: c.personality || '',
        background_story: c.background_story || '',
        speaking_style: c.speaking_style || '',
        greeting: c.greeting || '',
        voice: c.voice || '',
      }
      if (c.avatar_url) avatarPreview.value = resolveAssetUrl(`/uploads/avatars/${c.avatar_url}`)
      if (c.background_image) {
        bgPreview.value = resolveAssetUrl(`/uploads/backgrounds/${c.background_image}`)
        bgFileName.value = c.background_image
        savedBg.value = c.background_image
      }
    } catch {
      showToast('加载角色失败')
    }
  }
})

function applyTemplate(t: CharacterTemplate) {
  // 音色与模板无关：套用模板时保留用户已选的音色
  const keepVoice = form.value.voice
  form.value = {
    name: t.name,
    identity: t.identity,
    relationship: t.relationship || '',
    personality: t.personality || '',
    background_story: t.background_story || '',
    speaking_style: t.speaking_style || '',
    greeting: t.greeting || '',
    voice: keepVoice,
  }
}

function handleAvatarSelect(e: Event) {
  const file = (e.target as HTMLInputElement).files?.[0]
  if (!file) return
  if (!isSupportedImage(file)) { showToast('仅支持 png/jpg/jpeg/gif/webp/heic 格式的图片'); (e.target as HTMLInputElement).value = ''; return }
  selectedFile.value = file
  if (avatarPreview.value) URL.revokeObjectURL(avatarPreview.value)
  avatarPreview.value = URL.createObjectURL(file)
}

function handleBgSelect(e: Event) {
  const file = (e.target as HTMLInputElement).files?.[0]
  if (!file) return
  if (!isSupportedImage(file)) { showToast('仅支持 png/jpg/jpeg/gif/webp/heic 格式的图片'); (e.target as HTMLInputElement).value = ''; return }
  selectedBgFile.value = file
  if (bgPreview.value) URL.revokeObjectURL(bgPreview.value)
  bgPreview.value = URL.createObjectURL(file)
  bgFileName.value = file.name
}

function isSupportedImage(file: File): boolean {
  const ext = (file.name.split('.').pop() || '').toLowerCase()
  return ['png', 'jpg', 'jpeg', 'gif', 'webp', 'heic', 'heif'].includes(ext)
}

// 移除聊天背景图：清掉本地预览/待上传文件；若后端已存过背景，同时清库，
// 否则刷新后背景会「复活」（编辑角色时只提交 form.value，不含 background_image）
async function removeBg() {
  if (removingBg.value) return
  removingBg.value = true
  try {
    if (editingId.value && savedBg.value) {
      await charactersApi.update(editingId.value, { background_image: '' })
      await store.fetchCharacters()
      savedBg.value = ''
    }
    if (bgPreview.value.startsWith('blob:')) URL.revokeObjectURL(bgPreview.value)
    selectedBgFile.value = null
    bgPreview.value = ''
    bgFileName.value = '未选择文件'
    showToast('已移除聊天背景')
  } catch (err) {
    const detail = (err as any)?.response?.data?.detail
    showToast(typeof detail === 'string' && detail ? detail : '移除失败，请重试')
  } finally {
    removingBg.value = false
  }
}

async function askDelete() {
  const id = editingId.value
  if (!id || deleting.value) return
  showConfirm({
    title: '删除角色',
    message: `确定删除角色「${form.value.name}」吗？删除后其聊天记录与记忆也会一并清理，此操作不可恢复。`,
    confirmText: '删除',
    cancelText: '取消',
    onConfirm: async () => {
      deleting.value = true
      try {
        await store.deleteCharacter(id)
        showToast('已删除')
        router.push('/characters')
      } catch {
        showToast('删除失败，请重试')
      } finally {
        deleting.value = false
      }
    },
  })
}

async function askClearChat() {
  const id = privateRoomId.value
  if (!id || clearingChat.value) return
  showConfirm({
    title: '清空聊天记录',
    message:
      `将永久删除「${form.value.name}」私聊会话的全部聊天记录（不可恢复），` +
      '并清空从这些记录里提取的记忆。已经生成的故事会保留。确定继续吗？',
    confirmText: '清空',
    cancelText: '取消',
    onConfirm: async () => {
      clearingChat.value = true
      try {
        const res = await chatApi.clearMessages(id)
        showToast(res.data?.msg || '已清空聊天记录')
      } catch {
        showToast('清空失败，请稍后再试')
      } finally {
        clearingChat.value = false
      }
    },
  })
}

async function save() {
  if (!form.value.name) return
  saving.value = true
  try {
    let id = editingId.value
    let roomId: number | undefined
    if (id) {
      await store.updateCharacter(id, { ...form.value })
    } else {
      const created = await store.createCharacter({ ...form.value })
      id = created.id
      roomId = created.room_id
    }
    if (selectedFile.value && id) {
      await charactersApi.uploadAvatar(id, await compressImage(selectedFile.value))
    }
    if (selectedBgFile.value && id) {
      await charactersApi.uploadBackground(id, await compressImage(selectedBgFile.value))
    }
    if (editingId.value) {
      const fromRoom = route.query.fromRoom
      if (fromRoom) {
        router.push(`/chat/${fromRoom}`)
      } else {
        router.push('/characters')
      }
    } else if (roomId) {
      router.push(`/chat/${roomId}`)
    } else {
      router.push('/characters')
    }
  } catch (err) {
    const detail = (err as any)?.response?.data?.detail
    showToast(typeof detail === 'string' && detail ? detail : '保存失败')
  } finally {
    saving.value = false
  }
}
</script>

<style scoped>
.edit-page { height: 100vh; height: 100dvh; overflow-y: auto; -webkit-overflow-scrolling: touch; background: var(--color-bg); padding: calc(30px + var(--safe-top, 0px)) var(--space-4) 96px; box-sizing: border-box; }
.container { width: 100%; max-width: 520px; margin: 0 auto; position: relative; z-index: 1; }
.header-bar { display: flex; align-items: center; margin-bottom: var(--space-5); gap: var(--space-3); }
.back-btn { width: 36px; height: 36px; border-radius: 50%; background: var(--color-card); font-size: var(--font-title3); color: var(--color-text-secondary); border: 1px solid var(--color-border); cursor: pointer; }
@media (hover: hover) {
  .back-btn:hover { background: var(--surface-3); }
}
h1 { flex: 1; text-align: center; font-size: var(--font-title2); color: var(--color-text); }

.templates { margin-bottom: var(--space-4); }
.templates-title { font-size: var(--font-footnote); color: var(--color-text-secondary); margin-bottom: var(--space-2); }
.template-list { display: flex; gap: var(--space-2); flex-wrap: wrap; }
.template-chip { display: flex; flex-direction: column; align-items: center; padding: var(--space-2) var(--space-4); background: var(--color-card); border: 1px solid var(--color-border); border-radius: var(--radius-md); cursor: pointer; transition: border-color var(--dur-fast), background var(--dur-fast); }
@media (hover: hover) {
  .template-chip:hover { border-color: var(--color-primary); background: var(--color-primary-soft); }
}
.tpl-name { font-size: var(--font-subhead); font-weight: var(--weight-medium); color: var(--color-text); }
.tpl-identity { font-size: var(--font-tag); color: var(--color-text-secondary); }

.card { background: var(--color-glass); backdrop-filter: blur(16px) saturate(1.4); -webkit-backdrop-filter: blur(16px) saturate(1.4); border: 1px solid var(--color-border); border-radius: var(--radius-lg); padding: var(--space-5); box-shadow: var(--glass-highlight), var(--shadow-card); }
.form-group { margin-bottom: var(--space-4); }
label { display: block; margin-bottom: var(--space-2); font-weight: var(--weight-semibold); font-size: var(--font-subhead); color: var(--color-text); }
input, textarea { width: 100%; padding: var(--space-3) var(--space-4); border: 1px solid var(--color-border-input); border-radius: 12px; font-size: var(--font-subhead); background: var(--color-card); color: var(--color-text); box-sizing: border-box; resize: vertical; transition: border-color var(--dur-fast), box-shadow var(--dur-fast); }
input:focus, textarea:focus { border-color: var(--color-primary); background: var(--color-card); box-shadow: 0 0 0 3px var(--color-primary-soft); outline: none; }
textarea { min-height: 60px; }

/* 音色入口行（微信式：一行显示当前值 + 箭头，点开二级面板选择） */
.voice-entry { width: 100%; display: flex; align-items: center; justify-content: space-between; gap: var(--space-3); padding: var(--space-3) var(--space-4); border-radius: 12px; border: 1px solid var(--color-border-input); background: var(--color-card); cursor: pointer; font-family: inherit; text-align: left; transition: border-color var(--dur-fast), background var(--dur-fast); -webkit-tap-highlight-color: transparent; }
.voice-entry:active { background: var(--surface-2); }
.voice-entry-main { display: flex; align-items: baseline; gap: var(--space-2); min-width: 0; }
.voice-entry-name { font-size: var(--font-subhead); font-weight: var(--weight-semibold); color: var(--color-text); }
.voice-entry-desc { font-size: var(--font-caption); color: var(--color-text-muted); }
.voice-entry-arrow { font-size: var(--font-headline); line-height: 1; color: var(--color-text-muted); flex-shrink: 0; }
.voice-name { font-size: var(--font-subhead); font-weight: var(--weight-semibold); color: var(--color-text); }
.voice-desc { font-size: var(--font-caption); color: var(--color-text-muted); }

/* 音色选择面板：底部升起（微信式二级选择） */
.voice-sheet-mask { position: fixed; inset: 0; z-index: 1200; background: rgba(0, 0, 0, 0.4); display: flex; align-items: flex-end; animation: vsheet-fade var(--dur-fast) var(--ease-ios); }
@keyframes vsheet-fade { from { opacity: 0; } to { opacity: 1; } }
.voice-sheet { width: 100%; max-height: 72vh; overflow-y: auto; background: var(--color-card); border-radius: 20px 20px 0 0; padding: var(--space-5) var(--space-4) calc(16px + var(--safe-bottom, 0px)); box-shadow: 0 -8px 30px rgba(0, 0, 0, 0.18); animation: vsheet-up var(--dur-fast) var(--ease-spring); box-sizing: border-box; }
@keyframes vsheet-up { from { transform: translateY(100%); } to { transform: translateY(0); } }
.voice-sheet-title { font-size: var(--font-headline); font-weight: var(--weight-semibold); color: var(--color-text); text-align: center; margin-bottom: var(--space-2); }
.voice-sheet-sub { font-size: var(--font-caption); color: var(--color-text-muted); text-align: center; margin-bottom: var(--space-4); }
.voice-sheet-list { display: flex; flex-direction: column; }
.voice-sheet-item { display: flex; align-items: center; justify-content: space-between; gap: var(--space-3); padding: var(--space-3) var(--space-2); border: none; background: transparent; cursor: pointer; font-family: inherit; text-align: left; border-bottom: 1px solid var(--color-border); -webkit-tap-highlight-color: transparent; }
.voice-sheet-item:last-child { border-bottom: none; }
.voice-sheet-item:active { background: var(--surface-2); }
.voice-sheet-item-main { display: flex; align-items: baseline; gap: var(--space-2); }
.voice-sheet-item.active .voice-name { color: var(--color-primary); }
.voice-check { color: var(--color-primary); font-size: var(--font-body); font-weight: var(--weight-bold); }
.voice-sheet-cancel { width: 100%; margin-top: var(--space-4); min-height: var(--tap-min); border-radius: 22px; border: none; background: var(--surface-3); color: var(--color-text); font-size: var(--font-subhead); font-family: inherit; cursor: pointer; }
.voice-sheet-cancel:active { background: var(--line); }

.avatar-row { display: flex; align-items: center; gap: var(--space-4); }
.avatar-preview { width: 64px; height: 64px; border-radius: 50%; background: var(--surface-3); border: 2px solid var(--line); display: flex; align-items: center; justify-content: center; font-size: var(--font-title1); color: var(--color-text-muted); flex-shrink: 0; overflow: hidden; }
.upload-label { padding: var(--space-3) var(--space-5); background: var(--surface-2); border: 1px dashed var(--line); border-radius: 25px; cursor: pointer; font-size: var(--font-subhead); color: var(--color-text-secondary); }
@media (hover: hover) {
  .upload-label:hover { background: var(--surface-3); }
}

.bg-row { display: flex; align-items: center; gap: var(--space-3); }
.bg-file-name { font-size: var(--font-footnote); color: var(--color-text-muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 200px; }
.bg-preview { margin-top: var(--space-3); position: relative; display: inline-block; border-radius: 12px; overflow: hidden; border: 2px solid var(--line); }
.bg-preview img { max-width: 220px; max-height: 120px; object-fit: cover; display: block; }
.remove-btn { position: absolute; top: 6px; right: 6px; width: 22px; height: 22px; background: rgba(0,0,0,0.6); color: #fff; border-radius: 50%; font-size: var(--font-caption); line-height: 1; }

.save-btn { position: fixed; bottom: calc(16px + var(--safe-bottom, 0px)); left: 50%; transform: translateX(-50%); width: calc(100% - 40px); max-width: 480px; min-height: 52px; padding: var(--space-4) 0; background: var(--color-primary-btn); color: #fff; border-radius: 25px; font-size: var(--font-subhead); font-weight: var(--weight-semibold); cursor: pointer; box-shadow: 0 8px 20px rgba(244, 88, 106, 0.3); z-index: 10; transition: filter var(--dur-fast), transform var(--dur-fast); border: none; }
@media (hover: hover) {
  .save-btn:hover { filter: brightness(1.05); box-shadow: 0 10px 24px rgba(244, 88, 106, 0.4); }
}
.save-btn:active:not(:disabled) { transform: translateX(-50%) scale(0.99); }
.save-btn:disabled { opacity: 0.5; cursor: not-allowed; box-shadow: none; }
.delete-btn { display: block; width: 100%; min-height: 48px; margin: var(--space-5) 0 var(--space-3); border: 1px solid var(--color-danger); border-radius: 25px; background: transparent; color: var(--color-danger); font-size: var(--font-subhead); font-weight: var(--weight-semibold); cursor: pointer; transition: background var(--dur-fast), color var(--dur-fast); }
@media (hover: hover) {
  .delete-btn:hover { background: var(--color-danger-soft); }
}
.delete-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.clear-chat-btn { display: block; width: 100%; min-height: 48px; margin: 0 0 calc(80px + var(--safe-bottom, 0px)); border: 1px solid var(--color-border-input); border-radius: 25px; background: transparent; color: var(--color-text-secondary); font-size: var(--font-subhead); font-weight: var(--weight-medium); cursor: pointer; transition: background var(--dur-fast), color var(--dur-fast); }
@media (hover: hover) {
  .clear-chat-btn:hover { background: var(--surface-3); }
}
.clear-chat-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.toast { position: fixed; top: 30px; left: 50%; transform: translateX(-50%); background: var(--color-text); color: var(--color-card); padding: var(--space-3) var(--space-5); border-radius: 25px; z-index: 9999; }
</style>
