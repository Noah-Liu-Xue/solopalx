# -*- coding: utf-8 -*-
"""只读：表体积 + 关键表索引 + 精确 EXPLAIN（紧凑输出，避免超出 pyrun 回显上限）。"""
import asyncio
import sys

sys.path.insert(0, "/opt/solopalx/backend")

from sqlalchemy import text  # noqa: E402
from app.database import engine  # noqa: E402

HOT = [
    ("历史最新24", "SELECT id, role, content FROM chat_messages WHERE room_id=2 ORDER BY id DESC LIMIT 24"),
    ("历史id<游标", "SELECT id, content FROM chat_messages WHERE room_id=2 AND id<2000 ORDER BY id DESC LIMIT 30"),
    ("历史时间倒序", "SELECT id, content FROM chat_messages WHERE room_id=2 ORDER BY created_at DESC LIMIT 24"),
    ("角色记忆召回", "SELECT id, content FROM role_memories WHERE character_id=1 ORDER BY id DESC LIMIT 60"),
    ("房间记忆", "SELECT id, content FROM memories WHERE room_id=2 ORDER BY id DESC LIMIT 6"),
    ("中期摘要", "SELECT id, content FROM memory_summaries WHERE room_id=2 ORDER BY id DESC LIMIT 8"),
    ("长期记忆", "SELECT id FROM long_term_memories WHERE character_id=1 ORDER BY id DESC LIMIT 14"),
    ("调度领任务", "SELECT id FROM delay_tasks WHERE status='pending' AND run_at<=NOW() ORDER BY run_at ASC LIMIT 20"),
    ("任务幂等", "SELECT id FROM delay_tasks WHERE kind='time_promise' AND scope_key='promise:2:2549' AND status IN ('pending','running')"),
    ("候选待评审", "SELECT id FROM story_candidates WHERE room_id=2 AND status='pending' ORDER BY id ASC LIMIT 10"),
    ("候选计数", "SELECT COUNT(*) FROM story_candidates WHERE room_id=2 AND status='pending'"),
    ("主动日志", "SELECT id FROM ai_proactive_logs WHERE room_id=2 ORDER BY id DESC LIMIT 5"),
    ("未答计数", "SELECT COUNT(*) FROM chat_messages WHERE room_id=2 AND role='assistant'"),
    ("摘要失效查询", "SELECT content FROM memory_summaries WHERE room_id=2 AND invalidated=0 ORDER BY id DESC LIMIT 8"),
]


async def main():
    async with engine.connect() as conn:
        print("== 表体积 (行数/数据MB/索引MB) ==")
        r = await conn.execute(text(
            "SELECT TABLE_NAME, TABLE_ROWS, ROUND(DATA_LENGTH/1024.0), ROUND(INDEX_LENGTH/1024.0) "
            "FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() "
            "ORDER BY DATA_LENGTH DESC LIMIT 10"))
        for row in r.fetchall():
            print("  %-24s rows=%-7s data=%-6sKB idx=%sKB" % tuple(row))

        print("== 关键表索引 ==")
        for t in ("chat_messages", "role_memories", "memories", "memory_summaries", "long_term_memories", "delay_tasks"):
            r = await conn.execute(text(
                "SELECT INDEX_NAME, GROUP_CONCAT(COLUMN_NAME ORDER BY SEQ_IN_INDEX) FROM information_schema.STATISTICS "
                "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=:t GROUP BY INDEX_NAME"), {"t": t})
            print("  %s: %s" % (t, " | ".join("%s(%s)" % (a, b) for a, b in r.fetchall())))

        print("== EXPLAIN (type/key/rows/filtered/Extra) ==")
        for name, sql in HOT:
            try:
                r = await conn.execute(text("EXPLAIN " + sql))
                rows = r.fetchall()
                for row in rows:
                    print("  %-12s type=%-7s key=%-24s rows=%-7s filt=%-6s %s"
                          % (name, row[4], row[6], row[9], row[10], (row[11] or "")[:34]))
            except Exception as e:
                print("  %-12s EXPLAIN 失败 %s" % (name, type(e).__name__))


asyncio.run(main())
print("PROBE3_DONE")
