# -*- coding: utf-8 -*-
"""部署后最终只读总检：无数据泄漏 + 终点基线。"""
import asyncio
import sys

sys.path.insert(0, "/opt/solopalx/backend")

from sqlalchemy import text  # noqa: E402
from app.database import engine  # noqa: E402


async def main():
    async with engine.connect() as conn:
        async def show(title, sql):
            r = await conn.execute(text(sql))
            print(title)
            for row in r.fetchall():
                print("   ", tuple(row))

        await show("候选分布(room,status,count):",
                   "SELECT room_id, status, COUNT(*) FROM story_candidates GROUP BY room_id, status "
                   "ORDER BY room_id, status")
        await show("pending 积压 TOP:",
                   "SELECT room_id, COUNT(*) FROM story_candidates WHERE status='pending' "
                   "GROUP BY room_id ORDER BY 2 DESC")
        await show("孤儿候选(应为 0):",
                   "SELECT COUNT(*) FROM story_candidates sc LEFT JOIN chat_messages cm "
                   "ON cm.id = sc.source_message_id WHERE sc.source_message_id IS NOT NULL AND cm.id IS NULL")
        await show("各表行数:",
                   "SELECT 'story_chapters', COUNT(*) FROM story_chapters "
                   "UNION ALL SELECT 'story_feedback', COUNT(*) FROM story_feedback "
                   "UNION ALL SELECT 'story_states', COUNT(*) FROM story_states")
        await show("time_promise 排期:",
                   "SELECT status, COUNT(*) FROM delay_tasks WHERE kind='time_promise' GROUP BY status")
        # 群聊房的候选（用来确认 T3 回滚没泄漏）
        await show("群聊房候选:",
                   "SELECT cr.id, cr.type, COUNT(sc.id) FROM chat_rooms cr "
                   "LEFT JOIN story_candidates sc ON sc.room_id = cr.id "
                   "WHERE cr.type='group' GROUP BY cr.id, cr.type")
        await show("story_states 明细:",
                   "SELECT room_id, message_count_since_review, total_message_count, threshold, "
                   "daily_review_count, week_chapter_count, last_review_at FROM story_states ORDER BY room_id")


asyncio.run(main())
print("FINAL_STATE_DONE")
