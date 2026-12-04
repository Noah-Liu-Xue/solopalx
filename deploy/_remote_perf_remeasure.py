# -*- coding: utf-8 -*-
"""复测 prompt 组装耗时（天气缓存已热、应用启动期已过）。"""
import asyncio
import sys
import time

sys.path.insert(0, "/opt/solopalx/backend")

from sqlalchemy import event  # noqa: E402
from app.database import async_session, engine  # noqa: E402

N = {"n": 0}


@event.listens_for(engine.sync_engine, "after_cursor_execute")
def _c(conn, cursor, statement, parameters, context, executemany):
    N["n"] += 1


async def main():
    from app.services.chat_service import ChatService
    for room_id, label, before_ms in ((2, "私聊 room2", 237.8), (4, "群聊 room4", 178.1)):
        times = []
        for _ in range(3):
            async with async_session() as db:
                N["n"] = 0
                t0 = time.perf_counter()
                msgs = await ChatService(db).prepare_messages(room_id, "在干嘛呢")
                times.append((time.perf_counter() - t0) * 1000)
        print("  %s: 三次 %s ms | 最好 %.1f（修复前 %.1f）| SQL=%d | messages=%d"
              % (label, [round(x, 1) for x in times], min(times), before_ms, N["n"], len(msgs)))


asyncio.run(main())
print("REMEASURE_DONE")
