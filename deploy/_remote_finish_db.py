# -*- coding: utf-8 -*-
"""收尾：① 备份表先 dump 留档再 DROP；② 找到真实 my.cnf 并把 table_open_cache 持久化（带备份+校验+失败回滚）。"""
import asyncio
import os
import shutil
import subprocess
import sys
import time

sys.path.insert(0, "/opt/solopalx/backend")

from sqlalchemy import text  # noqa: E402
from app.database import engine  # noqa: E402

BAK_DIR = "/opt/solopalx/db_bak"
DROP_TABLES = ["role_memories_bak_20261004_1854", "long_term_memories_bak_20261004_1904",
               "long_term_memories_bak_20261004_1854"]
PERSIST = {"table_open_cache": "512"}


def find_cnf() -> str | None:
    try:
        p = subprocess.run(["/www/server/mysql/bin/mysqld", "--verbose", "--help"],
                           capture_output=True, text=True, timeout=120)
        for line in (p.stdout or "").splitlines():
            if "Default options are read from the following files" in line or "my.cnf" in line and "/" in line:
                for tok in line.split():
                    if tok.startswith("/") and tok.endswith(".cnf") and os.path.exists(tok):
                        return tok
    except Exception as e:
        print("  探测失败:", type(e).__name__)
    for cand in ("/etc/my.cnf", "/www/server/mysql/my.cnf", "/etc/mysql/my.cnf"):
        if os.path.exists(cand):
            return cand
    return None


async def main():
    async with engine.connect() as conn:
        creds = None
        with open("/opt/solopalx/backend/.env", encoding="utf-8") as f:
            for line in f:
                if line.startswith("DB_PASSWORD="):
                    creds = line.split("=", 1)[1].strip()
        os.makedirs(BAK_DIR, exist_ok=True)

        print("========== A) 备份表：dump 留档 → DROP ==========")
        for t in DROP_TABLES:
            r = await conn.execute(text(
                "SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=:t"),
                {"t": t})
            if not r.scalar():
                print("  %-34s 不存在，跳过" % t)
                continue
            dump = os.path.join(BAK_DIR, "%s_%d.sql" % (t, int(time.time())))
            p = subprocess.run(["/usr/bin/mysqldump", "-uroot", "-p" + (creds or ""), "ai_gf", t],
                               capture_output=True, text=True, timeout=180)
            if p.returncode != 0 or len(p.stdout) < 200:
                print("  %-34s dump 失败，**不删**：%s" % (t, (p.stderr or "")[:100]))
                continue
            with open(dump, "w", encoding="utf-8") as f:
                f.write(p.stdout)
            print("  %-34s 已留档 %s (%.1f KB)" % (t, dump, len(p.stdout) / 1024))
            await conn.execute(text("DROP TABLE `%s`" % t))
            print("  %-34s 已 DROP" % t)

    print("========== B) table_open_cache 持久化 ==========")
    cnf = find_cnf()
    print("  配置文件:", cnf)
    if not cnf:
        print("  ⚠️ 找不到 my.cnf；运行时已 SET GLOBAL 512，但**重启 MySQL 会回到 128**，需人工补:")
        print("       [mysqld]  table_open_cache=512")
        return
    src = open(cnf, encoding="utf-8", errors="ignore").read()
    if any(l.strip().startswith("table_open_cache") for l in src.splitlines()):
        print("  已存在 table_open_cache 配置，跳过")
        return
    bak = os.path.join(BAK_DIR, "my.cnf.%d" % int(time.time()))
    shutil.copy2(cnf, bak)
    lines = src.splitlines()
    idx = next((i for i, l in enumerate(lines) if l.strip().lower() == "[mysqld]"), None)
    add = ["table_open_cache=512"]
    if idx is None:
        lines += ["[mysqld]"] + add
    else:
        j = idx + 1
        while j < len(lines) and not lines[j].strip().startswith("["):
            j += 1
        lines[j:j] = add
    open(cnf, "w", encoding="utf-8").write("\n".join(lines) + "\n")
    print("  已写入 [mysqld] table_open_cache=512 （备份 %s）" % bak)
    p = subprocess.run(["/www/server/mysql/bin/mysqld", "--verbose", "--help",
                        "--defaults-file=" + cnf], capture_output=True, text=True, timeout=120)
    errs = [l for l in (p.stderr or "").splitlines() if "error" in l.lower() or "unknown variable" in l.lower()]
    if p.returncode != 0 or errs:
        print("  ⚠️ 语法校验失败，回滚：", (p.stderr or "")[:200])
        shutil.copy2(bak, cnf)
        print("  已回滚原配置")
    else:
        print("  校验通过（rc=0，无 error）——下次 MySQL 重启后依然生效")


asyncio.run(main())
print("FINISH_DONE")
