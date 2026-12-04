# -*- coding: utf-8 -*-
"""只读诊断：兜底文案「没听清」消息的分布 / meta / 最近的流式失败日志。"""
import asyncio
import json
import sys

sys.path.insert(0, "/opt/solopalx/backend")

from sqlalchemy import text  # noqa: E402
from app.database import engine  # noqa: E402

PAT = "%没听清%"


async def main():
    async with engine.connect() as conn:
        async def show(title, sql, **kw):
            r = await conn.execute(text(sql), kw)
            print(title)
            rows = r.fetchall()
            if not rows:
                print("    (无)")
            for row in rows:
                print("   ", tuple(row))
            return rows

        print("=== 兜底文案消息总数 / 按房间 ===")
        await show("总数:", "SELECT COUNT(*) FROM chat_messages WHERE content LIKE :p", p=PAT)
        await show("按房间:", "SELECT room_id, COUNT(*) FROM chat_messages WHERE content LIKE :p "
                            "GROUP BY room_id ORDER BY 2 DESC", p=PAT)
        await show("按时间(最近 10 条):",
                   "SELECT id, room_id, role, is_proactive, created_at FROM chat_messages "
                   "WHERE content LIKE :p ORDER BY id DESC LIMIT 10", p=PAT)

        print("=== 最近一条的 meta（看 usage / finish_reason）===")
        rows = await show("meta:", "SELECT id, room_id, created_at, meta FROM chat_messages "
                                   "WHERE content LIKE :p ORDER BY id DESC LIMIT 3", p=PAT)
        for _id, room, ts, meta in rows:
            print("   id=%s room=%s ts=%s" % (_id, room, ts))
            try:
                print("     meta:", json.dumps(json.loads(meta or "{}"), ensure_ascii=False)[:600])
            except Exception:
                print("     meta(raw):", meta)

        print("=== 今天所有 assistant 消息的 completion_tokens 分布（找被吃光的）===")
        r = await conn.execute(text(
            "SELECT id, room_id, created_at, CHAR_LENGTH(content) AS clen, "
            "JSON_EXTRACT(meta, '$.usage.completion_tokens') AS ct "
            "FROM chat_messages WHERE role='assistant' AND created_at >= (NOW() - INTERVAL 24 HOUR) "
            "ORDER BY id DESC LIMIT 15"))
        for row in r.fetchall():
            print("   id=%s room=%s %s len=%s completion_tokens=%s" % tuple(row))

        print("=== 空/极短 assistant 消息（按内容长度）===")
        await show("今天 len<=6 的 assistant:",
                   "SELECT id, room_id, CHAR_LENGTH(content) l, content FROM chat_messages "
                   "WHERE role='assistant' AND created_at >= (NOW() - INTERVAL 24 HOUR) "
                   "AND CHAR_LENGTH(content) <= 6 ORDER BY id DESC LIMIT 10")

        print("=== 用户消息与紧随的 assistant（看最后几轮到底发生了什么）===")
        r = await conn.execute(text(
            "SELECT id, room_id, role, is_proactive, LEFT(content, 40) c, created_at "
            "FROM chat_messages WHERE created_at >= (NOW() - INTERVAL 3 HOUR) "
            "ORDER BY id DESC LIMIT 20"))
        for row in r.fetchall():
            print("   id=%s room=%s %s proactive=%s %r %s" % tuple(row))


asyncio.run(main())
print("DIAG_DONE")
