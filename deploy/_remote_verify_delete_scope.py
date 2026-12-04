# -*- coding: utf-8 -*-
"""事务内零风险验证「删除作用域」（全部在未提交事务里跑，结束自动回滚）：

T1) delete_chapter          -> story_feedback 里该 chapter_id 的行被清掉
T2) clear_all               -> 该 room_id 的 feedback 全清
T3) delete_character_stories -> 候选清理范围：本角色名下 + 其私聊房 NULL 候选 +
                                  「本角色是该群首个成员」的群房 NULL 候选；
                                 不该动「本角色不是首个成员」的群房候选
"""
import asyncio
import sys

sys.path.insert(0, "/opt/solopalx/backend")

from sqlalchemy import text, select, func  # noqa: E402
from app.database import async_session  # noqa: E402


class NoCommitSession:
    def __init__(self, db):
        self._db = db

    def __getattr__(self, name):
        return getattr(self._db, name)

    async def commit(self):
        return None


async def main():
    from app.models.chat_room import ChatRoom
    from app.models.character import Character
    from app.models.room_character import RoomCharacter
    from app.models.story import StoryCandidate, StoryChapter, StoryFeedback
    from app.services.story_service import StoryService

    async with async_session() as db:
        svc = StoryService(NoCommitSession(db))

        # ---- T1: delete_chapter 清 feedback ----
        room = (await db.execute(
            select(ChatRoom).where(ChatRoom.character_id.isnot(None), ChatRoom.type == "private").limit(1)
        )).scalar_one_or_none()
        assert room is not None, "找不到私聊房"
        print("T1 用房间:", room.id, "角色:", room.character_id, "owner:", room.owner_id)
        ch = StoryChapter(room_id=room.id, character_id=room.character_id, chapter_no=99991,
                          title="__tmp_t1__", content="tmp")
        db.add(ch)
        await db.flush()
        db.add(StoryFeedback(room_id=room.id, chapter_id=ch.id, action="favorite"))
        await db.flush()
        before = (await db.execute(select(func.count()).select_from(StoryFeedback)
                                   .where(StoryFeedback.chapter_id == ch.id))).scalar()
        ok = await svc.delete_chapter(ch.id, room.id)
        after = (await db.execute(select(func.count()).select_from(StoryFeedback)
                                  .where(StoryFeedback.chapter_id == ch.id))).scalar()
        ch_left = (await db.execute(select(func.count()).select_from(StoryChapter)
                                    .where(StoryChapter.id == ch.id))).scalar()
        print("  T1 delete_chapter 返回=%s feedback %s -> %s, 章节剩余=%s" % (ok, before, after, ch_left))
        assert ok and before > 0 and after == 0 and ch_left == 0, "T1 FAIL"

        # ---- T2: clear_all 清 feedback ----
        ch2 = StoryChapter(room_id=room.id, character_id=room.character_id, chapter_no=99992,
                           title="__tmp_t2__", content="tmp")
        db.add(ch2)
        await db.flush()
        db.add(StoryFeedback(room_id=room.id, chapter_id=ch2.id, action="reread"))
        await db.flush()
        fb_before = (await db.execute(select(func.count()).select_from(StoryFeedback)
                                      .where(StoryFeedback.room_id == room.id))).scalar()
        n = await svc.clear_all(room.id)
        fb_after = (await db.execute(select(func.count()).select_from(StoryFeedback)
                                     .where(StoryFeedback.room_id == room.id))).scalar()
        print("  T2 clear_all 删篇章=%s feedback(room=%s) %s -> %s" % (n, room.id, fb_before, fb_after))
        assert fb_before > 0 and fb_after == 0, "T2 FAIL"

        # ---- T3: delete_character_stories 作用域 ----
        # 找一个既是某群成员的角色，并分别统计三类候选
        rc = (await db.execute(
            select(RoomCharacter.character_id, RoomCharacter.room_id)
            .order_by(RoomCharacter.id)
        )).all()
        by_char = {}
        for cid, rid in rc:
            by_char.setdefault(cid, []).append(rid)
        target = None
        for cid, rids in by_char.items():
            char = (await db.execute(select(Character).where(Character.id == cid))).scalar_one_or_none()
            if char is None:
                continue
            target = (cid, char.owner_id, rids)
            break
        assert target, "找不到可测角色"
        cid, owner_id, rids = target
        print("T3 测试角色:", cid, "owner:", owner_id, "所在房:", rids)

        # 该角色私聊房
        priv = (await db.execute(select(ChatRoom.id).where(
            ChatRoom.character_id == cid, ChatRoom.type == "private"))).scalar()
        # 本角色为「首个成员」的群房
        first_rooms = []
        for rid in rids:
            rc_all = (await db.execute(
                select(RoomCharacter.id, RoomCharacter.character_id)
                .where(RoomCharacter.room_id == rid).order_by(RoomCharacter.id)
            )).all()
            if rc_all and rc_all[0][1] == cid:
                first_rooms.append(rid)

        before_total = (await db.execute(select(func.count()).select_from(StoryCandidate))).scalar()
        before_scope = (await db.execute(select(func.count()).select_from(StoryCandidate).where(
            StoryCandidate.character_id == cid
        ))).scalar()
        print("  清理前: 候选总数=%s 该角色名下=%s 私聊房=%s 首成员群房=%s"
              % (before_total, before_scope, priv, first_rooms))

        # 记住「非首成员群房」里的 NULL 候选（不该被删）
        other_rooms = [r for r in rids if r not in first_rooms]
        untouched_before = 0
        if other_rooms:
            untouched_before = (await db.execute(select(func.count()).select_from(StoryCandidate).where(
                StoryCandidate.character_id.is_(None), StoryCandidate.room_id.in_(other_rooms)
            ))).scalar()

        n = await svc.delete_character_stories(cid, owner_id)
        print("  delete_character_stories 返回删除篇章数 =", n)

        after_scope = (await db.execute(select(func.count()).select_from(StoryCandidate).where(
            StoryCandidate.character_id == cid
        ))).scalar()
        conds = [StoryCandidate.character_id.is_(None) & (StoryCandidate.room_id == priv)] if priv else []
        if first_rooms:
            conds.append(StoryCandidate.character_id.is_(None) & StoryCandidate.room_id.in_(first_rooms))
        from sqlalchemy import or_
        left_null = 0
        if conds:
            left_null = (await db.execute(select(func.count()).select_from(StoryCandidate)
                                          .where(or_(*conds)))).scalar()
        untouched_after = 0
        if other_rooms:
            untouched_after = (await db.execute(select(func.count()).select_from(StoryCandidate).where(
                StoryCandidate.character_id.is_(None), StoryCandidate.room_id.in_(other_rooms)
            ))).scalar()
        fb_ok = (await db.execute(select(func.count()).select_from(StoryFeedback).where(
            StoryFeedback.room_id == (priv or -1)))).scalar()
        print("  清理后: 该角色名下=%s 私聊/首成员群房 NULL 候选=%s"
              % (after_scope, left_null))
        print("  非首成员群房 NULL 候选: %s -> %s (应保持不变)" % (untouched_before, untouched_after))
        print("  私聊房 feedback 剩余 =", fb_ok)
        assert after_scope == 0 and left_null == 0, "T3 FAIL：作用域内候选没删干净"
        assert untouched_before == untouched_after, "T3 FAIL：误删了其他群房的候选"
        assert fb_ok == 0, "T3 FAIL：私聊房 feedback 没清"

        # 全程未提交 -> 回滚
        await db.rollback()

    async with async_session() as db2:
        r = await db2.execute(text("SELECT COUNT(*) FROM story_feedback"))
        print("回滚后 story_feedback 行数 =", r.scalar(), "（线上基线 0）")
        r = await db2.execute(text("SELECT COUNT(*) FROM story_chapters"))
        print("回滚后 story_chapters 行数 =", r.scalar(), "（线上基线 2）")

    print("DELETE_SCOPE_OK")


asyncio.run(main())
