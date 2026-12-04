"""延迟任务队列的增删查（集中调度）。

原则：所有「AI 什么时候想说话」统一排进 delay_tasks，由唯一调度器消费。
同 (kind, scope_key) 已有 pending/running 任务时先取消再排，保证幂等不重复调度。
"""
import time
from datetime import datetime, timedelta, timezone
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.delay_task import DelayTask
from app.models.proactive_log import AiProactiveLog


async def prune_proactive_logs(db: AsyncSession, *, keep_days: int = 90, min_interval_s: int = 3600) -> int:
    """清理过期的主动消息审计日志（ai_proactive_logs），限制其无界增长。

    背景：每条主动消息决策（评分/退回/发送）都写一行审计日志，按当前速率约 1300 行/天，
    线上已积到 2.9 万行 / 7.1MB 且**只增不减**（原先没有任何保留策略）。
    保留窗口取 90 天：审计用途足够，且能长期把表压在十万行以内。

    与 prune_finished_tasks 一样按「最多每小时一次」限流；异常由调用方兜底。
    """
    global _last_log_prune_at
    now_m = time.monotonic()
    if now_m - _last_log_prune_at < min_interval_s:
        return 0
    _last_log_prune_at = now_m
    cutoff = utc_now() - timedelta(days=keep_days)
    res = await db.execute(
        delete(AiProactiveLog).where(AiProactiveLog.created_at < cutoff)
    )
    await db.commit()
    return res.rowcount or 0


def utc_now() -> datetime:
    """数据库存 naive UTC（服务器时区 UTC），这里统一用无时区的 UTC 时间。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


async def schedule_task(db: AsyncSession, kind: str, scope_key: str, run_at: datetime, payload: dict | None = None) -> DelayTask:
    """排一个任务：同 scope 的旧任务取消，新任务插入。"""
    res = await db.execute(
        select(DelayTask).where(
            DelayTask.kind == kind,
            DelayTask.scope_key == scope_key,
            DelayTask.status.in_(["pending", "running"]),
        )
    )
    for old in res.scalars().all():
        old.status = "cancelled"
    task = DelayTask(kind=kind, scope_key=scope_key, payload=payload, run_at=run_at, status="pending")
    db.add(task)
    await db.commit()
    await db.refresh(task)
    return task


async def cancel_by_scope(db: AsyncSession, kind: str, scope_key: str) -> int:
    """取消某 scope 下所有待执行/执行中任务（用户发言时调用）。返回取消条数。"""
    res = await db.execute(
        select(DelayTask).where(
            DelayTask.kind == kind,
            DelayTask.scope_key == scope_key,
            DelayTask.status.in_(["pending", "running"]),
        )
    )
    rows = list(res.scalars().all())
    for t in rows:
        t.status = "cancelled"
    if rows:
        await db.commit()
    return len(rows)


async def has_active_task(db: AsyncSession, kind: str, scope_key: str) -> bool:
    res = await db.execute(
        select(DelayTask.id).where(
            DelayTask.kind == kind,
            DelayTask.scope_key == scope_key,
            DelayTask.status.in_(["pending", "running"]),
        ).limit(1)
    )
    return res.scalar_one_or_none() is not None


async def active_task_run_at(db: AsyncSession, kind: str, scope_key: str) -> datetime | None:
    """该 scope 下待执行/执行中任务的**最早** run_at（无则 None）。

    用于规划时判断「是否已有不晚于本次预期时刻的任务」——有则跳过，避免每个 tick
    都「取消旧任务 + 新建一条」把表刷爆；但若已排队任务比预期更晚（例如状态变化后
    应该更早触发），则应重新排期（schedule_task 会先取消旧的）。
    """
    res = await db.execute(
        select(DelayTask.run_at).where(
            DelayTask.kind == kind,
            DelayTask.scope_key == scope_key,
            DelayTask.status.in_(["pending", "running"]),
        ).order_by(DelayTask.run_at).limit(1)
    )
    return res.scalar_one_or_none()


# 上次清理时间（monotonic），用于把清理限制为「最多每小时一次」
_last_prune_at: float = 0.0
# 审计日志清理的独立限流时间戳（与 delay_tasks 的清理互不影响）
# ⚠️ 不要给这类模块级「数值」变量写类型注解以外的容器注解；这里是 float，安全。
_last_log_prune_at: float = 0.0


async def reclaim_stale_running(db: AsyncSession, *, timeout_s: int = 600) -> int:
    """把「卡在 running 超时」的任务重新置回 pending。

    背景：调度器领取任务时置 running；若进程在 dispatch 中途被 kill，或某任务卡在长时间
    await 里，该行会**永远停在 running**。而 `schedule_task` 对同 scope 是「先取消 pending/running
    再插新的」，于是这个僵尸行会让该 scope（例如某个私聊房的主动消息）被永久挡在后面——
    表现就是「这个角色再也不主动说话了」。启动时的 recover_pending() 只能处理「进程重启」，
    运行期卡死没有兜底，这里补上。
    判断依据用 updated_at（领取时会写 taken_by，触发 onupdate）。默认 10 分钟，
    远大于单次 LLM 超时（120s）× 最多 3 次重试，不会误伤正在跑的任务。
    """
    cutoff = utc_now() - timedelta(seconds=timeout_s)
    res = await db.execute(
        update(DelayTask)
        .where(DelayTask.status == "running", DelayTask.updated_at < cutoff)
        .values(status="pending", taken_by=None)
    )
    await db.commit()
    return res.rowcount or 0


async def prune_finished_tasks(db: AsyncSession, *, keep_days: int = 7, min_interval_s: int = 3600) -> int:
    """清理已完成/已取消的历史任务行，防止 delay_tasks 无界增长。

    背景：调度器每 60s 规划一次，`schedule_task` 用「取消旧的 + 插新的」实现幂等，
    于是每排一次就会留下一条 cancelled 行；线上 9 天就积到 4.4 万行 / 5.5MB，
    且这部分数据只增不减（纯基础设施数据，没有保留价值）。
    这里按「最多每小时一次」删除 7 天前的 done/cancelled 行，pending/running 不受影响。
    """
    global _last_prune_at
    now_m = time.monotonic()
    if now_m - _last_prune_at < min_interval_s:
        return 0
    _last_prune_at = now_m
    cutoff = utc_now() - timedelta(days=keep_days)
    res = await db.execute(
        delete(DelayTask).where(
            DelayTask.status.in_(["done", "cancelled"]),
            DelayTask.created_at < cutoff,
        )
    )
    await db.commit()
    return res.rowcount or 0
