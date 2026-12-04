# -*- coding: utf-8 -*-
"""性能审计第三轮（只读，紧凑输出）：prune 是否失败 / 热点 SQL 耗时 / 慢日志 / 私聊 prompt 的 SQL 条数。"""
import asyncio
import re
import sys
import time
from collections import Counter

sys.path.insert(0, "/opt/solopalx/backend")

from sqlalchemy import event, text  # noqa: E402
from app.database import async_session, engine  # noqa: E402

SHAPES: Counter = Counter()
N = {"n": 0}


@event.listens_for(engine.sync_engine, "after_cursor_execute")
def _c(conn, cursor, statement, parameters, context, executemany):
    N["n"] += 1
    s = re.sub(r"\s+", " ", statement).strip()
    s = re.sub(r"\b\d+\b", "?", s)
    s = re.sub(r"'[^']*'", "'?'", s)
    SHAPES[s[:120]] += 1


TIMED = [
    ("历史最新24", "SELECT id, role, content FROM chat_messages WHERE room_id=2 ORDER BY id DESC LIMIT 24"),
    ("历史游标id<", "SELECT id, content FROM chat_messages WHERE room_id=2 AND id<2000 ORDER BY id DESC LIMIT 30"),
    ("调度领任务", "SELECT id FROM delay_tasks WHERE status='pending' AND run_at<=NOW() ORDER BY run_at ASC LIMIT 20"),
    ("任务幂等全扫", "SELECT id FROM delay_tasks WHERE kind='time_promise' AND scope_key='promise:2:2549' AND status IN ('pending','running')"),
]


async def main():
    async with engine.connect() as conn:
        print("== delay_tasks 与 prune 同口径 ==")
        r = await conn.execute(text(
            "SELECT status, COUNT(*), MIN(created_at), MAX(created_at) FROM delay_tasks "
            "WHERE status IN ('done','cancelled') GROUP BY status"))
        for row in r.fetchall():
            print("   %-8s n=%-6s created %s ~ %s" % tuple(row))
        r = await conn.execute(text(
            "SELECT COUNT(*) FROM delay_tasks WHERE status IN ('done','cancelled') "
            "AND created_at < (NOW() - INTERVAL 7 DAY)"))
        print("   prune 应删（created_at<7天前）:", r.scalar())
        r = await conn.execute(text("SELECT COUNT(*) FROM delay_tasks"))
        print("   delay_tasks 总行数:", r.scalar())

        print("== 热点 SQL 真实耗时（5 次平均）==")
        for name, sql in TIMED:
            ts = []
            for _ in range(5):
                t0 = time.perf_counter()
                await conn.execute(text(sql))
                ts.append((time.perf_counter() - t0) * 1000)
            print("   %-14s avg %6.2f ms" % (name, sum(ts) / len(ts)))

        print("== 慢查询日志 ==")
        r = await conn.execute(text(
            "SELECT COUNT(*) FROM mysql.slow_log"))
        print("   slow_log 行数:", r.scalar())
        r = await conn.execute(text(
            "SELECT start_time, query_time, rows_examined, LEFT(sql_text, 70) FROM mysql.slow_log "
            "ORDER BY query_time DESC LIMIT 5"))
        for row in r.fetchall():
            print("   %s %.2fs rows=%s %s" % tuple(row))

    print("== 私聊 room2：prepare_messages 的 SQL 条数 ==")
    from app.services.chat_service import ChatService
    async with async_session() as db:
        SHAPES.clear(); N["n"] = 0
        t0 = time.perf_counter()
        msgs = await ChatService(db).prepare_messages(2, "在干嘛呢")
        cost = (time.perf_counter() - t0) * 1000
        chars = sum(len(m.get("content") or "") for m in msgs if isinstance(m.get("content"), str))
        print("   %.1f ms | SQL=%d | messages=%d | prompt≈%d 字符" % (cost, N["n"], len(msgs), chars))
        for shape, n in SHAPES.most_common(12):
            print("     %2d × %s" % (n, shape))


asyncio.run(main())
print("PROBE4_DONE")
