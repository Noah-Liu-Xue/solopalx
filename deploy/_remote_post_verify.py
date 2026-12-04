# -*- coding: utf-8 -*-
"""部署后验证（A/B 只读或真实清理，C 零变更打桩，D 真实落库但零 LLM 成本）。

A) 新代码是否真的生效（常量/方法/签名/DB 密码读取/索引）
B) 故事候选按来源血缘清理：真跑 ChatService._cleanup_memory_for_message，
   顺带修掉线上孤儿候选（source_message_id 指向已删除消息）
C) 多批消化循环：打桩 _editor_decide（对所有候选都不给判定 → 全部保持 pending）+
   commit 打桩为空 → 验证「连做上限批数、批间不重复投喂、能终止」，零 DB 变更
D) 真跑一轮 _run_review（本地兜底判定 + 禁止成篇）：零 LLM、零篇章，
   但真实落库，观察 pending 是否被消化、评审窗口是否推进
"""
import asyncio
import inspect
import sys

sys.path.insert(0, "/opt/solopalx/backend")

from sqlalchemy import text  # noqa: E402
from app.database import async_session, engine  # noqa: E402


class NoCommitSession:
    """代理 session：只把 commit 变成 no-op（保持事务不落库），其余原样转发。"""

    def __init__(self, db):
        self._db = db

    def __getattr__(self, name):
        return getattr(self._db, name)

    async def commit(self):
        return None


async def fetch(conn, sql):
    r = await conn.execute(text(sql))
    return r.fetchall()


async def main():
    import app.config as cfg
    import app.services.chat_service as cs
    import app.services.promise_service as ps
    import app.services.story_service as ss

    print("========== A) 新代码是否真的生效 ==========")
    print("  config.db_password 长度 =", len(cfg.settings.db_password))
    print("  story 常量: REVIEW_BATCH_LIMIT=%s MAX_BATCHES_PER_REVIEW=%s DAILY_REVIEW_QUOTA=%s "
          "BACKLOG_TRIGGER=%s FALLBACK_CHAPTER_SCORE=%s"
          % (ss.REVIEW_BATCH_LIMIT, ss.MAX_BATCHES_PER_REVIEW, ss.DAILY_REVIEW_QUOTA,
             ss.BACKLOG_TRIGGER, ss.FALLBACK_CHAPTER_SCORE))
    print("  StoryService.delete_owned_chapter:", hasattr(ss.StoryService, "delete_owned_chapter"))
    print("  StoryService._pending_count:", hasattr(ss.StoryService, "_pending_count"))
    print("  ChatService._group_story_owner:", hasattr(cs.ChatService, "_group_story_owner"))
    print("  maybe_extract_promise 签名:", str(inspect.signature(ps.maybe_extract_promise)))

    async with engine.connect() as conn:
        rows = await fetch(conn, "SELECT DISTINCT INDEX_NAME FROM information_schema.STATISTICS "
                                 "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='story_candidates'")
        print("  story_candidates 索引:", sorted(x[0] for x in rows))

        print("========== B) 孤儿候选清理（真实调用）==========")
        rows = await fetch(conn, "SELECT sc.room_id, sc.source_message_id FROM story_candidates sc "
                                 "LEFT JOIN chat_messages cm ON cm.id = sc.source_message_id "
                                 "WHERE sc.source_message_id IS NOT NULL AND cm.id IS NULL "
                                 "GROUP BY sc.room_id, sc.source_message_id LIMIT 500")
        orphans = [(row[0], row[1]) for row in rows]
        print("  清理前 孤儿(room,source_msg) 组数 =", len(orphans))
        if orphans:
            svc = cs.ChatService(None)
            for room_id, src_id in orphans:
                await svc._cleanup_memory_for_message(room_id, None, source_id=src_id)
            for _ in range(120):
                alive = [t for t in list(cs._background_tasks) if not t.done()]
                if not alive:
                    break
                await asyncio.gather(*alive, return_exceptions=True)
        async with async_session() as c2:
            r = await c2.execute(text(
                "SELECT COUNT(*) FROM story_candidates sc LEFT JOIN chat_messages cm "
                "ON cm.id = sc.source_message_id "
                "WHERE sc.source_message_id IS NOT NULL AND cm.id IS NULL"))
            print("  清理后 孤儿总数 =", r.scalar())

    print("========== C) 多批消化循环（打桩，零 DB 变更）==========")
    batches = []
    orig_editor = ss.StoryService._editor_decide

    async def blind_editor(self, room_id, candidates, chapters, state):
        """对所有候选都不给判定 → 全部保持 pending，用来验证 exclude_ids 真的在防重复投喂。"""
        batches.append([c.id for c in candidates])
        return [{"candidate_id": 999999999, "decision": "ignore"}]

    ss.StoryService._editor_decide = blind_editor
    try:
        async with async_session() as db:
            svc = ss.StoryService(NoCommitSession(db))
            reviewed = await svc._run_review(2)
        print("  reviewed =", reviewed, "| 批数 =", len(batches), "(上限 %s)" % ss.MAX_BATCHES_PER_REVIEW)
        for i, b in enumerate(batches, 1):
            print("    批%d 投喂 %d 条 首尾=%s..%s" % (i, len(b), b[0] if b else None, b[-1] if b else None))
        flat = [i for b in batches for i in b]
        print("  投喂总条数 =", len(flat), "| 去重后 =", len(set(flat)))
        assert len(batches) <= ss.MAX_BATCHES_PER_REVIEW, "批数超过上限"
        assert len(flat) == len(set(flat)), "同一候选被重复投喂（exclude_ids 失效）"
        assert len(batches) == ss.MAX_BATCHES_PER_REVIEW, "没有连做满上限批数"
        print("  LOOP_OK")
    finally:
        ss.StoryService._editor_decide = orig_editor

    print("========== D) 真实一轮评审（本地兜底 + 禁止成篇，零 LLM）==========")
    orig_can = ss.StoryService._can_generate
    calls = []

    async def local_editor(self, room_id, candidates, chapters, state):
        calls.append(len(candidates))
        dicts = [{"candidate_id": c.id, "event_type": c.event_type,
                  "relation_advance": c.relation_advance, "first_time": c.first_time,
                  "promise": c.promise, "future_plan": c.future_plan} for c in candidates]
        return self._local_fallback_decision_from_dicts(dicts)

    async def never_generate(self, state, item):
        return False  # 禁止成篇：不造篇章、不调写手

    ss.StoryService._editor_decide = local_editor
    ss.StoryService._can_generate = never_generate
    try:
        async with async_session() as db:
            svc = ss.StoryService(db)
            r = await db.execute(text("SELECT COUNT(*) FROM story_candidates WHERE room_id=2 AND status='pending'"))
            print("  评审前 room2 pending =", r.scalar())
            await svc._run_review(2)
            r = await db.execute(text("SELECT COUNT(*) FROM story_candidates WHERE room_id=2 AND status='pending'"))
            print("  评审后 room2 pending =", r.scalar())
        print("  各批投喂条数 =", calls)
    finally:
        ss.StoryService._editor_decide = orig_editor
        ss.StoryService._can_generate = orig_can

    async with engine.connect() as conn:
        rows = await fetch(conn, "SELECT status, COUNT(*) FROM story_candidates WHERE room_id=2 "
                                 "GROUP BY status ORDER BY status")
        print("  room2 候选分布:", [(str(a), b) for a, b in rows])
        rows = await fetch(conn, "SELECT id, message_count_since_review, total_message_count, "
                                 "daily_review_count, review_date, last_review_at FROM story_states WHERE room_id=2")
        print("  room2 state:", rows)
        rows = await fetch(conn, "SELECT COUNT(*) FROM story_candidates sc LEFT JOIN chat_messages cm "
                                 "ON cm.id = sc.source_message_id WHERE sc.source_message_id IS NOT NULL AND cm.id IS NULL")
        print("  孤儿候选总数 =", rows[0][0])

    print("VERIFY_DONE")


asyncio.run(main())
