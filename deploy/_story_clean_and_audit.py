# -*- coding: utf-8 -*-
"""清理重复章节（先备份后删）+ 故事去重索引体检。"""
import asyncio
import json
import os
import sys

sys.path.insert(0, "/opt/solopalx/backend")
from sqlalchemy import text  # noqa: E402

from app.database import async_session  # noqa: E402

DROP_IDS = [13, 11, 9]          # 每组保留 id 小的一篇
BAK = "/opt/solopalx/db_bak/story_dup_bak_20261008.json"


async def main():
    async with async_session() as db:
        # ---- 1) 备份待删行 ----
        rows = (await db.execute(text(
            "SELECT id, room_id, character_id, chapter_no, title, summary, keywords, content, "
            "source_candidate_ids, created_at FROM story_chapters WHERE id IN :ids"
        ).bindparams(ids=tuple(DROP_IDS)))).mappings().all()
        fb = (await db.execute(text(
            "SELECT id, room_id, chapter_id, action, created_at FROM story_feedback WHERE chapter_id IN :ids"
        ).bindparams(ids=tuple(DROP_IDS)))).mappings().all()
        os.makedirs("/opt/solopalx/db_bak", exist_ok=True)
        with open(BAK, "w", encoding="utf-8") as f:
            json.dump({"chapters": [dict(r) for r in rows], "feedback": [dict(r) for r in fb]},
                      f, ensure_ascii=False, default=str, indent=1)
        print(f"[备份] chapters={len(rows)} feedback={len(fb)} → {BAK}")

        # ---- 2) 删除（反馈行 + 章节行）----
        d1 = await db.execute(text("DELETE FROM story_feedback WHERE chapter_id IN :ids")
                              .bindparams(ids=tuple(DROP_IDS)))
        d2 = await db.execute(text("DELETE FROM story_chapters WHERE id IN :ids")
                              .bindparams(ids=tuple(DROP_IDS)))
        await db.commit()
        print(f"[删除] story_feedback={d1.rowcount} story_chapters={d2.rowcount}")

        # ---- 3) 复查：还有没有重复 ----
        left = (await db.execute(text(
            "SELECT room_id, character_id, title, COUNT(*) n FROM story_chapters "
            "GROUP BY room_id, character_id, title HAVING n>1"
        ))).all()
        print(f"[复查] 剩余重复组={len(left)}", left[:3])

        # ---- 4) 故事去重索引体检 ----
        # 4a. 同一角色是否跨多个房间有章节（跨房间去重盲区）
        multi = (await db.execute(text(
            "SELECT character_id, COUNT(*) n, GROUP_CONCAT(DISTINCT room_id) rooms "
            "FROM story_chapters WHERE character_id IS NOT NULL GROUP BY character_id HAVING n>1"
        ))).all()
        print("[体检1] 跨房间有章节的角色:", multi)

        # 4b. keywords 覆盖率（空关键词 = 去重静默失效）
        cov = (await db.execute(text(
            "SELECT COUNT(*) total, SUM(keywords IS NULL OR keywords='' OR keywords='[]') empty_kw "
            "FROM story_chapters"
        ))).one()
        print(f"[体检2] 章节关键词覆盖率: 总 {cov[0]}，空关键词 {cov[1]}")

        cc = (await db.execute(text(
            "SELECT COUNT(*) total, SUM(keywords IS NULL OR keywords='' OR keywords='[]') empty_kw "
            "FROM story_candidates"
        ))).one()
        print(f"[体检3] 候选关键词覆盖率: 总 {cc[0]}，空关键词 {cc[1]}")

        # 4c. 索引现状
        idx = (await db.execute(text(
            "SELECT TABLE_NAME, INDEX_NAME, GROUP_CONCAT(COLUMN_NAME ORDER BY SEQ_IN_INDEX) cols "
            "FROM information_schema.STATISTICS WHERE TABLE_SCHEMA=DATABASE() "
            "AND TABLE_NAME IN ('story_chapters','story_candidates','story_states','story_feedback') "
            "GROUP BY TABLE_NAME, INDEX_NAME"
        ))).all()
        for r in idx:
            print("  [索引]", r[0], r[1], r[2])
    print("STORY_CLEAN_DONE")


asyncio.run(main())
