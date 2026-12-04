# -*- coding: utf-8 -*-
"""性能审计第六轮（只读）：用 performance_schema 排出真实的 TOP SQL + 稳态计数器增量。"""
import asyncio
import sys
import time

sys.path.insert(0, "/opt/solopalx/backend")

from sqlalchemy import text  # noqa: E402
from app.database import engine  # noqa: E402


async def main():
    async with engine.connect() as conn:
        async def snap():
            r = await conn.execute(text(
                "SELECT VARIABLE_NAME, VARIABLE_VALUE FROM performance_schema.global_status WHERE VARIABLE_NAME IN "
                "('Queries','Com_select','Handler_read_rnd_next','Handler_read_next','Handler_read_key',"
                "'Table_open_cache_misses','Innodb_rows_read','Created_tmp_tables','Created_tmp_disk_tables')"))
            return {a: int(b) for a, b in r.fetchall()}

        print("== 1) 稳态增量（相隔 20 秒采样两次）==")
        a = await snap()
        await asyncio.sleep(20)
        b = await snap()
        for k in a:
            d = b[k] - a[k]
            print("   %-28s +%-8s (%.2f / 秒)" % (k, d, d / 20.0))

        print("== 2) TOP SQL（按扫描行数 SUM_ROWS_EXAMINED）==")
        try:
            r = await conn.execute(text(
                "SELECT COUNT_STAR, ROUND(SUM_ROWS_EXAMINED) ex, ROUND(SUM_ROWS_SENT) sent, "
                "ROUND(SUM_TIMER_WAIT/1e9,1) tot_s, ROUND(AVG_TIMER_WAIT/1e6,2) avg_ms, "
                "LEFT(REPLACE(DIGEST_TEXT,'\\n',' '), 96) "
                "FROM performance_schema.events_statements_summary_by_digest "
                "WHERE SCHEMA_NAME=DATABASE() AND DIGEST_TEXT IS NOT NULL "
                "ORDER BY SUM_ROWS_EXAMINED DESC LIMIT 14"))
            print("   calls  exam   sent  总秒  单次ms  语句")
            for c, ex, sent, tot, avg, dg in r.fetchall():
                print("   %-6s %-6s %-6s %-5s %-7s %s" % (c, ex, sent, tot, avg, dg))
        except Exception as e:
            print("   digest 不可用：%s: %s" % (type(e).__name__, e))

        print("== 3) TOP SQL（按总耗时 SUM_TIMER_WAIT）==")
        try:
            r = await conn.execute(text(
                "SELECT COUNT_STAR, ROUND(SUM_TIMER_WAIT/1e9,1) tot_s, ROUND(AVG_TIMER_WAIT/1e6,2) avg_ms, "
                "ROUND(SUM_ROWS_EXAMINED) ex, LEFT(REPLACE(DIGEST_TEXT,'\\n',' '), 88) "
                "FROM performance_schema.events_statements_summary_by_digest "
                "WHERE SCHEMA_NAME=DATABASE() AND DIGEST_TEXT IS NOT NULL "
                "ORDER BY SUM_TIMER_WAIT DESC LIMIT 10"))
            for c, tot, avg, ex, dg in r.fetchall():
                print("   calls=%-6s 总=%-6ss 单次=%-7sms 扫描=%-8s %s" % (c, tot, avg, ex, dg))
        except Exception as e:
            print("   digest 不可用：%s" % type(e).__name__)

        print("== 4) 当前连接/事务快照 ==")
        try:
            r = await conn.execute(text(
                "SELECT ID, USER, HOST, DB, COMMAND, TIME, STATE, LEFT(COALESCE(INFO,''),60) "
                "FROM information_schema.PROCESSLIST ORDER BY TIME DESC LIMIT 8"))
            for row in r.fetchall():
                print("   ", tuple(row))
        except Exception as e:
            print("   processlist 不可用：%s" % type(e).__name__)


asyncio.run(main())
print("PROBE7_DONE")
