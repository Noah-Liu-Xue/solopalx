"""自主调度器（MVP）：uvicorn 内起单个 asyncio 后台任务。

- 每 scheduler_poll_seconds 秒轮询 delay_tasks，用 FOR UPDATE SKIP LOCKED 领取到期任务；
- 启动时 recover：把遗留的 running 任务恢复为 pending（进程重启不丢任务）；
- 每 world_tick_seconds 秒跑一次 world_tick（规划下一次「该谁主动说话」）。

uvicorn 已是单进程，进程内锁 + SKIP LOCKED 足够；生产再拆独立调度器进程 + Redis 选主。
"""
import asyncio
import os
import random
from datetime import timedelta

from sqlalchemy import select, update

from app.config import settings
from app.database import async_session
from app.models.delay_task import DelayTask
from app.services import autonomy, director_service, delegation_service, promise_service, proactive_service
from app.services.task_queue import utc_now
from app.utils.logger import get_logger

logger = get_logger("scheduler")

PROCESS_ID = f"uvicorn-{os.getpid()}"

# 持有后台任务强引用，防止被 GC
_scheduler_task: asyncio.Task | None = None


async def claim_due(db, now, limit: int = 10) -> list[DelayTask]:
    """领取到期任务。

    MySQL 5.7 不支持 FOR UPDATE SKIP LOCKED，改用「原子 UPDATE 抢占」：
    先 SELECT 出候选 id（快照，不锁），再用 UPDATE ... WHERE status='pending'
    原子地把它们置为 running。InnoDB 行锁保证并发进程只会有一个成功
    （rowcount 才是真正抢到的）。多实例/多 worker 下同样安全。
    """
    # 1) 候选 id 快照
    res = await db.execute(
        select(DelayTask.id)
        .where(DelayTask.run_at <= now, DelayTask.status == "pending")
        .order_by(DelayTask.run_at)
        .limit(limit)
    )
    ids = [r for r in res.scalars().all()]
    if not ids:
        return []
    # 2) 原子抢占：仅 status='pending' 的行会被置为 running
    res = await db.execute(
        update(DelayTask)
        .where(DelayTask.id.in_(ids), DelayTask.status == "pending")
        .values(status="running", taken_by=PROCESS_ID)
    )
    await db.commit()
    if res.rowcount == 0:
        return []
    # 3) 查回真正抢到的行（其它进程可能已把部分行抢走）
    got = await db.execute(
        select(DelayTask).where(
            DelayTask.id.in_(ids),
            DelayTask.status == "running",
            DelayTask.taken_by == PROCESS_ID,
        )
    )
    return list(got.scalars().all())


async def dispatch(db, task: DelayTask) -> None:
    """分发并执行一个任务；失败指数退避重试（最多 3 次）。"""
    try:
        if task.kind == "proactive_private":
            await proactive_service.handle_proactive_private(task)
        elif task.kind == "group_director":
            await director_service.handle_group_director(task)
        elif task.kind == "delegation_evaluate":
            # 委派任务（deferred 到期 / 频率限制延后）重评估
            await delegation_service.handle_delegation_evaluate(task)
        elif task.kind == "time_promise":
            # 时间约定兑现（AI 与用户约定了未来时间，如「明天七点我叫你」）到点主动发消息
            await promise_service.handle_time_promise(task)
        elif task.kind == "world_tick":
            await autonomy.world_tick(db)
        else:
            logger.warning("[scheduler] 未知任务类型 %s", task.kind)
        task.status = "done"
    except Exception as e:
        # 【健壮性修复 2026-10-03】异常可能已把 session 置于失败态（例如 handler 内部触发 DB 报错）。
        # 原实现直接改 task.status 再 commit：commit 会再次抛错并冒泡到主循环，
        # 结果是该任务永远停在 running（不再被领取）、本批后续任务也被整批跳过（队头阻塞）。
        # 这里先 rollback 恢复 session，再用干净的 session 重新取回任务更新状态。
        task_id = task.id
        try:
            await db.rollback()
        except Exception:
            pass
        try:
            fresh = (
                await db.execute(select(DelayTask).where(DelayTask.id == task_id))
            ).scalar_one_or_none()
            if fresh is None:
                return
            fresh.retry_count += 1
            if fresh.retry_count >= 3:
                fresh.status = "done"
                logger.warning("[scheduler] 任务 %s(%s) 连续失败，放弃：%s: %s", task_id, fresh.kind, type(e).__name__, e)
            else:
                fresh.status = "pending"
                fresh.run_at = utc_now() + timedelta(seconds=min(2 ** fresh.retry_count, 60))
                logger.warning("[scheduler] 任务 %s(%s) 失败，%s 次后重试：%s: %s", task_id, fresh.kind, fresh.retry_count, type(e).__name__, e)
            await db.commit()
        except Exception as e2:
            try:
                await db.rollback()
            except Exception:
                pass
            logger.warning("[scheduler] 任务 %s 状态更新失败：%s: %s", task_id, type(e2).__name__, e2)
        return
    await db.commit()


async def _scheduler_loop() -> None:
    """主循环：轮询到期任务 + 周期 world_tick。"""
    last_tick = utc_now() - timedelta(seconds=settings.world_tick_seconds)
    while True:
        try:
            now = utc_now()
            if (now - last_tick).total_seconds() >= settings.world_tick_seconds:
                last_tick = now
                await _run_world_tick()
            async with async_session() as db:
                tasks = await claim_due(db, now)
                for t in tasks:
                    # 单个任务异常不得中断本批：否则本批剩余任务会永远停在 running
                    tid, tkind = t.id, t.kind
                    try:
                        await dispatch(db, t)
                    except Exception as e:
                        logger.warning("[scheduler] 分发 %s(%s) 异常：%s: %s", tid, tkind, type(e).__name__, e)
        except Exception as e:
            logger.warning("[scheduler] 循环异常：%s: %s", type(e).__name__, e)
        await asyncio.sleep(settings.scheduler_poll_seconds)


async def _run_world_tick() -> None:
    """world_tick 独立会话执行，失败不影响主循环。"""
    try:
        async with async_session() as db:
            await autonomy.world_tick(db)
            # get_or_create 的 pref/state 新行需要落库（schedule_task 内部也可能已提交）
            await db.commit()
    except Exception as e:
        logger.warning("[scheduler] world_tick 失败：%s: %s", type(e).__name__, e)


async def recover_pending() -> None:
    """启动恢复：把遗留的 running（上次进程被重启打断）恢复为 pending 重新排期。"""
    async with async_session() as db:
        res = await db.execute(select(DelayTask).where(DelayTask.status == "running"))
        rows = list(res.scalars().all())
        for t in rows:
            t.status = "pending"
            t.taken_by = None
        if rows:
            await db.commit()
            logger.info("[scheduler] 恢复 %s 个遗留任务", len(rows))


async def start_scheduler() -> None:
    """main.py lifespan 里调用：recover 后启动常驻循环。"""
    global _scheduler_task
    await recover_pending()
    _scheduler_task = asyncio.create_task(_scheduler_loop())
    logger.info("[scheduler] 已启动（poll=%ss, tick=%ss）", settings.scheduler_poll_seconds, settings.world_tick_seconds)


def rand_seconds(lo: int, hi: int) -> float:
    """模拟打字：每条消息之间的随机延迟（秒）。"""
    return random.uniform(lo, hi)
