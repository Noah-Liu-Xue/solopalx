from datetime import datetime
from typing import Optional

from sqlalchemy import String, Text, Integer, ForeignKey, DateTime, Index, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class Memory(Base):
    __tablename__ = "memories"
    __table_args__ = (Index("idx_room_importance", "room_id", "importance", "created_at"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("chat_rooms.id", ondelete="CASCADE"), nullable=False)
    type: Mapped[str] = mapped_column(String(50), default="fact")
    content: Mapped[str] = mapped_column(Text, nullable=False)
    importance: Mapped[int] = mapped_column(Integer, default=3)
    # ---- 来源血缘（防污染：可追溯、可删除、可重建）----
    source_type: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)   # private / group
    source_id: Mapped[Optional[int]] = mapped_column(nullable=True)                 # 来源消息 id（chat_messages.id）
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
