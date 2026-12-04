from datetime import datetime
from typing import Optional

from sqlalchemy import String, Text, Integer, ForeignKey, DateTime, Index, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class MemorySummary(Base):
    """中期记忆摘要（分层记忆「中期层」）。

    把较早的一段消息按时间窗口滚动总结成段落摘要，避免每次把全量历史塞进 prompt。
    记录来源消息范围（source_start_id ~ source_end_id）+ 来源类型，可追溯、可重建；
    来源消息被撤回/删除时，对应摘要标记失效或重建（见 layered_memory）。
    """
    __tablename__ = "memory_summaries"
    __table_args__ = (
        Index("idx_msummary_room", "room_id", "window_end_id"),
        Index("idx_msummary_character", "character_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("chat_rooms.id", ondelete="CASCADE"), nullable=False)
    character_id: Mapped[Optional[int]] = mapped_column(ForeignKey("characters.id", ondelete="SET NULL"), nullable=True)
    # 摘要文本
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # 来源血缘：覆盖的消息 id 范围（chat_messages.id）
    source_type: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)  # private / group
    window_start_id: Mapped[Optional[int]] = mapped_column(nullable=True)
    window_end_id: Mapped[Optional[int]] = mapped_column(nullable=True)
    # 时间范围（北京时间语义）：摘录自来源消息的 created_at（naive UTC），输出时经 utc_iso 转北京时间。
    # 只读元数据，不反写原始消息。
    window_start_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    window_end_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    # 本段摘要浓缩的消息条数
    msg_count: Mapped[int] = mapped_column(Integer, default=0)
    # 是否已失效（来源消息被删除后置位，避免注入已失效内容）
    invalidated: Mapped[bool] = mapped_column(default=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
