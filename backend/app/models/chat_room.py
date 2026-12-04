from datetime import datetime
from typing import Optional

from sqlalchemy import String, Boolean, ForeignKey, DateTime, Enum, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class ChatRoom(Base):
    __tablename__ = "chat_rooms"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    # 群公告（可选），群聊 Prompt 注入用
    announcement: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    type: Mapped[str] = mapped_column(
        Enum("private", "group", name="room_type"), default="private", nullable=False
    )
    scene_id: Mapped[Optional[int]] = mapped_column(ForeignKey("scenes.id", ondelete="SET NULL"), nullable=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    # 绑定一个角色（私聊房间 = 某个人设的专属对话），群聊可为空
    character_id: Mapped[Optional[int]] = mapped_column(ForeignKey("characters.id", ondelete="SET NULL"), nullable=True)
    ai_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # 群聊头像/背景（可选，由房主在群设置里上传）
    avatar_url: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    background_image: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    # 置顶时间（NULL=未置顶；群聊列表置顶在前，与角色 pinned_at 口径一致）
    pinned_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
