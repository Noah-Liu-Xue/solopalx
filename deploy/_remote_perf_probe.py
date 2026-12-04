# -*- coding: utf-8 -*-
"""性能审计：线上只读实测。表体积 / 索引覆盖 / 热点 SQL 的 EXPLAIN / delay_tasks 积压 / LLM 用量。"""
import asyncio
import sys

sys.path.insert(0, "/opt/solopalx/backend")

from sqlalchemy import text  # noqa: E402
from app.database import engine  # noqa: E402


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

        print("========== 1) 表体积（行数 / 数据 / 索引，按数据大小倒序）==========")
        await show("",
                   "SELECT TABLE_NAME, TABLE_ROWS, ROUND(DATA_LENGTH/1048576,1) mb_data, "
                   "ROUND(INDEX_LENGTH/1048576,1) mb_idx FROM information_schema.TABLES "
                   "WHERE TABLE_SCHEMA=DATABASE() ORDER BY DATA_LENGTH DESC LIMIT 20")

        print("========== 2) 热点表索引 ==========")
        for t in ("chat_messages", "role_memories", "memories", "memory_summaries",
                  "long_term_memories", "delay_tasks", "story_candidates",
                  "ai_proactive_logs", "character_states"):
            rows = await show(f"  {t}:",
                              "SELECT INDEX_NAME, GROUP_CONCAT(COLUMN_NAME ORDER BY SEQ_IN_INDEX) "
                              "FROM information_schema.STATISTICS WHERE TABLE_SCHEMA=DATABASE() "
                              "AND TABLE_NAME=:t GROUP BY INDEX_NAME", {"t": t})

        print("========== 3) 热点 SQL 的 EXPLAIN ==========")
        hot = [
            ("历史消息(最新24条)",
             "SELECT id, role, content FROM chat_messages WHERE room_id=2 ORDER BY id DESC LIMIT 24"),
            ("历史游标分页(id<?)",
             "SELECT id, role, content FROM chat_messages WHERE room_id=2 AND id < 2000 ORDER BY id DESC LIMIT 30"),
            ("按时间倒序取历史",
             "SELECT id, content FROM chat_messages WHERE room_id=2 ORDER BY created_at DESC LIMIT 24"),
            ("未删除消息过滤",
             "SELECT id FROM chat_messages WHERE room_id=2 AND deleted_at IS NULL ORDER BY id DESC LIMIT 24"),
            ("角色记忆召回",
             "SELECT id, content FROM role_memories WHERE character_id=1 ORDER BY id DESC LIMIT 60"),
            ("角色记忆按可见性",
             "SELECT id FROM role_memories WHERE character_id=1 AND visibility='public' ORDER BY id DESC LIMIT 9"),
            ("房间记忆",
             "SELECT id, content FROM memories WHERE room_id=2 ORDER BY id DESC LIMIT 6"),
            ("中期摘要",
             "SELECT id, summary FROM memory_summaries WHERE room_id=2 ORDER BY id DESC LIMIT 8"),
            ("长期记忆",
             "SELECT id FROM long_term_memories WHERE character_id=1 ORDER BY id DESC LIMIT 14"),
            ("调度器领任务",
             "SELECT id FROM delay_tasks WHERE status='pending' AND run_at <= NOW() ORDER BY run_at ASC LIMIT 20"),
            ("任务幂等查询",
             "SELECT id FROM delay_tasks WHERE kind='time_promise' AND scope_key='promise:2:2549' AND status IN ('pending','running')"),
            ("故事待评审候选",
             "SELECT id FROM story_candidates WHERE room_id=2 AND status='pending' ORDER BY id ASC LIMIT 10"),
            ("候选按血源清理",
             "SELECT id FROM story_candidates WHERE room_id=2 AND source_message_id=2549"),
            ("主动日志按房间",
             "SELECT id FROM ai_proactive_logs WHERE room_id=2 ORDER BY id DESC LIMIT 5"),
        ]
        for name, sql in hot:
            try:
                r = await conn.execute(text("EXPLAIN " + sql))
                row = r.fetchall()[0]
                # type/key/rows/Extra 是最关心的
                print("  %-22s type=%-8s key=%-28s rows=%-8s extras=%s"
                      % (name, row[3], row[5], row[9], row[10] if len(row) > 10 else ""))
            except Exception as e:
                print("  %-22s EXPLAIN 失败：%s" % (name, type(e).__name__))

        print("========== 4) delay_tasks 积压与清理 ==========")
        await show("按 kind/status:",
                   "SELECT kind, status, COUNT(*) c, MIN(run_at) oldest, MAX(run_at) newest "
                   "FROM delay_tasks GROUP BY kind, status ORDER BY c DESC")
        await show("超过 7 天的已完结任务(应被 prune):",
                   "SELECT COUNT(*) FROM delay_tasks WHERE status IN ('done','cancelled') "
                   "AND run_at < (NOW() - INTERVAL 7 DAY)")
        await show("长期 pending 的过期任务:",
                   "SELECT COUNT(*) FROM delay_tasks WHERE status='pending' "
                   "AND run_at < (NOW() - INTERVAL 1 DAY)")

        print("========== 5) chat_messages / 房间规模 ==========")
        await show("按房间消息数 TOP:",
                   "SELECT room_id, COUNT(*) c FROM chat_messages GROUP BY room_id ORDER BY c DESC LIMIT 8")
        await show("房间类型分布:",
                   "SELECT type, COUNT(*) FROM chat_rooms GROUP BY type")
        await show("消息总量:", "SELECT COUNT(*) FROM chat_messages")

        print("========== 6) LLM 用量（最近 7 天 assistant 消息 meta.usage）==========")
        await show("",
                   "SELECT COUNT(*) n, "
                   "ROUND(AVG(JSON_EXTRACT(meta,'$.usage.prompt_tokens'))) avg_in, "
                   "ROUND(AVG(JSON_EXTRACT(meta,'$.usage.completion_tokens'))) avg_out, "
                   "ROUND(AVG(JSON_EXTRACT(meta,'$.usage.prompt_cache_hit_tokens'))) avg_cache_hit, "
                   "ROUND(SUM(JSON_EXTRACT(meta,'$.usage.total_tokens'))) sum_total "
                   "FROM chat_messages WHERE role='assistant' AND meta IS NOT NULL "
                   "AND JSON_EXTRACT(meta,'$.usage') IS NOT NULL "
                   "AND created_at >= (NOW() - INTERVAL 7 DAY)")
        await show("缓存命中率（hit / prompt）:",
                   "SELECT ROUND(SUM(JSON_EXTRACT(meta,'$.usage.prompt_cache_hit_tokens')) / "
                   "NULLIF(SUM(JSON_EXTRACT(meta,'$.usage.prompt_tokens')),0) * 100, 1) AS hit_pct "
                   "FROM chat_messages WHERE role='assistant' AND meta IS NOT NULL "
                   "AND JSON_EXTRACT(meta,'$.usage.prompt_cache_hit_tokens') IS NOT NULL "
                   "AND created_at >= (NOW() - INTERVAL 7 DAY)")
        await show("reasoning 占输出比:",
                   "SELECT ROUND(SUM(JSON_EXTRACT(meta,'$.usage.completion_tokens_details.reasoning_tokens')) / "
                   "NULLIF(SUM(JSON_EXTRACT(meta,'$.usage.completion_tokens')),0) * 100, 1) AS reasoning_pct "
                   "FROM chat_messages WHERE role='assistant' AND meta IS NOT NULL "
                   "AND JSON_EXTRACT(meta,'$.usage.completion_tokens') IS NOT NULL "
                   "AND created_at >= (NOW() - INTERVAL 7 DAY)")

        print("========== 7) MySQL 关键配置 ==========")
        await show("",
                   "SELECT VARIABLE_NAME, VARIABLE_VALUE FROM performance_schema.global_variables "
                   "WHERE VARIABLE_NAME IN ('slow_query_log','long_query_time','innodb_buffer_pool_size',"
                   "'max_connections','innodb_flush_log_at_trx_commit','sync_binlog','table_open_cache')")


asyncio.run(main())
print("PERF_PROBE_DONE")
