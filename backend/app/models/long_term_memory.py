from datetime import datetime
from typing import Optional

from sqlalchemy import String, Text, Integer, ForeignKey, DateTime, Index, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class LongTermMemory(Base):
    """长期记忆（分层记忆「长期层」）。

    由多条中期摘要再浓缩而成，按类型归类（事实/偏好/关系/事件），
    供 AI 跨会话按话题检索注入。记录来源（character_id + 可选 room_id），
    不反写任何原始消息表。
    """
    __tablename__ = "long_term_memories"
    __table_args__ = (
        Index("idx_ltm_character", "character_id", "mem_type"),
        Index("idx_ltm_room", "room_id", "created_at"),
        # 按可见性检索（群聊只读 public）：WHERE character_id = ? AND visibility = ? ORDER BY id DESC
        Index("idx_ltm_char_vis", "character_id", "visibility", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    character_id: Mapped[int] = mapped_column(ForeignKey("characters.id", ondelete="CASCADE"), nullable=False)
    room_id: Mapped[Optional[int]] = mapped_column(ForeignKey("chat_rooms.id", ondelete="SET NULL"), nullable=True)
    # 记忆类型：fact / preference / relationship / event
    mem_type: Mapped[str] = mapped_column(String(20), default="fact", nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # 可见性（与 role_memories.visibility 同口径）：private=只源自私聊房摘要，
    # public=源自群聊摘要。群聊注入时只读 public，避免私聊内容串台到群里。
    visibility: Mapped[str] = mapped_column(
        String(16), default="private", server_default="private", nullable=False
    )
    importance: Mapped[int] = mapped_column(Integer, default=3)
    # 来源血缘：由哪些中期摘要浓缩而来（JSON 数组 memory_summaries.id），可追溯/重建
    source_summary_ids: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    # 事件发生时间（北京时间语义）：浓缩自来源摘要的 window_start_at（naive UTC），
    # 输出时经 utc_iso 转北京时间。只读元数据，不反写原始消息。
    event_time: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
