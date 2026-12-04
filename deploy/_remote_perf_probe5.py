# -*- coding: utf-8 -*-
"""性能审计第四轮（只读）：向量服务是否启用 / prompt 组装稳态耗时拆解 / 天气缓存验证。"""
import asyncio
import os
import sys
import time

sys.path.insert(0, "/opt/solopalx/backend")


async def main():
    print("== .env 关键开关（只看是否有值）==")
    try:
        from dotenv import dotenv_values
        v = dotenv_values("/opt/solopalx/backend/.env")
        for k in sorted(v):
            if any(x in k.upper() for x in ("EMBED", "WEATHER", "MODEL", "DEEPSEEK_MODEL", "VERIFY")):
                val = v[k] or ""
                shown = ("***" if "KEY" in k.upper() else val)
                print("   %s = %s" % (k, shown))
    except Exception as e:
        print("   .env 读取失败：%s" % type(e).__name__)

    from app.services import memory_embedding as me
    print("== 向量服务 ==")
    print("   is_remote_enabled:", me.is_remote_enabled())
    print("   base_url:", me._base_url(), "| model:", me._model())

    print("== 向量计算耗时（remote vs local）==")
    t0 = time.perf_counter()
    me.embed_sync("测试文本")
    print("   embed_sync(本地)  : %.2f ms" % ((time.perf_counter() - t0) * 1000))
    if me.is_remote_enabled():
        t0 = time.perf_counter()
        try:
            r = await me.embed_remote(["测试文本 A", "测试文本 B"])
            print("   embed_remote(远程): %.1f ms | 返回 %s 条" % ((time.perf_counter() - t0) * 1000, len(r or [])))
        except Exception as e:
            print("   embed_remote 失败：%s: %s" % (type(e).__name__, e))

    print("== prepare_messages 稳态耗时（连测 3 次，天气已缓存）==")
    from app.database import async_session
    from app.services.chat_service import ChatService
    for room_id, label in ((2, "私聊 room2"), (4, "群聊 room4")):
        for i in range(3):
            async with async_session() as db:
                t0 = time.perf_counter()
                msgs = await ChatService(db).prepare_messages(room_id, "在干嘛呢")
                print("   %s 第%d次: %.1f ms | messages=%d" % (label, i + 1, (time.perf_counter() - t0) * 1000, len(msgs)))

    print("== 天气调用耗时（第2次应为缓存命中）==")
    from app.services.weather_service import WeatherService
    async with async_session() as db:
        ws = WeatherService(db)
        for i in range(2):
            t0 = time.perf_counter()
            try:
                txt = await ws.get_weather_async("六安")
                print("   第%d次 %.1f ms | %s" % (i + 1, (time.perf_counter() - t0) * 1000, (txt or "")[:40]))
            except Exception as e:
                print("   第%d次失败 %s" % (i + 1, type(e).__name__))


asyncio.run(main())
print("PROBE5_DONE")
