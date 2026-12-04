# -*- coding: utf-8 -*-
"""SoloPalX 品牌图标生成：源图(1280 RGB) → Android mipmap 全密度 + Web 资产。"""
from PIL import Image, ImageDraw

SRC = os.environ.get("LOGO_SRC", "assets/logo.png")   # 源图：默认 assets/logo.png，可用环境变量覆盖
RES = os.path.join(_ROOT, "WebAppShell/app/src/main/res")
WEB = os.path.join(_ROOT, "frontend/public")
STAGE = os.path.join(_ROOT, "_archive/solopalx_icons")

im = Image.open(SRC).convert("RGB")
print("源图:", im.size)
# 非正方形时居中裁方，避免拉伸变形
w, h = im.size
if w != h:
    side = min(w, h)
    im = im.crop(((w - side) // 2, (h - side) // 2, (w + side) // 2, (h + side) // 2))
    print("居中裁方 →", im.size)

# 底色自动取样自图片四角（米白/纯白都能自适应），让前景/圆形图标与原图无缝
_corners = [im.getpixel(p) for p in [(2, 2), (im.size[0] - 3, 2), (2, im.size[1] - 3), (im.size[0] - 3, im.size[1] - 3)]]
BG = tuple(sum(c[i] for c in _corners) // len(_corners) for i in range(3))
print("取样底色:", BG)
_bg_hex = "".join(f"{c:02X}" for c in BG)

# 同步自适应图标背景色资源（Android 8+ 桌面图标的底色）
_xml = f'<?xml version="1.0" encoding="utf-8"?>\n<resources>\n    <color name="ic_launcher_background">#{_bg_hex}</color>\n</resources>\n'
with open(rf"{RES}\values\ic_launcher_background.xml", "w", encoding="utf-8") as f:
    f.write(_xml)
print("ic_launcher_background.xml →", f"#{_bg_hex}")

DENS = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}
FG = {"mdpi": 108, "hdpi": 162, "xhdpi": 216, "xxhdpi": 324, "xxxhdpi": 432}

import os

# 仓库根目录（脚本位于 <repo>/deploy/ 下）
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.makedirs(STAGE, exist_ok=True)

# 1) 普通启动图标：整图满幅
for d, s in DENS.items():
    im.resize((s, s), Image.LANCZOS).save(rf"{RES}\mipmap-{d}\ic_launcher.png")

# 2) 圆形启动图标：白底圆 + 图标居中占 78%（不裁切画作线条）
for d, s in DENS.items():
    canvas = Image.new("RGB", (s, s), BG)
    inner = int(s * 0.78)
    logo = im.resize((inner, inner), Image.LANCZOS)
    mask = Image.new("L", (s * 4, s * 4), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, s * 4, s * 4), fill=255)
    canvas.paste(logo, ((s - inner) // 2, (s - inner) // 2))
    m = mask.resize((s, s), Image.LANCZOS)
    out = Image.composite(canvas, Image.new("RGB", (s, s), BG), m)
    out.save(rf"{RES}\mipmap-{d}\ic_launcher_round.png")

# 3) 自适应图标前景：白底画布 + 图标占中央 66%（自适应图标安全区），背景色资源改纯白
for d, s in FG.items():
    canvas = Image.new("RGB", (s, s), BG)
    inner = int(s * 0.66)
    logo = im.resize((inner, inner), Image.LANCZOS)
    canvas.paste(logo, ((s - inner) // 2, (s - inner) // 2))
    canvas.save(rf"{RES}\mipmap-{d}\ic_launcher_foreground.png")

# 4) Web 资产：应用 logo（启动页/收藏夹图标）+ 下载页 512 图
im.resize((256, 256), Image.LANCZOS).save(rf"{WEB}\icons\app-logo.png")
im.resize((64, 64), Image.LANCZOS).save(rf"{WEB}\icons\app-logo-64.png")
im.resize((512, 512), Image.LANCZOS).save(rf"{STAGE}\icon-512.png")

print("生成完成：")
for p in (rf"{RES}\mipmap-xxxhdpi\ic_launcher.png",
          rf"{RES}\mipmap-xxxhdpi\ic_launcher_round.png",
          rf"{RES}\mipmap-xxxhdpi\ic_launcher_foreground.png",
          rf"{WEB}\icons\app-logo.png",
          rf"{STAGE}\icon-512.png"):
    print("  ", p, os.path.getsize(p), "bytes")
print("ICONS_DONE")
