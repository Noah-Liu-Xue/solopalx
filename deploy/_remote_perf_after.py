# -*- coding: utf-8 -*-
"""加索引后的复测（只读）：EXPLAIN / 真实耗时 / 20 秒稳态增量，与修复前对比。"""
import asyncio
import re
import sys
import time

sys.path.insert(0, "/opt/solopalx/backend")

from sqlalchemy import event, text  # noqa: E402
from app.database import async_session, engine  # noqa: E402

N = {"n": 0}


@event.listens_for(engine.sync_engine, "after_cursor_execute")
def _c(conn, cursor, statement, parameters, context, executemany):
    N["n"] += 1


HOT = [
    ("调度领任务", "SELECT id FROM delay_tasks WHERE status='pending' AND run_at<=NOW() ORDER BY run_at ASC LIMIT 20"),
    ("排期/幂等", "SELECT id FROM delay_tasks WHERE kind='time_promise' AND scope_key='promise:2:2549' AND status IN ('pending','running')"),
    ("幂等复核", "SELECT run_at FROM delay_tasks WHERE kind='proactive_private' AND scope_key='private:2:1'"),
    ("历史最新24", "SELECT id, role, content FROM chat_messages WHERE room_id=2 ORDER BY id DESC LIMIT 24"),
    ("历史游标", "SELECT id, content FROM chat_messages WHERE room_id=2 AND id<2000 ORDER BY id DESC LIMIT 30"),
]


async def main():
    async with engine.connect() as conn:
        print("== EXPLAIN（修复后）==")
        for name, sql in HOT:
            r = await conn.execute(text("EXPLAIN " + sql))
            row = r.fetchall()[0]
            print("  %-10s type=%-7s key=%-24s rows=%-6s %s"
                  % (name, row[4], row[6], row[9], (row[11] or "")[:30]))

        print("== 真实耗时（5 次平均，修复前参考值见括注）==")
        before = {"调度领任务": 59.81, "排期/幂等": 64.23, "历史最新24": 5.22, "历史游标": 3.69}
        for name, sql in HOT:
            ts = []
            for _ in range(5):
                t0 = time.perf_counter()
                await conn.execute(text(sql))
                ts.append((time.perf_counter() - t0) * 1000)
            avg = sum(ts) / len(ts)
            tag = ("  修复前 %.1fms → 提速 %.0fx" % (before[name], before[name] / avg)) if name in before else ""
            print("  %-10s avg %6.2f ms%s" % (name, avg, tag))

        async def snap():
            r = await conn.execute(text(
                "SELECT VARIABLE_NAME, VARIABLE_VALUE FROM performance_schema.global_status WHERE VARIABLE_NAME IN "
                "('Queries','Handler_read_next','Handler_read_rnd_next','Innodb_rows_read','Table_open_cache_misses')"))
            return {a: int(b) for a, b in r.fetchall()}

        print("== 稳态增量（20 秒，修复前：read_next 30317/s、rnd_next 15152/s、rows_read 45462/s）==")
        a = await snap()
        await asyncio.sleep(20)
        b = await snap()
        for k in a:
            d = b[k] - a[k]
            print("  %-26s +%-8s (%.2f / 秒)" % (k, d, d / 20.0))

    print("== 组装一次 prompt（SQL 条数 / 耗时）==")
    from app.services.chat_service import ChatService
    for room_id, label, before_ms in ((2, "私聊 room2", 237.8), (4, "群聊 room4", 178.1)):
        async with async_session() as db:
            N["n"] = 0
            t0 = time.perf_counter()
            msgs = await ChatService(db).prepare_messages(room_id, "在干嘛呢")
            cost = (time.perf_counter() - t0) * 1000
            print("  %s: %.1f ms（修复前 %.1f ms）| SQL=%d | messages=%d"
                  % (label, cost, before_ms, N["n"], len(msgs)))


asyncio.run(main())
print("PERF_AFTER_DONE")
