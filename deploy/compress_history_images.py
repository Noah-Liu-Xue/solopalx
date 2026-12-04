# -*- coding: utf-8 -*-
"""一次性压缩历史大图（压缩功能上线前上传的 1MB+ PNG 头像/背景图），并同步 DB 里的文件后缀。

在服务器 /opt/solopalx/backend 下用 venv 运行：
  PYTHONPATH=/opt/solopalx/backend venv/bin/python /tmp/compress_history_images.py
"""
import asyncio
import io
import sys
from pathlib import Path

from PIL import Image

UPLOAD = Path("/opt/solopalx/backend/uploads")
TARGETS = {"avatars": 512, "backgrounds": 1080}
MIN_BYTES = 150 * 1024   # 只处理 >150KB 的图（小图压缩收益低，不动）
QUALITY = 82


def compress(path: Path, edge: int) -> bytes:
    img = Image.open(path)
    img.load()
    if img.mode in ("RGBA", "LA", "P"):
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.split()[-1])
        img = bg
    else:
        img = img.convert("RGB")
    w, h = img.size
    L = max(w, h)
    if L > edge:
        r = edge / L
        img = img.resize((max(1, int(w * r)), max(1, int(h * r))), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=QUALITY, optimize=True)
    return buf.getvalue()


def main():
    renamed = []
    total_saved = 0
    for sub, edge in TARGETS.items():
        d = UPLOAD / sub
        if not d.exists():
            continue
        for f in sorted(d.iterdir()):
            if not f.is_file():
                continue
            if f.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
                continue
            try:
                size = f.stat().st_size
                if size < MIN_BYTES:
                    continue
                out = compress(f, edge)
                if len(out) >= size:
                    print(f"SKIP(no gain) {sub}/{f.name} {size}")
                    continue
                newf = f.with_suffix(".jpg")
                newf.write_bytes(out)
                if newf.name != f.name:
                    f.unlink()
                renamed.append((f.name, newf.name))
                total_saved += size - len(out)
                print(f"OK {sub}/{f.name} {size} -> {len(out)}")
            except Exception as e:
                print(f"SKIP(err) {sub}/{f.name}: {e}")
    print(f"压缩完成：{len(renamed)} 个文件，共省 {total_saved // 1024} KB")

    if not renamed:
        print("无 DB 更新")
        return

    async def update_db():
        import sqlalchemy as sa
        sys.path.insert(0, "/opt/solopalx/backend")
        from app.database import engine
        cols = [
            ("characters", "avatar_url"),
            ("characters", "background_image"),
            ("chat_rooms", "avatar_url"),
            ("chat_rooms", "background_image"),
            ("users", "avatar_url"),
        ]
        n = 0
        async with engine.begin() as conn:
            for old, new in renamed:
                for tbl, col in cols:
                    r = await conn.execute(
                        sa.text(f"UPDATE {tbl} SET {col}=:new WHERE {col}=:old"),
                        {"new": new, "old": old},
                    )
                    n += r.rowcount
        print(f"DB 更新：{n} 行")

    asyncio.run(update_db())


if __name__ == "__main__":
    main()
