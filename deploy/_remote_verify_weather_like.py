# -*- coding: utf-8 -*-
"""验证：① 天气不再阻塞首字；② 关键词 LIKE 降本后的 SQL 耗时。"""
import asyncio
import re
import sys
import time

sys.path.insert(0, "/opt/solopalx/backend")

from sqlalchemy import event  # noqa: E402
from app.database import async_session, engine  # noqa: E402

ROWS: list[tuple[str, float]] = []
_t = {"v": 0.0}


@event.listens_for(engine.sync_engine, "before_cursor_execute")
def _b(conn, cursor, statement, parameters, context, executemany):
    _t["v"] = time.perf_counter()


@event.listens_for(engine.sync_engine, "after_cursor_execute")
def _a(conn, cursor, statement, parameters, context, executemany):
    ROWS.append((re.sub(r"\s+", " ", statement).strip()[:100], (time.perf_counter() - _t["v"]) * 1000))


async def main():
    from app.services.chat_service import ChatService
    from app.services.weather_service import WeatherService
    ws = WeatherService()
    print("== 天气缓存（本进程）==")
    print("   冷启动 get_weather_cached(六安):", ws.get_weather_cached("六安"))
    t0 = time.perf_counter()
    txt = await ws.get_weather_async("六安")
    print("   真实拉取一次: %.0f ms -> %s" % ((time.perf_counter() - t0) * 1000, (txt or "")[:30]))
    print("   拉取后 get_weather_cached:", (ws.get_weather_cached("六安") or "")[:30])

    print("== prepare_messages 连续 3 次（冷缓存场景，修复前第 1 次 1518ms / 稳态 415ms）==")
    for room_id, label, before in ((2, "私聊 room2", "1518ms → 415ms"), (4, "群聊 room4", "350ms → 310ms")):
        times = []
        for i in range(3):
            async with async_session() as db:
                ROWS.clear()
                t0 = time.perf_counter()
                await ChatService(db).prepare_messages(room_id, "在干嘛呢")
                times.append((time.perf_counter() - t0) * 1000)
        sql = sum(d for _, d in ROWS)
        print("   %s: %s ms（修复前 %s）| SQL %d 条 合计 %.1f ms" %
              (label, [round(x) for x in times], before, len(ROWS), sql))
        print("      最慢 4 条:")
        for s, d in sorted(ROWS, key=lambda x: -x[1])[:4]:
            print("        %6.2f ms  %s" % (d, s))
    print("   （若第 1 次不再出现 ~1000ms 尖峰，说明天气已不阻塞首字）")


asyncio.run(main())
print("VERIFY_WEATHER_LIKE_DONE")
