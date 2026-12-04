from datetime import datetime
from typing import Optional

from sqlalchemy import String, Integer, Boolean, DateTime, ForeignKey, Enum, Index, DECIMAL, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class AiProactiveLog(Base):
    """主动消息决策审计：每一次「要不要主动说话」的判断都留痕，方便排查与调阈值。"""

    __tablename__ = "ai_proactive_logs"
    __table_args__ = (
        Index("idx_proactive_log_room", "room_id", "created_at"),
        Index("idx_proactive_log_char", "character_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    character_id: Mapped[Optional[int]] = mapped_column(ForeignKey("characters.id", ondelete="SET NULL"), nullable=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("chat_rooms.id", ondelete="CASCADE"), nullable=False)
    # 私聊主动时的接收方用户；群聊为 NULL
    recipient_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    # 触发类型：time_elapsed（沉默）/ user_replied_reset / group_silence / group_round / world_event / manual
    trigger_type: Mapped[str] = mapped_column(String(50), nullable=False, default="time_elapsed")
    # 人话可读的触发原因，如「已沉默 26 小时，进入 6h 退避档」
    trigger_reason: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    # 评分（私聊主动）：score = intimacy*0.3+topic*0.2+silent*0.2+motive*0.2+rand*0.1-打扰-冷却-未回复
    score: Mapped[Optional[float]] = mapped_column(DECIMAL(6, 3), nullable=True)
    # 决策结果：send（发了）/ pass（本次不发，如评分低、[PASS]、审核未过、被静音）
    decided_action: Mapped[str] = mapped_column(String(20), nullable=False, default="pass")
    is_proactive: Mapped[bool] = mapped_column(Boolean, default=True)
    # 生成成功后对应落库的消息 id
    message_id: Mapped[Optional[int]] = mapped_column(nullable=True)
    model: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    # 审核：pending（未审）/ passed（放行）/ rejected（拦截）
    review_status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    review_reason: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    # 群聊时为发言角色的 prompt；私聊主动时冗余存一句话摘要
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
