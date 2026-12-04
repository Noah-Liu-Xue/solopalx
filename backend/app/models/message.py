from datetime import datetime
from typing import Optional

from sqlalchemy import String, Text, ForeignKey, DateTime, Enum, Index, JSON, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class ChatMessage(Base):
    __tablename__ = "chat_messages"
    __table_args__ = (
        Index("idx_room_created", "room_id", "created_at"),
        # 取历史 / 游标分页：WHERE room_id=? ORDER BY id DESC LIMIT n
        # （原实现靠 PRIMARY 反向扫描再过滤 room_id：取 24 条扫 36 行、游标分页为 30 条扫 1072 行）
        Index("idx_room_id", "room_id", "id"),
        # 主动消息（AI 自聊/群导演）审计索引
        Index("idx_proactive", "is_proactive", "task_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("chat_rooms.id", ondelete="CASCADE"), nullable=False)
    sender_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    role: Mapped[str] = mapped_column(
        Enum("user", "assistant", "system", name="msg_role"), nullable=False
    )
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # 群聊发言者名：真人消息存发送者昵称，AI 消息存发言角色名（1v1 房间为 NULL）
    sender_name: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    # 图片消息：存放相对 uploads 的路径（如 "chat/chat_xxx.png"），纯文本消息为 NULL
    image_url: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    # 消息类型：text / voice / image（默认 text；图片仍沿用 image_url 字段，语音用 audio_url）
    msg_type: Mapped[str] = mapped_column(String(16), default="text", server_default="text", nullable=False)
    # 语音消息：音频相对 uploads 的路径（如 "voice/voice_xxx.webm"）与时长（秒）
    audio_url: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    duration: Mapped[Optional[float]] = mapped_column(nullable=True)
    # ---- 主动消息（AI 自主能力 MVP）----
    # 是否 AI 主动发起（非用户触发）：私聊主动关怀 / 群内 AI 自聊
    is_proactive: Mapped[bool] = mapped_column(default=False)
    # 主动类型：proactive_private（私聊主动）/ group_director（群导演自聊）
    proactive_type: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    # 来源调度任务 id（delay_tasks.id），方便追查是哪次调度产生的
    task_id: Mapped[Optional[int]] = mapped_column(nullable=True)
    # 决策审计：触发原因、评分、模型、token、审核结果等（JSON）
    meta: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    # 软删除标记：删除/撤回时置时间戳而非物理删除，便于恢复与审计
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    # ---- 受控状态变更（撤回/删除落库，防污染）----
    # normal=正常 / recalled=已撤回 / deleted=已删除
    status: Mapped[str] = mapped_column(String(16), default="normal", server_default="normal", nullable=False)
    # 撤回：操作者 + 时间
    recalled_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    recalled_by: Mapped[Optional[int]] = mapped_column(nullable=True)
    # 删除：操作者（deleted_at 已有时间）
    deleted_by: Mapped[Optional[int]] = mapped_column(nullable=True)
    # 硬删除合规：内容清空时间（暂不物理删，留存审计）
    content_cleared_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    # AI 消息归属角色 id（替代冗余 sender_name 存角色名）：私聊/群聊 AI 发言时记录，
    # 改名后展示/检索统一按此反查 characters.name，历史消息自动显示新名
    character_id: Mapped[Optional[int]] = mapped_column(nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
