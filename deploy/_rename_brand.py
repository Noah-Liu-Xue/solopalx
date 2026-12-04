# -*- coding: utf-8 -*-
"""品牌更名：NianAn/念安 → SoloPalX + 新 favicon + 启动页新 logo。逐文件精确替换并报告。"""
import os
import io

EDITS = [
    # (路径, [(旧, 新), ...])
    (os.path.join(_ROOT, "WebAppShell/app/src/main/res/values/strings.xml"),
     [(">念安<", ">SoloPalX<")]),
    (os.path.join(_ROOT, "WebAppShell/app/src/main/res/values/ic_launcher_background.xml"),
     [("#F5EBE1", "#FFFFFF")]),
    (os.path.join(_ROOT, "frontend/index.html"),
     [("<title>NianAn</title>", "<title>SoloPalX</title>"),
      ('<meta name="viewport"',
       '<link rel="icon" type="image/png" href="/icons/app-logo-64.png" />\n    <meta name="viewport"'),
      ('<div class="splash-logo"></div>',
       '<img class="splash-logo" src="/icons/app-logo.png" alt="SoloPalX" />'),
      ('''      .splash-logo {
        width: 60px; height: 60px; border-radius: 18px;
        background: linear-gradient(135deg, #ff9a9e, #e9556a);
        box-shadow: 0 10px 28px rgba(233, 85, 106, 0.35);
        animation: splash-breathe 1.6s ease-in-out infinite;
      }''',
       '''      .splash-logo {
        width: 72px; height: 72px; border-radius: 18px; display: block;
        box-shadow: 0 10px 28px rgba(196, 30, 58, 0.28);
        animation: splash-breathe 1.6s ease-in-out infinite;
      }''')]),
    (os.path.join(_ROOT, "frontend/src/views/SettingsView.vue"),
     [("念安数据导出-", "SoloPalX数据导出-")]),
    (os.path.join(_ROOT, "backend/app/config.py"),
     [('smtp_from_name: str = "念安"', 'smtp_from_name: str = "SoloPalX"')]),
    (os.path.join(_ROOT, "backend/app/services/verify_code_service.py"),
     [("念安 · {purpose_text}验证码", "SoloPalX · {purpose_text}验证码"),
      (r'Header(f"念安 · {purpose_text}验证码 {code}", "utf-8")',
       r'Header(f"SoloPalX · {purpose_text}验证码 {code}", "utf-8")')]),
    (os.path.join(_ROOT, "deploy/apk_download_page.html"),
     [("<title>念安 - App 下载</title>", "<title>SoloPalX - App 下载</title>"),
      ('alt="念安"', 'alt="SoloPalX"'),
      ("<h1>念安</h1>", "<h1>SoloPalX</h1>")]),
    (os.path.join(_ROOT, "deploy/_remote_set_smtp.py"),
     [('"SMTP_FROM_NAME": "念安"', '"SMTP_FROM_NAME": "SoloPalX"')]),
]

for path, pairs in EDITS:
    src = io.open(path, encoding="utf-8").read()
    changed = 0
    for old, new in pairs:
        n = src.count(old)
        if n == 0:
            print(f"  ⚠️ 未命中: {path} :: {old[:60]!r}")
            continue
        src = src.replace(old, new)
        changed += n
    io.open(path, "w", encoding="utf-8", newline="").write(src)
    print(f"  ✓ {changed} 处替换: {path}")

# 终检：还有没有漏网旧名
import subprocess

# 仓库根目录（脚本位于 <repo>/deploy/ 下）
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
print("== 残留检查 ==")
for root, pats in (("frontend", ("NianAn", "念安")), ("backend/app", ("NianAn", "念安")),
                   (r"WebAppShell/app/src/main", ("NianAn", "念安"))):
    r = subprocess.run(["grep", "-rn", "-e", pats[0], "-e", pats[1], os.path.join(_ROOT, root)],
                       capture_output=True, text=True)
    out = [l for l in (r.stdout or "").splitlines()
           if l and not l.endswith(".map") and "node_modules" not in l and ":0" not in l]
    print(f"  {root}: {len(out)} 处残留")
    for l in out[:6]:
        print("    ", l[:120])
print("RENAME_DONE")
