"""一次性脚本：压缩 uploads/chat 下的历史大图（> 300KB），先备份再覆盖。

安全原则：保持「同名 + 同格式」覆盖，绝不改名，避免破坏 chat_messages.image_url 引用。
- jpg/jpeg：resize 1080px + 重编码 JPEG q82
- png：resize 1080px + optimize PNG（保留透明）
- webp：resize 1080px + 重编码 webp
- gif/heic/heif：跳过（动图丢帧 / Pillow 无法解码）
压缩后更小才覆盖，否则保留原图。
"""
import io
import shutil
import time
from pathlib import Path

UPLOAD_CHAT = Path("/opt/solopalx/backend/uploads/chat")
BACKUP_DIR = Path(f"/opt/solopalx/chat_images_backup.{int(time.time())}")

MAX_EDGE = 1080
JPEG_QUALITY = 82
MIN_COMPRESS_BYTES = 300 * 1024

SKIP_EXTS = {".gif", ".heic", ".heif"}

from PIL import Image  # noqa: E402


def compress(content: bytes, suffix: str) -> bytes:
    """同格式压缩，返回新内容（未变小则返回原内容）。"""
    try:
        img = Image.open(io.BytesIO(content))
        img.load()
        w, h = img.size
        longest = max(w, h)
        if longest > MAX_EDGE:
            ratio = MAX_EDGE / longest
            img = img.resize((max(1, int(w * ratio)), max(1, int(h * ratio))), Image.LANCZOS)
        buf = io.BytesIO()
        if suffix == ".png":
            img.save(buf, format="PNG", optimize=True)
        elif suffix == ".webp":
            img.save(buf, format="WEBP", quality=JPEG_QUALITY, optimize=True)
        else:  # jpg/jpeg
            if img.mode in ("RGBA", "LA", "P"):
                img = img.convert("RGB")
            img.save(buf, format="JPEG", quality=JPEG_QUALITY, optimize=True)
        out = buf.getvalue()
        return out if len(out) < len(content) else content
    except Exception as e:
        print("  压缩失败，保留原图:", e)
        return content


def main():
    files = sorted(UPLOAD_CHAT.iterdir()) if UPLOAD_CHAT.exists() else []
    if not files:
        print("uploads/chat 不存在或为空")
        return
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    total_saved = 0
    changed = 0
    for f in files:
        if not f.is_file():
            continue
        suffix = f.suffix.lower()
        if suffix not in {".png", ".jpg", ".jpeg", ".webp", ".gif", ".heic", ".heif"}:
            continue
        if suffix in SKIP_EXTS:
            continue
        size = f.stat().st_size
        if size <= MIN_COMPRESS_BYTES:
            continue
        content = f.read_bytes()
        new_content = compress(content, suffix)
        if new_content == content:
            print(f"  {f.name}: {size} -> 跳过(无法压缩或未变小)")
            continue
        shutil.copy2(f, BACKUP_DIR / f.name)  # 先备份原图
        f.write_bytes(new_content)  # 同名覆盖
        print(f"  {f.name}: {size} -> {len(new_content)} (-{(size - len(new_content)) / 1024:.0f}KB)")
        total_saved += size - len(new_content)
        changed += 1
    print(f"\n共压缩 {changed} 张，节省 {total_saved / 1024 / 1024:.2f} MB")
    print(f"原图备份目录: {BACKUP_DIR}")


if __name__ == "__main__":
    main()
