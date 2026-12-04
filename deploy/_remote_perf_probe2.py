# -*- coding: utf-8 -*-
"""性能审计第二轮（只读）：
1) 表体积 / 关键表索引（上一轮被截断的部分）
2) 精确 EXPLAIN（type/key/rows/filtered/Extra）
3) 热点 SQL 真实耗时
4) 慢查询日志
5) **真实统计一次 prepare_messages 发了多少条 SQL**（SQLAlchemy after_cursor_execute 打点）
"""
import asyncio
import re
import sys
import time
from collections import Counter

sys.path.insert(0, "/opt/solopalx/backend")

from sqlalchemy import event, text  # noqa: E402

from app.database import async_session, engine  # noqa: E402

# ---- 打点：统计 SQL 条数与形状 ----
SQL_SHAPES: Counter = Counter()
SQL_TOTAL = {"n": 0}


@event.listens_for(engine.sync_engine, "after_cursor_execute")
def _count_sql(conn, cursor, statement, parameters, context, executemany):
    SQL_TOTAL["n"] += 1
    shape = re.sub(r"\s+", " ", statement).strip()
    shape = re.sub(r"\b\d+\b", "?", shape)          # 数字字面量归一
    shape = re.sub(r"'[^']*'", "'?'", shape)         # 字符串字面量归一
    SQL_SHAPES[shape[:150]] += 1


HOT = [
    ("历史消息 最新24", "SELECT id, role, content FROM chat_messages WHERE room_id=2 ORDER BY id DESC LIMIT 24"),
    ("历史游标 id<", "SELECT id, role, content FROM chat_messages WHERE room_id=2 AND id<2000 ORDER BY id DESC LIMIT 30"),
    ("历史按时间倒序", "SELECT id, content FROM chat_messages WHERE room_id=2 ORDER BY created_at DESC LIMIT 24"),
    ("角色记忆召回", "SELECT id, content FROM role_memories WHERE character_id=1 ORDER BY id DESC LIMIT 60"),
    ("角色记忆按可见性", "SELECT id FROM role_memories WHERE character_id=1 AND visibility='public' ORDER BY id DESC LIMIT 9"),
    ("房间记忆", "SELECT id, content FROM memories WHERE room_id=2 ORDER BY id DESC LIMIT 6"),
    ("中期摘要", "SELECT id, summary FROM memory_summaries WHERE room_id=2 ORDER BY id DESC LIMIT 8"),
    ("长期记忆", "SELECT id FROM long_term_memories WHERE character_id=1 ORDER BY id DESC LIMIT 14"),
    ("调度器领任务", "SELECT id FROM delay_tasks WHERE status='pending' AND run_at<=NOW() ORDER BY run_at ASC LIMIT 20"),
    ("任务幂等查询", "SELECT id FROM delay_tasks WHERE kind='time_promise' AND scope_key='promise:2:2549' AND status IN ('pending','running')"),
    ("故事待评审候选", "SELECT id FROM story_candidates WHERE room_id=2 AND status='pending' ORDER BY id ASC LIMIT 10"),
    ("主动日志按房间", "SELECT id FROM ai_proactive_logs WHERE room_id=2 ORDER BY id DESC LIMIT 5"),
    ("候选计数", "SELECT COUNT(*) FROM story_candidates WHERE room_id=2 AND status='pending'"),
]


async def main():
    async with engine.connect() as conn:
        async def show(title, sql, params=None):
            r = await conn.execute(text(sql), params or {})
            rows = r.fetchall()
            print(title)
            for row in rows:
                print("   ", tuple(row))
            if not rows:
                print("    (空)")
            return rows

        print("========== 1) 表体积 / 关键表索引 ==========")
        await show("表体积(行数/数据MB/索引MB):",
                   "SELECT TABLE_NAME, TABLE_ROWS, ROUND(DATA_LENGTH/1048576,2), ROUND(INDEX_LENGTH/1048576,2) "
                   "FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() "
                   "ORDER BY DATA_LENGTH DESC LIMIT 12")
        for t in ("chat_messages", "role_memories", "memories", "memory_summaries"):
            await show(f"  {t} 索引:",
                       "SELECT INDEX_NAME, GROUP_CONCAT(COLUMN_NAME ORDER BY SEQ_IN_INDEX) "
                       "FROM information_schema.STATISTICS WHERE TABLE_SCHEMA=DATABASE() "
                       "AND TABLE_NAME=:t GROUP BY INDEX_NAME", {"t": t})

        print("========== 2) 精确 EXPLAIN（type / key / rows / filtered / Extra）==========")
        for name, sql in HOT:
            try:
                r = await conn.execute(text("EXPLAIN " + sql))
                rows = r.fetchall()
                for row in rows:
                    # 经典格式：0 id,1 select_type,2 table,3 partitions,4 type,5 possible_keys,
                    # 6 key,7 key_len,8 ref,9 rows,10 filtered,11 Extra
                    print("  %-16s type=%-8s key=%-30s rows=%-7s filtered=%-6s %s"
                          % (name, row[4], row[6], row[9], row[10], (row[11] or "")[:46]))
            except Exception as e:
                print("  %-16s EXPLAIN 失败 %s" % (name, type(e).__name__))

        print("========== 3) 热点 SQL 真实耗时（各 5 次取平均）==========")
        for name, sql in HOT:
            try:
                ts = []
                for _ in range(5):
                    t0 = time.perf_counter()
                    await conn.execute(text(sql))
                    ts.append((time.perf_counter() - t0) * 1000)
                print("  %-16s avg %6.2f ms  (min %.2f / max %.2f)" % (name, sum(ts) / len(ts), min(ts), max(ts)))
            except Exception as e:
                print("  %-16s 执行失败 %s" % (name, type(e).__name__))

        print("========== 4) 慢查询日志 ==========")
        rows = await show("log_output / slow_query_log:",
                          "SELECT VARIABLE_NAME, VARIABLE_VALUE FROM performance_schema.global_variables "
                          "WHERE VARIABLE_NAME IN ('log_output','slow_query_log','long_query_time')")
        try:
            await show("mysql.slow_log 最近 10 条:",
                       "SELECT start_time, query_time, rows_examined, LEFT(sql_text, 90) "
                       "FROM mysql.slow_log ORDER BY start_time DESC LIMIT 10")
        except Exception as e:
            print("    slow_log 表不可用：%s（log_output 可能为 FILE，见下面文件）" % type(e).__name__)

    print("========== 5) 真实统计：一次 prepare_messages 的 SQL 条数 ==========")
    from app.services.chat_service import ChatService

    for room_id, label in ((2, "私聊 room2"), (4, "群聊 room4")):
        async with async_session() as db:
            SQL_SHAPES.clear()
            SQL_TOTAL["n"] = 0
            svc = ChatService(db)
            t0 = time.perf_counter()
            try:
                msgs = await svc.prepare_messages(room_id, "在干嘛呢")
                cost = (time.perf_counter() - t0) * 1000
                total_chars = sum(len(m.get("content") or "") for m in msgs if isinstance(m.get("content"), str))
                print("\n  [%s] prepare_messages: %.1f ms | SQL 条数 = %d | messages = %d | prompt 字符 ≈ %d"
                      % (label, cost, SQL_TOTAL["n"], len(msgs), total_chars))
                print("    SQL 形状分布（次数 × 语句）：")
                for shape, n in SQL_SHAPES.most_common(18):
                    print("      %3d × %s" % (n, shape))
            except Exception as e:
                print("\n  [%s] 调用失败：%s: %s" % (label, type(e).__name__, e))


asyncio.run(main())
print("PERF_PROBE2_DONE")
