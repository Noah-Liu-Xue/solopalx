<template>
  <transition name="notify-slide">
    <div v-if="notify" class="ai-notify" @click="open">
      <div class="ai-notify-avatar">{{ (notify.senderName || 'TA').slice(0, 1) }}</div>
      <div class="ai-notify-body">
        <div class="ai-notify-name">{{ notify.senderName }}</div>
        <div class="ai-notify-text">{{ notify.content }}</div>
      </div>
      <button class="ai-notify-close" aria-label="关闭" @click.stop="dismiss">✕</button>
    </div>
  </transition>
</template>

<script setup lang="ts">
import { useGlobalNotify } from '../composables/useGlobalNotify'

const { notify, dismiss, open } = useGlobalNotify()
</script>

<style scoped>
/* 微信式顶部横幅：从顶部滑入，点击进入对应会话 */
.ai-notify {
  position: fixed;
  top: calc(8px + var(--safe-top, 0px));
  left: var(--space-3);
  right: var(--space-3);
  z-index: 9998;
  display: flex;
  align-items: center;
  gap: var(--space-3);
  padding: var(--space-3);
  border-radius: var(--radius-md);
  background: var(--surface);
  border: 1px solid var(--line-soft);
  box-shadow: var(--shadow-pop);
  cursor: pointer;
  max-width: 480px;
  margin: 0 auto;
}
.ai-notify-avatar {
  width: 36px; height: 36px; flex-shrink: 0;
  border-radius: 10px;
  background: var(--color-primary);
  color: #fff; font-size: var(--font-body); font-weight: var(--weight-semibold);
  display: flex; align-items: center; justify-content: center;
}
.ai-notify-body { flex: 1; min-width: 0; }
.ai-notify-name {
  font-size: var(--font-footnote); font-weight: var(--weight-semibold); color: var(--text-strong);
  margin-bottom: 2px;
}
.ai-notify-text {
  font-size: var(--font-footnote); color: var(--text-soft);
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.ai-notify-close {
  flex-shrink: 0; width: 26px; height: 26px; border-radius: 50%;
  background: var(--surface-3); color: var(--text-muted);
  font-size: var(--font-caption); line-height: 1;
  display: flex; align-items: center; justify-content: center;
}
.notify-slide-enter-active { transition: transform var(--dur-base) var(--ease-ios), opacity var(--dur-base) var(--ease-ios); }
.notify-slide-leave-active { transition: transform var(--dur-fast) var(--ease-ios), opacity var(--dur-fast) var(--ease-ios); }
.notify-slide-enter-from,
.notify-slide-leave-to { transform: translateY(-120%); opacity: 0; }
</style>
