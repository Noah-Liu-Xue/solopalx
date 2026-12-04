from datetime import datetime
from typing import Optional

from sqlalchemy import String, DateTime, Enum, Index, JSON, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class DelayTask(Base):
    """自主调度的延迟任务队列（MVP 用 MySQL 表 + 后台轮询，生产可平滑迁移到 Redis ZSET）。

    集中调度：所有「AI 什么时候想说话」都排进这张表，由唯一调度器消费，
    避免每个角色各自定时乱发。scope_key 用于幂等防重。
    """

    __tablename__ = "delay_tasks"
    __table_args__ = (
        # 调度器领任务：WHERE status='pending' AND run_at<=NOW() ORDER BY run_at
        # ⚠️ 列顺序必须是 (status, run_at)：pending 只有数行、选择性极高，
        # 反过来写成 (run_at, status) 会让「run_at<=NOW()」命中几万条索引项（实测 74ms）。
        Index("idx_delay_status_run", "status", "run_at"),
        # 排期/幂等：WHERE kind=? AND scope_key=?（原来 scope_key 无索引 → 全表扫 4.3 万行、实测 289ms）
        Index("idx_delay_kind_scope", "kind", "scope_key"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    # 任务类型：proactive_private（私聊主动）/ group_director（群导演一轮）/ world_tick（周期性规划）
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    # 幂等键：如 private:1:3（room:char）、group:2；同 scope 已有 pending/running 任务时先取消再排
    scope_key: Mapped[str] = mapped_column(String(128), nullable=False)
    payload: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    run_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    # pending / running / done / cancelled
    status: Mapped[str] = mapped_column(
        Enum("pending", "running", "done", "cancelled", name="delay_status"),
        default="pending", nullable=False,
    )
    taken_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    retry_count: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )
