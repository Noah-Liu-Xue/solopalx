from datetime import datetime, time
from typing import Optional

from sqlalchemy import String, Integer, Boolean, DateTime, ForeignKey, Time, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class UserPref(Base):
    """用户对 AI 自主聊天的开关与频率配置（每用户一行，缺省走默认值）。"""

    __tablename__ = "user_prefs"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    # 是否允许 AI 主动发私聊消息
    proactive_private: Mapped[bool] = mapped_column(Boolean, default=True)
    # 是否允许群聊里 AI 角色自己聊天
    group_self_chat: Mapped[bool] = mapped_column(Boolean, default=True)
    # 免打扰时段（24 小时制，如 23:00 - 08:00）：期间不主动发私聊
    dnd_start: Mapped[Optional[time]] = mapped_column(Time, nullable=True)
    dnd_end: Mapped[Optional[time]] = mapped_column(Time, nullable=True)
    # 每用户每天主动私聊上限
    max_proactive_daily: Mapped[int] = mapped_column(Integer, default=3)
    # 群聊单话题最多轮次（每轮只发 1 条）
    max_group_rounds: Mapped[int] = mapped_column(Integer, default=8)
    # 合规：是否开启使用时长提醒（默认开启）
    usage_reminder: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )
