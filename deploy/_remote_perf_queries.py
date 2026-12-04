# -*- coding: utf-8 -*-
"""只读：打印 prepare_messages 期间每条 SQL 的完整语句 + 参数，用于识别「真重复」。"""
import asyncio
import re
import sys

sys.path.insert(0, "/opt/solopalx/backend")

from sqlalchemy import event  # noqa: E402
from app.database import async_session, engine  # noqa: E402

RECORDS: list[tuple[str, str]] = []


@event.listens_for(engine.sync_engine, "after_cursor_execute")
def _rec(conn, cursor, statement, parameters, context, executemany):
    s = re.sub(r"\s+", " ", statement).strip()
    try:
        p = repr(parameters)
    except Exception:
        p = "?"
    RECORDS.append((s, p))


async def main():
    from app.services.chat_service import ChatService
    for room_id, label in ((2, "私聊 room2"),):
        RECORDS.clear()
        async with async_session() as db:
            await ChatService(db).prepare_messages(room_id, "在干嘛呢")
        print("=" * 90)
        print("%s：共 %d 条 SQL" % (label, len(RECORDS)))
        # 关注这些表/模式
        keys = ("FROM chat_rooms", "FROM characters", "FROM users", "FROM memory_summaries",
                "max(chat_messages.created_at)", "FROM role_memories", "FROM long_term_memories",
                "FROM chat_messages", "FROM room_characters", "FROM role_memories_mm")
        i = 0
        for stmt, params in RECORDS:
            if any(k in stmt for k in keys):
                i += 1
                head = stmt.split("FROM", 1)[0][:70]
                tail = ("FROM" + stmt.split("FROM", 1)[1])[:95] if "FROM" in stmt else ""
                print("  [%2d] %s | %s" % (i, head, tail))
                print("        参数: %s" % params[:90])
        print("  （表相关语句 %d 条 / 总计 %d 条）" % (i, len(RECORDS)))


asyncio.run(main())
print("PROBE_Q_DONE")
