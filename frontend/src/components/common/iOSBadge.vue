<template>
  <Transition name="ios-badge">
    <span
      v-if="shown"
      class="ios-badge"
      :class="[`mode-${mode}`, { breathing: mode === 'glow' }]"
      aria-hidden="true"
    >
      <Transition name="ios-badge-num" mode="out-in">
        <span v-if="mode === 'number'" :key="display" class="ios-badge-num">{{ display }}</span>
      </Transition>
    </span>
  </Transition>
</template>

<script setup lang="ts">
import { computed } from 'vue'

/**
 * iOSBadge —— 苹果风未读徽标（克制的陪伴感，不是工业角标）。
 *
 * 三种形态：
 * - number：毛玻璃胶囊数字（角色列表 / 群聊列表），半透明珊瑚粉底 + 深粉数字；
 * - dot：6px 小红点（故事卡片），降饱和珊瑚粉，安静等待被发现；
 * - glow：呼吸光晕点（底部 Tab 图标右上角），opacity 0.4→1.0 循环，代表「我在那边等你」。
 *
 * 动效（苹果的灵魂）：
 * - 出现：弹簧缩放 0.6 → 1.1 → 1.0（cubic-bezier(0.175, 0.885, 0.32, 1.275)），像冒出水面的气泡；
 * - 消失：先缩小到 0.8 再淡出，温柔地「溶解」掉；
 * - 数字变化：数字向上滑动切换（2 → 1 时的小动画）。
 *
 * 定位：组件根元素 position:absolute，由父级（position:relative 的头像/图标容器）
 * 通过 class 或 style 传入 top/right 精准微调；pointer-events:none 不挡点击。
 */
const props = withDefaults(
  defineProps<{
    /** 数字模式的未读数（0 = 自动隐藏） */
    count?: number
    /** 徽标形态 */
    mode?: 'number' | 'dot' | 'glow'
    /** dot / glow 模式的显示开关 */
    visible?: boolean
    /** 超过该值显示 "99+" */
    max?: number
  }>(),
  { count: 0, mode: 'number', visible: false, max: 99 },
)

const display = computed(() => {
  const n = props.count || 0
  return n > props.max ? `${props.max}+` : String(n)
})

const shown = computed(() => (props.mode === 'number' ? props.count > 0 : props.visible))
</script>

<style scoped>
.ios-badge {
  position: absolute;
  z-index: 5;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  pointer-events: none;
  user-select: none;
  -webkit-user-select: none;
  transform-origin: center;
  max-width: 64px;
}

/* ===== 数字胶囊：半透明珊瑚粉毛玻璃 ===== */
.mode-number {
  min-width: 18px;
  height: 18px;
  padding: 2px 6px;
  border-radius: 999px;
  background: rgba(255, 107, 107, 0.15);
  -webkit-backdrop-filter: blur(10px);
  backdrop-filter: blur(10px);
  box-shadow: inset 0 0 0 0.5px rgba(255, 107, 107, 0.22);
}
.ios-badge-num {
  font-size: var(--font-tag);
  line-height: 1;
  font-weight: var(--weight-medium);
  color: #ff6b6b;
  font-family: 'SF Pro Text', 'PingFang SC', -apple-system, sans-serif;
  letter-spacing: 0.2px;
}

/* ===== 纯红点：故事卡片右上角 ===== */
.mode-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: rgba(255, 107, 107, 0.7);
  box-shadow: 0 0 6px rgba(255, 107, 107, 0.35);
}

/* ===== 光晕点：底部 Tab，呼吸闪烁 ===== */
.mode-glow {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #ff6b6b;
  box-shadow:
    0 0 8px 2px rgba(255, 107, 107, 0.4),
    0 0 2px 1px rgba(255, 107, 107, 0.3);
}
.breathing {
  animation: ios-badge-breathe 2.6s ease-in-out infinite;
}
@keyframes ios-badge-breathe {
  0%, 100% { opacity: 0.4; }
  50% { opacity: 1; }
}

/* ===== 出现：气泡冒出水面（弹簧缩放） ===== */
.ios-badge-enter-active {
  animation: ios-badge-pop 0.4s cubic-bezier(0.175, 0.885, 0.32, 1.275);
}
@keyframes ios-badge-pop {
  0% { transform: scale(0.6); opacity: 0; }
  60% { transform: scale(1.1); opacity: 1; }
  100% { transform: scale(1); opacity: 1; }
}

/* ===== 消失：先缩小再温柔溶解 ===== */
.ios-badge-leave-active {
  animation: ios-badge-dissolve 0.32s ease forwards;
  pointer-events: none;
}
@keyframes ios-badge-dissolve {
  0% { transform: scale(1); opacity: 1; }
  35% { transform: scale(0.8); opacity: 1; }
  100% { transform: scale(0.8); opacity: 0; }
}

/* ===== 数字变化：向上滑动切换 ===== */
.ios-badge-num-enter-active,
.ios-badge-num-leave-active {
  transition: transform var(--dur-fast) var(--ease-ios), opacity var(--dur-fast) var(--ease-ios);
}
.ios-badge-num-enter-from {
  transform: translateY(70%);
  opacity: 0;
}
.ios-badge-num-leave-to {
  transform: translateY(-70%);
  opacity: 0;
}

/* ===== 深色模式：底色稍亮、数字提亮一档，保持对比 ===== */
:global(html[data-theme="dark"]) .mode-number {
  background: rgba(255, 107, 107, 0.22);
  box-shadow: inset 0 0 0 0.5px rgba(255, 107, 107, 0.3);
}
:global(html[data-theme="dark"]) .ios-badge-num {
  color: #ff8585;
}
</style>
