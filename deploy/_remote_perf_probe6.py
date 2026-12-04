# -*- coding: utf-8 -*-
"""性能审计第五轮（只读）：隔离「每条 SQL 约 4~8ms」的固定开销来源。

测点：SELECT 1 的往返开销 / 连接池 checkout 开销 / MySQL 表打开缓存是否抖动 / 各类计数器。
"""
import asyncio
import sys
import time

sys.path.insert(0, "/opt/solopalx/backend")

from sqlalchemy import text  # noqa: E402
from app.database import async_session, engine  # noqa: E402


async def main():
    print("== 1) 同一条连接上连发 30 次 SELECT 1 ==")
    async with async_session() as db:
        ts = []
        for _ in range(30):
            t0 = time.perf_counter()
            await db.execute(text("SELECT 1"))
            ts.append((time.perf_counter() - t0) * 1000)
        print("   avg %.2f ms | min %.2f | max %.2f | 总计 %.1f ms"
              % (sum(ts) / len(ts), min(ts), max(ts), sum(ts)))

    print("== 2) 每次新建 session（连接池 checkout）后 SELECT 1 ==")
    ts = []
    for _ in range(10):
        t0 = time.perf_counter()
        async with async_session() as db:
            await db.execute(text("SELECT 1"))
        ts.append((time.perf_counter() - t0) * 1000)
    print("   avg %.2f ms | min %.2f | max %.2f" % (sum(ts) / len(ts), min(ts), max(ts)))

    print("== 3) 同一条索引查询连发 20 次（room_id+id）==")
    async with async_session() as db:
        ts = []
        for _ in range(20):
            t0 = time.perf_counter()
            await db.execute(text(
                "SELECT id, content FROM chat_messages WHERE room_id=2 ORDER BY id DESC LIMIT 24"))
            ts.append((time.perf_counter() - t0) * 1000)
        print("   avg %.2f ms | min %.2f | max %.2f" % (sum(ts) / len(ts), min(ts), max(ts)))

    print("== 4) MySQL 计数器与配置 ==")
    async with engine.connect() as conn:
        r = await conn.execute(text(
            "SELECT VARIABLE_NAME, VARIABLE_VALUE FROM performance_schema.global_status WHERE VARIABLE_NAME IN "
            "('Uptime','Opened_tables','Open_tables','Opened_table_definitions','Threads_connected','Threads_created',"
            "'Com_select','Questions','Queries','Slow_queries','Table_open_cache_hits','Table_open_cache_misses',"
            "'Innodb_buffer_pool_reads','Innodb_buffer_pool_read_requests','Handler_read_rnd_next')"))
        st = {a: b for a, b in r.fetchall()}
        up = int(st.get("Uptime", 1) or 1)
        for k in ("Uptime", "Opened_tables", "Open_tables", "Opened_table_definitions", "Threads_connected",
                  "Threads_created", "Com_select", "Questions", "Queries", "Slow_queries",
                  "Table_open_cache_hits", "Table_open_cache_misses",
                  "Innodb_buffer_pool_reads", "Innodb_buffer_pool_read_requests", "Handler_read_rnd_next"):
            v = st.get(k, "?")
            per = ""
            try:
                per = "  (%s / 秒)" % round(int(v) / up, 2)
            except Exception:
                pass
            print("   %-30s %s%s" % (k, v, per))
        r = await conn.execute(text(
            "SELECT VARIABLE_NAME, VARIABLE_VALUE FROM performance_schema.global_variables WHERE VARIABLE_NAME IN "
            "('table_open_cache','table_definition_cache','innodb_buffer_pool_size','thread_cache_size',"
            "'skip_name_resolve','max_connections','innodb_io_capacity','tmp_table_size','sort_buffer_size')"))
        for a, b in r.fetchall():
            print("   var %-28s %s" % (a, b))
        print("== 5) 连接与主机 ==")
        r = await conn.execute(text("SELECT @@hostname, @@port, @@datadir, @@version"))
        print("   ", tuple(r.fetchall()[0]))
        r = await conn.execute(text(
            "SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE()"))
        print("    本库表数量:", r.scalar())
        r = await conn.execute(text(
            "SELECT COUNT(*) AS c, COUNT(DISTINCT TABLE_NAME) FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA=DATABASE()"))
        print("    本库列总数/表数:", tuple(r.fetchall()[0]))


asyncio.run(main())
print("PROBE6_DONE")
