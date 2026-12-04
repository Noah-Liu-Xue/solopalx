from datetime import datetime
from typing import Optional

from sqlalchemy import String, Integer, DateTime, ForeignKey, JSON, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class CharacterState(Base):
    """角色自主聊天的运行时状态：精力/情绪/冷却/频控，按角色一行。"""

    __tablename__ = "character_states"

    character_id: Mapped[int] = mapped_column(
        ForeignKey("characters.id", ondelete="CASCADE"), primary_key=True
    )
    energy: Mapped[int] = mapped_column(Integer, default=100)
    mood: Mapped[str] = mapped_column(String(32), default="normal")
    # 用户在私聊里最后一次回复时刻：用户回复后重置私聊主动冷却
    last_user_replied_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    # 私聊主动冷却截止：冷却期内不发起主动消息
    private_cooldown_until: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    # 连续未回复的主动消息数：用于「未回复惩罚」与退避档位
    unanswered_strikes: Mapped[int] = mapped_column(Integer, default=0)
    # 离线主动档位（用户不在线时 5h→24h→72h 递进主动，走完 3 档后停摆）
    offline_strikes: Mapped[int] = mapped_column(Integer, default=0)
    # 群聊发言时间窗（最近发言时间戳 JSON 数组）：配合 5 分钟最多 3 条的频控
    group_speech_window: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )
