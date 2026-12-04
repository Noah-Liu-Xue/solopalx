from datetime import datetime
from typing import Optional

from sqlalchemy import String, Text, Boolean, ForeignKey, DateTime, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class Character(Base):
    """可自定义身份的 AI 陪聊角色（一个人设）。"""

    __tablename__ = "characters"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    # 身份标签，例如「女友」「导师」，支持自由填写
    identity: Mapped[str] = mapped_column(String(50), nullable=False, default="朋友")
    # 双方关系的一句话描述，例如「我是你的男朋友」「我是来请教你的学生」
    relationship: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    personality: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    background_story: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    speaking_style: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # 语音音色（edge-tts voice 名，如 zh-CN-XiaoxiaoNeural）；NULL=默认晓晓。
    # 仅影响 TTS 合成，不改变文字回复。
    voice: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    greeting: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    avatar_url: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    background_image: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    # 「我们的故事」分组标题，默认「我和{name}的故事」，用户可自定义
    story_group_title: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    # 置顶时间戳（UTC naive）：NULL=未置顶；置顶的卡片在列表最前，同批置顶按时间倒序
    pinned_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )
