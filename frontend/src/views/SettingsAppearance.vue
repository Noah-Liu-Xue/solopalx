<template>
  <div class="sub-page">
    <div class="header-bar">
      <button class="back-btn" @click="$router.back()" aria-label="返回">←</button>
      <h1>外观</h1>
      <div class="header-spacer"></div>
    </div>

    <p class="desc">选择显示主题；「跟随系统」会随手机深色模式自动切换。</p>

    <div class="theme-options">
      <button
        v-for="opt in themeOptions"
        :key="opt.value"
        type="button"
        class="theme-option"
        :class="{ active: themeMode === opt.value }"
        @click="setThemeMode(opt.value)"
      >
        <span class="theme-swatch" :class="opt.value"></span>
        <span class="theme-label">{{ opt.label }}</span>
      </button>
    </div>
  </div>
</template>

<script setup lang="ts">
import { useTheme, type ThemeMode } from '../composables/useTheme'

const { mode: themeMode, setMode: setThemeMode } = useTheme()
const themeOptions: { value: ThemeMode; label: string }[] = [
  { value: 'system', label: '跟随系统' },
  { value: 'light', label: '浅色' },
  { value: 'dark', label: '深色' },
]
</script>

<style scoped>
.sub-page {
  min-height: 100vh;
  min-height: 100dvh;
  background: var(--color-bg);
  padding: var(--safe-top, 0px) var(--space-4) calc(32px + var(--safe-bottom, 0px));
  box-sizing: border-box;
}
.header-bar { display: flex; align-items: center; padding: var(--space-4) 0; }
.header-spacer { width: 36px; }
.back-btn {
  width: 36px; height: 36px; border-radius: 10px;
  background: transparent; border: none; font-size: var(--font-title3); color: var(--text-soft); cursor: pointer;
}
@media (hover: hover) {
  .back-btn:hover { background: var(--surface-3); }
}
h1 { flex: 1; text-align: center; font-size: var(--font-headline); font-weight: var(--weight-bold); color: var(--text-strong); margin: 0; }
.desc { font-size: var(--font-footnote); color: var(--text-muted); line-height: 1.6; margin: var(--space-1) var(--space-2) var(--space-5); }
.theme-options { display: flex; gap: var(--space-3); }
.theme-option {
  flex: 1; display: flex; flex-direction: column; align-items: center; gap: var(--space-3);
  padding: var(--space-5) var(--space-2); border-radius: 14px; background: var(--surface);
  border: 1.5px solid var(--line); color: var(--text-soft);
  font-size: var(--font-footnote); font-weight: var(--weight-medium); cursor: pointer;
  transition: border-color var(--dur-fast), transform var(--dur-fast);
}
.theme-option:active { transform: scale(.97); }
.theme-option.active { border-color: var(--color-primary); color: var(--color-primary); }
.theme-swatch { width: 44px; height: 44px; border-radius: 50%; border: 1px solid var(--line); position: relative; overflow: hidden; }
.theme-swatch.light { background: linear-gradient(135deg, #ffffff 50%, #efefef 50%); }
.theme-swatch.dark { background: linear-gradient(135deg, #2b2b33 50%, #17171b 50%); }
.theme-swatch.system { background: linear-gradient(135deg, #ffffff 50%, #17171b 50%); }
.theme-label { white-space: nowrap; }
</style>
