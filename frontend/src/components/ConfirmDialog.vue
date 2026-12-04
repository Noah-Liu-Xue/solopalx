<template>
  <div v-if="state.visible" class="confirm-mask" @click.self="doCancel">
    <div class="confirm-dialog" role="dialog" aria-modal="true" :aria-label="state.title">
      <div class="confirm-icon" aria-hidden="true">
        <svg viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
          <circle cx="12" cy="12" r="9" stroke="currentColor" stroke-width="1.7" />
          <path d="M12 8v5" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" />
          <circle cx="12" cy="16.4" r="1.15" fill="currentColor" />
        </svg>
      </div>

      <h2 class="confirm-title">{{ state.title }}</h2>
      <p class="confirm-message">{{ state.message }}</p>

      <div class="confirm-actions">
        <button v-if="state.cancelText" class="btn-cancel" @click="doCancel">{{ state.cancelText }}</button>
        <button class="btn-confirm" @click="doConfirm">{{ state.confirmText }}</button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { watch } from 'vue'
import { useConfirmDialog, doConfirm, doCancel } from '../composables/useConfirmDialog'

const state = useConfirmDialog()

// 弹窗打开时锁定背景滚动，关闭时恢复
watch(
  () => state.value.visible,
  (v) => {
    document.body.style.overflow = v ? 'hidden' : ''
  }
)
</script>

<style scoped>
/* ===== 遮罩 ===== */
.confirm-mask {
  position: fixed; inset: 0; z-index: 3000;
  background: rgba(0, 0, 0, 0.55);
  backdrop-filter: blur(5px);
  display: flex; align-items: center; justify-content: center;
  padding: var(--space-5);
}

/* ===== 弹窗主体：明显放大，居中，卡片式 ===== */
.confirm-dialog {
  width: 100%; max-width: 400px;
  background: var(--surface);
  border-radius: 20px;
  padding: var(--space-6) var(--space-5) var(--space-5);
  box-shadow: 0 6px 20px rgba(0, 0, 0, 0.12), 0 24px 64px rgba(0, 0, 0, 0.28);
  text-align: center;
  animation: confirm-pop var(--dur-base) var(--ease-ios);
  -webkit-overflow-scrolling: touch;
}
@keyframes confirm-pop {
  from { opacity: 0; transform: translateY(16px) scale(0.96); }
  to { opacity: 1; transform: none; }
}

/* ===== 图标 ===== */
.confirm-icon {
  width: 60px; height: 60px;
  margin: 0 auto var(--space-4);
  border-radius: 50%;
  display: flex; align-items: center; justify-content: center;
  color: var(--color-primary);
  background: var(--color-primary-soft);
}
.confirm-icon svg { width: 32px; height: 32px; }

/* ===== 标题与正文 ===== */
.confirm-title {
  font-size: var(--font-title3); font-weight: var(--weight-bold); color: var(--text-strong);
  margin: 0 0 var(--space-3); letter-spacing: -0.01em;
}
.confirm-message {
  font-size: var(--font-subhead); color: var(--text-soft); line-height: 1.65;
  margin: 0 0 var(--space-2);
  word-break: break-word;
  white-space: pre-wrap;
}

/* ===== 按钮 ===== */
.confirm-actions {
  display: flex; gap: var(--space-3); margin-top: var(--space-5);
}
.btn-confirm {
  flex: 1.6; min-height: 48px; padding: var(--space-4);
  background: var(--color-primary-btn); color: #fff;
  border: none; border-radius: 12px;
  font-size: var(--font-body); font-weight: var(--weight-semibold); cursor: pointer;
  box-shadow: 0 6px 18px var(--color-primary-soft);
  transition: background var(--dur-fast), transform var(--dur-fast), box-shadow var(--dur-fast);
}
@media (hover: hover) {
  .btn-confirm:hover { background: var(--color-primary-strong); }
}
.btn-confirm:active { transform: scale(0.98); }
.btn-cancel {
  flex: 1; min-height: 48px; padding: var(--space-4);
  background: var(--surface); color: var(--text-muted);
  border: 1px solid var(--line); border-radius: 12px;
  font-size: var(--font-subhead); cursor: pointer;
  transition: color var(--dur-fast), border-color var(--dur-fast), background var(--dur-fast), transform var(--dur-fast);
}
@media (hover: hover) {
  .btn-cancel:hover { color: var(--text-soft); border-color: var(--text-muted); background: var(--surface-2); }
}
.btn-cancel:active { transform: scale(0.98); }
</style>
