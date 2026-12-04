# -*- coding: utf-8 -*-
"""cProfile 定位 prepare_messages 的 Python 热区（只读）。"""
import asyncio
import cProfile
import io
import pstats
import sys

sys.path.insert(0, "/opt/solopalx/backend")


async def main():
    from app.database import async_session
    from app.services.chat_service import ChatService
    for room_id, label in ((4, "群聊 room4"), (2, "私聊 room2")):
        async with async_session() as db:
            svc = ChatService(db)
            await svc.prepare_messages(room_id, "在干嘛呢")   # 预热（天气/缓存）
            pr = cProfile.Profile()
            pr.enable()
            await svc.prepare_messages(room_id, "在干嘛呢")
            pr.disable()
        print("=" * 88)
        print("== %s：按 tottime（自身耗时）==" % label)
        s = io.StringIO()
        pstats.Stats(pr, stream=s).sort_stats("tottime").print_stats(12)
        for line in s.getvalue().splitlines():
            if any(k in line for k in ("ncalls", "cumtime", "tottime", "app/", "{method")):
                print("  " + line.strip()[:130])
        print("== %s：按 cumtime（累计）==" % label)
        s = io.StringIO()
        pstats.Stats(pr, stream=s).sort_stats("cumulative").print_stats(10)
        for line in s.getvalue().splitlines():
            if any(k in line for k in ("ncalls", "cumtime", "tottime")) and "app/" in line:
                print("  " + line.strip()[:130])


asyncio.run(main())
print("CPROFILE_DONE")
