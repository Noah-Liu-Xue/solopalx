// 图片上传前的客户端压缩：把手机拍照的几 MB 原图压到几百 KB，大幅提升上传速度。
// 原理：canvas 绘制 -> 等比缩放到最长边 MAX_EDGE -> 导出 JPEG(质量 QUALITY)。

const MAX_EDGE = 1080 // 最长边像素，头像/背景/聊天图都足够清晰
const QUALITY = 0.85 // JPEG 质量
const MIN_SIZE_BYTES = 200 * 1024 // 原图已小于 200KB 则不压缩，避免无谓重编码

// HEIC/HEIF 浏览器无法用 canvas 解码，直接原样返回（后端已支持 .heic/.heif 存储）
const HEIC_EXTS = ['heic', 'heif']

export function isHeic(file: File): boolean {
  const ext = (file.name.split('.').pop() || '').toLowerCase()
  return HEIC_EXTS.includes(ext)
}

/**
 * 压缩图片文件。不可压缩（HEIC）或无需压缩（已足够小）时原样返回。
 * 压缩失败（解码异常等）时降级返回原文件，保证上传不因压缩中断。
 */
export async function compressImage(file: File): Promise<File> {
  if (isHeic(file)) return file
  if (file.size < MIN_SIZE_BYTES) return file

  try {
    const dataUrl = await readAsDataURL(file)
    const img = await loadImage(dataUrl)
    const { width, height } = scaledSize(img.naturalWidth, img.naturalHeight)

    const canvas = document.createElement('canvas')
    canvas.width = width
    canvas.height = height
    const ctx = canvas.getContext('2d')
    if (!ctx) return file
    ctx.drawImage(img, 0, 0, width, height)

    const blob = await canvasToBlob(canvas, 'image/jpeg', QUALITY)
    if (!blob || blob.size >= file.size) return file // 压缩没变小就保留原图

    const name = file.name.replace(/\.[^.]+$/, '') + '.jpg'
    return new File([blob], name, { type: 'image/jpeg' })
  } catch {
    return file // 任何异常都降级为原文件，不阻断上传
  }
}

function readAsDataURL(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(reader.result as string)
    reader.onerror = () => reject(reader.error)
    reader.readAsDataURL(file)
  })
}

function loadImage(src: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const img = new Image()
    img.onload = () => resolve(img)
    img.onerror = () => reject(new Error('image load failed'))
    img.src = src
  })
}

function scaledSize(w: number, h: number): { width: number; height: number } {
  const max = Math.max(w, h)
  if (max <= MAX_EDGE) return { width: w, height: h }
  const ratio = MAX_EDGE / max
  return { width: Math.round(w * ratio), height: Math.round(h * ratio) }
}

function canvasToBlob(canvas: HTMLCanvasElement, type: string, quality: number): Promise<Blob | null> {
  return new Promise((resolve) => {
    canvas.toBlob((blob) => resolve(blob), type, quality)
  })
}
