# -*- coding: utf-8 -*-
"""拆解 prepare_messages 的耗时：SQL 总耗时 vs 墙钟（差值=Python/CPU），并列出最慢的语句。"""
import asyncio
import re
import sys
import time

sys.path.insert(0, "/opt/solopalx/backend")

from sqlalchemy import event  # noqa: E402
from app.database import async_session, engine  # noqa: E402

ROWS: list[tuple[str, float]] = []
_t0 = {"v": 0.0}


@event.listens_for(engine.sync_engine, "before_cursor_execute")
def _b(conn, cursor, statement, parameters, context, executemany):
    _t0["v"] = time.perf_counter()


@event.listens_for(engine.sync_engine, "after_cursor_execute")
def _a(conn, cursor, statement, parameters, context, executemany):
    s = re.sub(r"\s+", " ", statement).strip()
    ROWS.append((s[:110], (time.perf_counter() - _t0["v"]) * 1000))


async def main():
    from app.services.chat_service import ChatService
    for room_id, label in ((2, "私聊 room2"), (4, "群聊 room4")):
        async with async_session() as db:
            ROWS.clear()
            wall0 = time.perf_counter()
            await ChatService(db).prepare_messages(room_id, "在干嘛呢")
            wall = (time.perf_counter() - wall0) * 1000
        sql_total = sum(d for _, d in ROWS)
        print("== %s ==" % label)
        print("   墙钟 %.1f ms | SQL %d 条、合计 %.1f ms (%.0f%%) | 其余(Python/CPU) %.1f ms"
              % (wall, len(ROWS), sql_total, sql_total / wall * 100, wall - sql_total))
        print("   最慢的 6 条:")
        for s, d in sorted(ROWS, key=lambda x: -x[1])[:6]:
            print("     %6.2f ms  %s" % (d, s))


asyncio.run(main())
print("SPLIT_DONE")
