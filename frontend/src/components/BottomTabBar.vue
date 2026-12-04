<template>
  <nav class="tab-bar" role="navigation" aria-label="底部导航">
    <router-link
      v-for="t in tabs"
      :key="t.path"
      :to="t.path"
      class="tab-item"
      :class="{ active: isActive(t) }"
      :aria-current="isActive(t) ? 'page' : undefined"
    >
      <span class="tab-icon" aria-hidden="true">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"
             stroke-linecap="round" stroke-linejoin="round">
          <template v-if="t.id === 'stories'">
            <path d="M12 5.5C10.5 4 8 4 6.5 5.2c-1.3 1-1.3 3 0 4 1.5 1.2 4.3 1.2 5.5 0 1.2 1.2 4 1.2 5.5 0 1.3-1 1.3-3 0-4C16 4 13.5 4 12 5.5Z" />
            <path d="M12 9.5V19" />
          </template>
          <template v-else-if="t.id === 'groups'">
            <circle cx="9" cy="8.5" r="3.4" />
            <path d="M3.2 19.2c.6-3 2.9-4.9 5.8-4.9s5.2 1.9 5.8 4.9" />
            <path d="M15.2 5.4a3.4 3.4 0 0 1 0 6.2" />
            <path d="M16.6 14.4c1.6.6 2.9 2 3.5 4" />
          </template>
          <template v-else-if="t.id === 'characters'">
            <circle cx="12" cy="8" r="3.5" />
            <path d="M5.5 19.5c.6-3.4 3.2-5.5 6.5-5.5s5.9 2.1 6.5 5.5" />
          </template>
          <template v-else-if="t.id === 'settings'">
            <path d="M4 7h9M17 7h3" />
            <circle cx="14.5" cy="7" r="2.3" />
            <path d="M4 17h3M11 17h9" />
            <circle cx="8.5" cy="17" r="2.3" />
          </template>
        </svg>
        <!-- 未读光晕点：极小极淡的粉色呼吸点（无数字），代表「我在那边等你」 -->
        <iOSBadge v-if="t.id !== 'settings'" mode="glow" :visible="!!glowMap[t.id]" class="tab-glow" />
      </span>
      <span class="tab-label">{{ t.label }}</span>
    </router-link>
  </nav>
</template>

<script setup lang="ts">
import { computed, onMounted, watch } from 'vue'
import { useRoute } from 'vue-router'
import iOSBadge from './common/iOSBadge.vue'
import { useRoomsStore } from '../stores/rooms'
import { useUnreadStore } from '../stores/unread'

const route = useRoute()
const roomsStore = useRoomsStore()
const unread = useUnreadStore()

const tabs = [
  { id: 'characters', label: '角色', path: '/characters' },
  { id: 'groups', label: '群聊', path: '/groups' },
  { id: 'stories', label: '故事', path: '/stories' },
  { id: 'settings', label: '设置', path: '/settings' },
]

function isActive(t: { path: string }): boolean {
  return route.path === t.path
}

// ---- 未读光晕数据源 ----
// 角色 Tab = 私聊房间未读；群聊 Tab = 群房间未读；故事 Tab = 有新章节；设置页不显示
const glowMap = computed<Record<string, boolean>>(() => ({
  characters: unread.totalByType('private') > 0,
  groups: unread.totalByType('group') > 0,
  stories: unread.storyDirty,
  settings: false,
}))

onMounted(() => {
  // 房间列表补全 roomId → 类型映射（notify 推送只带 room_id），首次进入主界面拉一次
  if (!roomsStore.rooms.length) {
    roomsStore.fetchRooms().catch(() => { /* 失败不影响导航 */ })
  }
  // 回到主界面时节流刷新「故事是否有新章节」（60s 节流在 store 内）
  unread.refreshStories(() => import('../api/stories').then((m) => m.storiesApi.getGroups()).then((r) => r.data || []))
})

watch(() => roomsStore.rooms, (rooms) => {
  if (rooms.length) unread.setRoomTypes(rooms)
}, { immediate: true })
</script>

<style scoped>
/* 微信式底部导航：半透明毛玻璃 + 顶部发丝线 + 图标/文字 + 安全区 */
.tab-bar {
  position: fixed;
  left: 0;
  right: 0;
  bottom: 0;
  z-index: 50;
  display: flex;
  /* 系统管理边距（fitsSystemWindows）下 safe-bottom=0：Tab 已在导航栏上方，
     只需少量底部留白（10px）即可贴合微信观感；切回 edge-to-edge 时 safe-bottom 生效自动避让 */
  height: calc(60px + var(--safe-bottom, 0px));
  padding-bottom: calc(var(--safe-bottom, 0px) + 10px);
  background: var(--color-glass-strong);
  backdrop-filter: blur(18px) saturate(1.4);
  -webkit-backdrop-filter: blur(18px) saturate(1.4);
  border-top: 0.5px solid var(--color-border);
}
.tab-item {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 3px;
  text-decoration: none;
  color: var(--text-muted);
  -webkit-tap-highlight-color: transparent;
  transition: color var(--dur-fast) var(--ease-ios);
}
.tab-icon {
  display: flex;
  position: relative;
  width: 24px;
  height: 24px;
}
/* 光晕点贴图标右上角，微微外溢更灵动 */
.tab-glow {
  top: -3px;
  right: -7px;
}
.tab-icon svg {
  width: 24px;
  height: 24px;
}
.tab-label {
  font-size: var(--font-tag);
  line-height: 1;
  letter-spacing: 0.5px;
}
.tab-item.active {
  color: var(--color-primary);
}
.tab-item.active .tab-icon {
  filter: drop-shadow(0 3px 8px rgba(244, 88, 106, 0.35));
}
.tab-item:active {
  opacity: 0.7;
}
.tab-item:focus-visible {
  outline: 2px solid var(--color-primary);
  outline-offset: -2px;
  border-radius: 10px;
}
</style>
