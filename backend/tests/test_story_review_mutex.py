# -*- coding: utf-8 -*-
"""故事评审并发互斥测试：同一房间的并发评审只能跑一次（防重复成篇）。

运行： python -B <PROJECT_ROOT>/backend//tests//test_story_review_mutex.py
"""
import asyncio
import sys

sys.path.insert(0, r"<PROJECT_ROOT>/backend")
sys.dont_write_bytecode = True

from app.services import story_service as ss  # noqa: E402

calls = []


async def main():
    svc = ss.StoryService(None)          # db 用不到：被测的是互斥层
    real_impl = svc._run_review_impl

    async def fake_impl(room_id):
        calls.append(room_id)
        await asyncio.sleep(0.15)         # 模拟写手调用耗时
        return True

    svc._run_review_impl = fake_impl

    print("== 1) 同一房间并发两次 → 只跑一次 ==")
    calls.clear()
    r = await asyncio.gather(svc._run_review(2), svc._run_review(2))
    assert calls == [2], f"应只调用一次实现，实际 {calls}"
    assert r[0] is True and r[1] is False, f"第二次应返回 False 被跳过，实际 {r}"
    print("  OK   调用次数 =", len(calls), "| 返回值 =", r)

    print("== 2) 不同房间可并发 ==")
    calls.clear()
    await asyncio.gather(svc._run_review(2), svc._run_review(4))
    assert sorted(calls) == [2, 4], f"不同房间都应执行，实际 {calls}"
    print("  OK   两个房间都执行了", calls)

    print("== 3) 跑完后锁释放（可再次评审）==")
    calls.clear()
    ok = await svc._run_review(2)
    assert ok is True and calls == [2], f"锁未释放：{calls}"
    assert 2 not in ss._review_in_flight, "评审结束后房间应移出在跑集合"
    print("  OK   锁已释放，可再次评审")

    svc._run_review_impl = real_impl
    print("STORY_REVIEW_MUTEX_OK")


asyncio.run(main())
