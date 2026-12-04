# -*- coding: utf-8 -*-
"""从源图生成 Android launcher 图标全套资源 + 下载页用 icon.png"""
import os
from PIL import Image, ImageDraw

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SRC = os.path.join(_ROOT, "WebAppShell/deploy/app_icon_src.png")
RES = os.path.join(_ROOT, "WebAppShell/app/src/main/res")
DL_ICON = os.path.join(_ROOT, "WebAppShell/deploy/icon-512.png")

src = Image.open(SRC).convert("RGB")
print("source:", src.size, src.mode)

# 源图方形化（居中裁剪成正方形）
w, h = src.size
s = min(w, h)
src = src.crop(((w - s) // 2, (h - s) // 2, (w + s) // 2, (h + s) // 2))

# 背景色：取四角平均
corners = [src.getpixel(p) for p in [(6, 6), (s - 7, 6), (6, s - 7), (s - 7, s - 7)]]
bg = tuple(sum(c[i] for c in corners) // 4 for i in range(3))
print("bg color: #%02X%02X%02X" % bg)


def circular(img: Image.Image) -> Image.Image:
    n = img.size[0]
    big = n * 4
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, big, big), fill=255)
    mask = mask.resize((n, n), Image.LANCZOS)
    out = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    out.paste(img, (0, 0), mask)
    return out


# 1) legacy 图标（API 24/25 及任何回退场景）
for folder, size in {"mipmap-mdpi": 48, "mipmap-hdpi": 72, "mipmap-xhdpi": 96,
                     "mipmap-xxhdpi": 144, "mipmap-xxxhdpi": 192}.items():
    d = os.path.join(RES, folder)
    os.makedirs(d, exist_ok=True)
    img = src.resize((size, size), Image.LANCZOS)
    img.save(os.path.join(d, "ic_launcher.png"))
    circular(img).save(os.path.join(d, "ic_launcher_round.png"))
    print("legacy", folder, size)

# 2) adaptive 前景（108dp 基准，内容居中 72/108 安全区）
for folder, size in {"mipmap-mdpi": 108, "mipmap-hdpi": 162, "mipmap-xhdpi": 216,
                     "mipmap-xxhdpi": 324, "mipmap-xxxhdpi": 432}.items():
    d = os.path.join(RES, folder)
    os.makedirs(d, exist_ok=True)
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    inner = round(size * 72 / 108)
    content = src.resize((inner, inner), Image.LANCZOS)
    off = (size - inner) // 2
    canvas.paste(content, (off, off))
    canvas.save(os.path.join(d, "ic_launcher_foreground.png"))
    print("adaptive-fg", folder, size)

# 3) anydpi-v26 自适应图标定义
v26 = os.path.join(RES, "mipmap-anydpi-v26")
os.makedirs(v26, exist_ok=True)
adp = ('<?xml version="1.0" encoding="utf-8"?>\n'
       '<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">\n'
       '    <background android:drawable="@color/ic_launcher_background"/>\n'
       '    <foreground android:drawable="@mipmap/ic_launcher_foreground"/>\n'
       '</adaptive-icon>\n')
open(os.path.join(v26, "ic_launcher.xml"), "w", newline="\n").write(adp)
open(os.path.join(v26, "ic_launcher_round.xml"), "w", newline="\n").write(adp)

# 4) 背景色资源
values = os.path.join(RES, "values")
os.makedirs(values, exist_ok=True)
open(os.path.join(values, "ic_launcher_background.xml"), "w", newline="\n").write(
    '<?xml version="1.0" encoding="utf-8"?>\n'
    '<resources>\n'
    '    <color name="ic_launcher_background">#%02X%02X%02X</color>\n'
    '</resources>\n' % bg)

# 5) 下载页用 512px
src.resize((512, 512), Image.LANCZOS).save(DL_ICON, "PNG")
print("download icon:", DL_ICON)
print("DONE")
