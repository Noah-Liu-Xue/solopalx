# -*- coding: utf-8 -*-
"""部署前只读基线：环境版本 / config.py 残留 / story 表结构 / 候选积压与孤儿 / 反馈行数。"""
import asyncio
import os
import sys

sys.path.insert(0, "/opt/solopalx/backend")

from sqlalchemy import text  # noqa: E402
from app.database import engine  # noqa: E402


async def main():
    print("=== 环境 ===")
    print("python:", sys.version.split()[0])
    try:
        import pydantic
        import pydantic_settings
        print("pydantic:", pydantic.VERSION, "| pydantic_settings:", pydantic_settings.VERSION)
        from pydantic import AliasChoices, Field  # noqa: F401
        print("AliasChoices: OK")
    except Exception as e:
        print("AliasChoices FAILED:", type(e).__name__, e)

    print("=== app/config.py 残留 ===")
    for p in ("/opt/solopalx/backend/app/config.py", "/opt/solopalx/backend/app/config.cpython-310-x86_64-linux-gnu.so"):
        print(" ", p, os.path.exists(p))

    async with engine.connect() as conn:
        print("=== story_candidates 列 ===")
        r = await conn.execute(text(
            "SELECT COLUMN_NAME, COLUMN_TYPE FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='story_candidates' ORDER BY ORDINAL_POSITION"
        ))
        print(" ", [f"{c}:{t}" for c, t in r.fetchall()])

        print("=== story_candidates 索引 ===")
        r = await conn.execute(text(
            "SELECT INDEX_NAME, GROUP_CONCAT(COLUMN_NAME ORDER BY SEQ_IN_INDEX) "
            "FROM information_schema.STATISTICS WHERE TABLE_SCHEMA=DATABASE() "
            "AND TABLE_NAME='story_candidates' GROUP BY INDEX_NAME"
        ))
        for n, cols in r.fetchall():
            print(f"  {n} ({cols})")

        print("=== 候选按 room/status ===")
        r = await conn.execute(text(
            "SELECT room_id, status, COUNT(*) c FROM story_candidates GROUP BY room_id, status "
            "ORDER BY room_id, status"
        ))
        for row in r.fetchall():
            print("  room=%s status=%-8s %s" % tuple(row))

        print("=== pending 积压 TOP ===")
        r = await conn.execute(text(
            "SELECT room_id, COUNT(*) c FROM story_candidates WHERE status='pending' "
            "GROUP BY room_id ORDER BY c DESC LIMIT 10"
        ))
        for row in r.fetchall():
            print("  room=%s pending=%s" % tuple(row))

        print("=== 孤儿候选（source_message_id 指向已删除消息） ===")
        r = await conn.execute(text(
            "SELECT COUNT(*) FROM story_candidates sc LEFT JOIN chat_messages cm "
            "ON cm.id = sc.source_message_id "
            "WHERE sc.source_message_id IS NOT NULL AND cm.id IS NULL"
        ))
        print("  孤儿总数:", r.scalar())
        r = await conn.execute(text(
            "SELECT sc.status, COUNT(*) FROM story_candidates sc LEFT JOIN chat_messages cm "
            "ON cm.id = sc.source_message_id "
            "WHERE sc.source_message_id IS NOT NULL AND cm.id IS NULL GROUP BY sc.status"
        ))
        for row in r.fetchall():
            print("   ", tuple(row))

        print("=== 其他表 ===")
        for t in ("story_chapters", "story_feedback", "story_states", "delay_tasks"):
            r = await conn.execute(text(f"SELECT COUNT(*) FROM {t}"))
            print(f"  {t}: {r.scalar()}")
        r = await conn.execute(text(
            "SELECT kind, status, COUNT(*) FROM delay_tasks GROUP BY kind, status"
        ))
        for row in r.fetchall():
            print("   delay:", tuple(row))

        print("=== .env 键名 ===")
        try:
            from dotenv import dotenv_values
            v = dotenv_values("/opt/solopalx/backend/.env")
            print("  has DB_PASSWORD:", bool(v.get("DB_PASSWORD")))
            print("  has DB_PASS:", bool(v.get("DB_PASS")))
        except Exception as e:
            print("  dotenv read failed:", type(e).__name__, e)


asyncio.run(main())
