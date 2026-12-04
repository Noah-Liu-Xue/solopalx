import { computed } from 'vue'
import type { RouteLocationNormalizedLoaded } from 'vue-router'

/**
 * 从动态路由参数安全解析出正整数 id。
 * 路由参数缺失/异常（如 'abc'、undefined）时返回 null，调用方据此兜底，
 * 避免 Number(undefined)=NaN 被拼进 URL 或请求路径导致 404/白屏。
 */
export function parseId(raw: unknown): number | null {
  const n = Number(raw)
  return Number.isInteger(n) && n > 0 ? n : null
}

/** 便捷版：从当前 route 的指定 param 提取有效 id，返回 computed<number|null> */
export function useValidId(route: RouteLocationNormalizedLoaded, key: string) {
  return computed<number | null>(() => parseId(route.params[key]))
}
