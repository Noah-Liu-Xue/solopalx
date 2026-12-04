# -*- coding: utf-8 -*-
"""数据库侧优化（带安全阀）：
A) 备份表清理：先 mysqldump 留档 → 再 DROP（3 张 *_bak_*）
B) 索引使用情况：给出「自启动以来零使用」的索引清单（只报告，不自动删——重启后 uptime 太短，证据不足）
C) MySQL 参数：先 SET GLOBAL（运行时立即生效、可回滚），成功后才写进 my.cnf（带备份 + 语法校验）
"""
import asyncio
import os
import shutil
import subprocess
import sys
import time

sys.path.insert(0, "/opt/solopalx/backend")

from sqlalchemy import text  # noqa: E402
from app.database import engine  # noqa: E402

MYCNF = "/www/server/mysql/my.cnf"
BAK_DIR = "/opt/solopalx/db_bak"
WANT = {"table_open_cache": "512", "skip_name_resolve": "ON"}


async def main():
    async with engine.connect() as conn:
        print("========== A) 备份表 ==")
        r = await conn.execute(text(
            "SELECT TABLE_NAME, TABLE_ROWS FROM information_schema.TABLES "
            "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME LIKE '%\\_bak\\_%'"))
        baks = [(a, b) for a, b in r.fetchall()]
        print("  待处理:", baks)

        print("========== B) 零使用索引（自 MySQL 启动以来，仅报告）==========")
        try:
            r = await conn.execute(text(
                "SELECT OBJECT_NAME, INDEX_NAME, COUNT_STAR FROM "
                "performance_schema.table_io_waits_summary_by_index_usage "
                "WHERE OBJECT_SCHEMA=DATABASE() AND INDEX_NAME IS NOT NULL AND COUNT_STAR=0 "
                "ORDER BY OBJECT_NAME, INDEX_NAME"))
            rows = r.fetchall()
            print("  零使用索引 %d 个:" % len(rows))
            for a, b, c in rows:
                print("    %-22s %-32s count=%s" % (a, b, c))
        except Exception as e:
            print("  查询失败:", type(e).__name__)
        r = await conn.execute(text("SELECT VARIABLE_VALUE FROM performance_schema.global_status WHERE VARIABLE_NAME='Uptime'"))
        up = int(r.scalar() or 0)
        print("  （MySQL uptime = %s 秒 → 该证据只在长时间运行后才有说服力）" % up)

        print("========== C) 参数：运行时 SET GLOBAL ==")
        ok_params = {}
        for k, v in WANT.items():
            try:
                r = await conn.execute(text(
                    "SELECT VARIABLE_NAME, VARIABLE_VALUE FROM performance_schema.global_variables "
                    "WHERE VARIABLE_NAME=:k"), {"k": k})
                before = r.fetchall()
                await conn.execute(text(f"SET GLOBAL {k}={v}"))
                r = await conn.execute(text(
                    "SELECT VARIABLE_NAME, VARIABLE_VALUE FROM performance_schema.global_variables "
                    "WHERE VARIABLE_NAME=:k"), {"k": k})
                after = r.fetchall()
                ok_params[k] = True
                print("  %-20s %s -> %s" % (k, before, after))
            except Exception as e:
                print("  %-20s 设置失败：%s: %s" % (k, type(e).__name__, str(e)[:80]))

        print("  账号 host 分布（skip_name_resolve 的安全性检查）:")
        r = await conn.execute(text("SELECT User, Host FROM mysql.user"))
        for u, h in r.fetchall():
            print("    %s@%s" % (u, h))

    print("========== C2) 持久化到 my.cnf ==")
    lines = [("%s=%s" % (k, v)) for k, v in WANT.items() if ok_params.get(k)]
    if not lines:
        print("  没有成功设置的参数，跳过写文件")
        return
    if not os.path.exists(MYCNF):
        print("  找不到", MYCNF, "→ 跳过（请人工确认路径）")
        return
    src = open(MYCNF, encoding="utf-8", errors="ignore").read()
    print("  当前 my.cnf 里是否已有这些键:")
    for k in WANT:
        print("    %-20s %s" % (k, ("已存在" if any(l.strip().startswith(k + "=") or l.strip().startswith(k + " =") for l in src.splitlines()) else "缺失")))

    add = [l for l in lines if not any(s.strip().startswith(l.split("=")[0] + "=") for s in src.splitlines())]
    if not add:
        print("  两个键都已存在，无需改文件")
        return
    os.makedirs(BAK_DIR, exist_ok=True)
    bak = os.path.join(BAK_DIR, "my.cnf.%d" % int(time.time()))
    shutil.copy2(MYCNF, bak)
    print("  已备份 my.cnf ->", bak)

    out_lines = src.splitlines()
    # 插到第一个 [mysqld] 段的末尾（即下一个 [ 段之前）
    idx = next((i for i, l in enumerate(out_lines) if l.strip().lower() == "[mysqld]"), None)
    if idx is None:
        print("  没找到 [mysqld] 段，追加到文件末尾")
        out_lines += ["[mysqld]"] + add
    else:
        j = idx + 1
        while j < len(out_lines) and not out_lines[j].strip().startswith("["):
            j += 1
        out_lines[j:j] = add
    open(MYCNF, "w", encoding="utf-8").write("\n".join(out_lines) + "\n")
    print("  已写入:", add)

    print("  语法校验（mysqld --verbose --help 只解析配置、不启动服务）:")
    p = subprocess.run(["/www/server/mysql/bin/mysqld", "--verbose", "--help",
                        "--defaults-file=" + MYCNF],
                       capture_output=True, text=True, timeout=120)
    bad = [l for l in (p.stderr or "").splitlines() if "error" in l.lower() or "unknown variable" in l.lower()]
    if p.returncode != 0 or bad:
        print("  ⚠️ 校验失败，回滚 my.cnf：", (p.stderr or "")[:300])
        shutil.copy2(bak, MYCNF)
        print("  已回滚")
    else:
        print("  校验通过（rc=0，无 error 行）")


asyncio.run(main())
print("DB_TUNE_DONE")
