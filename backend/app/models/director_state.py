from datetime import datetime
from typing import Optional

from sqlalchemy import String, Integer, Boolean, DateTime, ForeignKey, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class AiDirectorState(Base):
    """群导演状态：每个群的自主聊天进度由集中式导演统一推进（每轮只选 1 人发言）。"""

    __tablename__ = "ai_director_states"

    room_id: Mapped[int] = mapped_column(
        ForeignKey("chat_rooms.id", ondelete="CASCADE"), primary_key=True
    )
    # 当前话题（检测到的最新用户话题；空 = 无活跃话题）
    topic: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    # 本轮话题已推进的轮次（每条 AI 消息 = 1 轮）
    turn_count: Mapped[int] = mapped_column(Integer, default=0)
    # 上一位发言角色 id（选人时做「最近发言惩罚」）
    last_speaker_id: Mapped[Optional[int]] = mapped_column(nullable=True)
    # 当前话题开始时间；用户插入时暂停、回复完成后重置
    round_started_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    # 用户一发言置 1，AI 回复完成重置 0；暂停期间导演不派新轮次
    paused: Mapped[bool] = mapped_column(Boolean, default=False)
    # 上一个话题结束时间：防止「沉默 60s → 自聊 → 又沉默 60s」无限循环，
    # 话题结束后需间隔 idle_restart_seconds（默认 30 分钟）或用户再发言才开新话题
    topic_ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    # 离线主动档位（用户不在线时 5h→24h→72h 递进开话题，走完 3 档后停摆）
    offline_strikes: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )
