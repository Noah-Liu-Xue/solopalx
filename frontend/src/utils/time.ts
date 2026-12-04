// 后端时间字段统一处理：
// - 聊天/故事等接口走 utc_iso()，返回带 +08:00 后缀的 GMT+8 ISO，new Date() 可直接正确解析，
//   原始字符串本身即为北京时间墙钟；
// - 个别接口可能仍返回裸 isoformat()（无时区后缀），new Date() 会按浏览器本地时区
//   解析导致显示成 UTC 墙上时间（差 8 小时）。这里统一兜底：无时区后缀一律按 UTC 补 Z。
export function parseServerTime(iso?: string | null): Date | null {
  if (!iso) return null
  let s = String(iso).trim()
  if (!s) return null
  // 无时区后缀（也不以 Z 结尾）→ 视为 UTC，补 Z；空格分隔的 "2026-09-26 10:00:00" 先转 T
  if (!/[zZ]$/.test(s) && !/[+-]\d{2}:?\d{2}$/.test(s)) {
    s = s.replace(' ', 'T') + (s.endsWith('Z') ? '' : 'Z')
  }
  const d = new Date(s)
  return Number.isNaN(d.getTime()) ? null : d
}

// 格式化为本地（中国）时间：2026-09-26 18:05
export function formatServerTime(iso?: string | null): string {
  const d = parseServerTime(iso)
  if (!d) return '—'
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}
