# -*- coding: utf-8 -*-
"""把 QQ 邮箱 SMTP 配置写入服务器 .env（先备份，幂等：清掉旧 SMTP_ 行再追加）。"""
import os
import shutil
import time

P = "/opt/solopalx/backend/.env"
BAK_DIR = "/opt/solopalx/db_bak"

SMTP = {
    "SMTP_HOST": "smtp.qq.com",
    "SMTP_PORT": "465",
    "SMTP_USER": "your_email@example.com",
    "SMTP_PASSWORD": "mnjqmrnnlasjbcgc",
    "SMTP_FROM": "your_email@example.com",
    "SMTP_FROM_NAME": "SoloPalX",
}

os.makedirs(BAK_DIR, exist_ok=True)
bak = os.path.join(BAK_DIR, ".env.bak_smtp_%d" % int(time.time()))
shutil.copy2(P, bak)
print("已备份:", bak)

src = open(P, encoding="utf-8").read()
kept = [l for l in src.splitlines() if not l.startswith("SMTP_")]
while kept and kept[-1].strip() == "":
    kept.pop()
kept.append("")
for k, v in SMTP.items():
    kept.append("%s=%s" % (k, v))
open(P, "w", encoding="utf-8").write("\n".join(kept) + "\n")

check = open(P, encoding="utf-8").read()
for k, v in SMTP.items():
    line = "%s=%s" % (k, v)
    got = [l for l in check.splitlines() if l.startswith(k + "=")]
    shown = got[0] if got else "(缺失)"
    if "PASSWORD" in k:
        shown = k + "=***"
    print(" ", shown)
print("ENV_SMTP_DONE")
