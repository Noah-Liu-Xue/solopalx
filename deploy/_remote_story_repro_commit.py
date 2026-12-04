"""对照实验：真实走一次 maybe_review(force=False) 并落库。

区别于此前的只读复现：这次**允许提交**，用于判断「线上应用路径的写入到底有没有生效」。
为避免生成新章节，把 _generate_chapter 打成 return False（决定为 chapter 时降级为 fragment）。
"""
import asyncio
import sys

sys.path.insert(0, "/opt/solopalx/backend")

from sqlalchemy import text  # noqa: E402
from app.database import async_session  # noqa: E402
from app.services.story_service import StoryService  # noqa: E402

ROOM = 2


async def snapshot(tag):
    async with async_session() as db:
        res = await db.execute(
            text("SELECT id FROM story_candidates WHERE room_id=:r AND status='pending' ORDER BY id LIMIT 12"),
            {"r": ROOM},
        )
        ids = [r[0] for r in res.fetchall()]
        res2 = await db.execute(
            text("SELECT message_count_since_review, daily_review_count, last_review_at "
                 "FROM story_states WHERE room_id=:r"),
            {"r": ROOM},
        )
        st = res2.fetchone()
        print("%-8s pending窗口=%s  state=%s" % (tag, ids, tuple(st)))


async def main():
    await snapshot("BEFORE")

    async with async_session() as db:
        svc = StoryService(db)

        async def _no_chapter(*a, **k):
            print("   [_generate_chapter 被调用，已拦截为 False]")
            return False
        svc._generate_chapter = _no_chapter

        st = await svc._get_or_create_state(ROOM)
        st.message_count_since_review = 19  # 让 milestone 命中（真实路径 force=False）
        pend_ids = [c.id for c in await svc._get_pending_candidates(ROOM)]
        print("窗口 =", pend_ids)
        reviewed = await svc.maybe_review(ROOM)
        print("maybe_review 返回:", reviewed)

    await snapshot("AFTER")

    async with async_session() as db:
        rows = (await db.execute(text(
            "SELECT id, status FROM story_candidates WHERE id BETWEEN 661 AND 672 ORDER BY id"))).fetchall()
        print("661..672 状态:", [tuple(r) for r in rows])

    print("REPRO_COMMIT_DONE")


asyncio.run(main())
