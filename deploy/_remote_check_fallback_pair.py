# -*- coding: utf-8 -*-
"""只读：两条「兜底文案」消息的配对用户消息 + 它们派生出的记忆/故事数据（清理前评估）。"""
import asyncio
import sys

sys.path.insert(0, "/opt/solopalx/backend")

from sqlalchemy import text  # noqa: E402
from app.database import engine  # noqa: E402

TARGETS = [  # (message_id, room_id) —— 已确认是伪造的兜底回复
    (2550, 2),
    (1481, 4),
]


async def main():
    async with engine.connect() as conn:
        for mid, room in TARGETS:
            print("=" * 60)
            print("伪造回复 id=%s room=%s" % (mid, room))
            r = await conn.execute(text(
                "SELECT id, role, LEFT(content, 60), created_at FROM chat_messages "
                "WHERE room_id=:r AND created_at = (SELECT created_at FROM chat_messages WHERE id=:i) "
                "ORDER BY id"), {"r": room, "i": mid})
            pair = r.fetchall()
            for row in pair:
                print("   配对消息:", tuple(row))
            user_ids = [row[0] for row in pair if row[1] == "user"]
            print("   配对 user id:", user_ids)

            for src in user_ids + [mid]:
                for tbl, col in (("memories", "source_id"), ("role_memories", "source_id"),
                                 ("story_candidates", "source_message_id")):
                    try:
                        r = await conn.execute(text(
                            f"SELECT COUNT(*) FROM {tbl} WHERE {col}=:s"), {"s": src})
                        n = r.scalar()
                        if n:
                            r2 = await conn.execute(text(
                                f"SELECT id, LEFT(COALESCE(content, summary), 70) FROM {tbl} "
                                f"WHERE {col}=:s LIMIT 10"), {"s": src})
                            print("   [%s] %s 派生了 %s 条:" % (tbl, src, n))
                            for row in r2.fetchall():
                                print("      ", tuple(row))
                        else:
                            print("   [%s] %s 派生 0 条" % (tbl, src))
                    except Exception as e:
                        print("   [%s] 查询失败 %s" % (tbl, type(e).__name__))

        print("=" * 60)
        print("room2 / room4 现有消息数:")
        r = await conn.execute(text(
            "SELECT room_id, COUNT(*) FROM chat_messages WHERE room_id IN (2,4) GROUP BY room_id"))
        for row in r.fetchall():
            print("   ", tuple(row))


asyncio.run(main())
print("PAIR_DIAG_DONE")
