from datetime import datetime
from typing import Optional

from sqlalchemy import String, Text, Integer, DateTime, ForeignKey, Enum, JSON, DECIMAL, func, Index
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class DelegationTask(Base):
    """「去群里问」委派任务：用户私聊提议 → 角色自主决策 → 执行/协商/拒绝。

    不是机械执行：角色要先判断内容/社交/人设/系统四层合理性，再决定去不去。
    状态机：
        pending -> evaluating -> accepted / modified -> running -> done
                            -> clarified（等用户补充）-> pending -> evaluating
                            -> deferred（排期到 scheduled_at）-> evaluating
                            -> refused / counter_offer（终结）
    """

    __tablename__ = "delegation_tasks"
    __table_args__ = (
        Index("idx_delegation_user", "user_id", "created_at"),
        Index("idx_delegation_char", "character_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    character_id: Mapped[int] = mapped_column(ForeignKey("characters.id", ondelete="CASCADE"), nullable=False)
    # 私聊房间（用户在哪提出提议）；群房间（要去问的目标群，评估时解析）
    private_room_id: Mapped[int] = mapped_column(ForeignKey("chat_rooms.id", ondelete="CASCADE"), nullable=False)
    group_room_id: Mapped[Optional[int]] = mapped_column(ForeignKey("chat_rooms.id", ondelete="SET NULL"), nullable=True)
    original_request: Mapped[str] = mapped_column(Text, nullable=False)
    intent_type: Mapped[str] = mapped_column(String(32), default="ask_group", nullable=False)

    # ---- 决策字段 ----
    decision_status: Mapped[str] = mapped_column(
        Enum(
            "pending", "evaluating",
            "accepted", "modified", "clarified", "deferred", "refused", "counter_offer",
            "running", "collecting", "done", "cancelled",
            name="delegation_status",
        ),
        default="pending", nullable=False,
    )
    decision_reason: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    decision_confidence: Mapped[Optional[float]] = mapped_column(DECIMAL(4, 2), nullable=True)
    modified_question: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    scheduled_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    refusal_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    alternative: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # 决策时的角色参数快照（autonomy_level/compliance/social_awareness/courage/intimacy/...）
    autonomy_snapshot: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    # 延后重试计数：deferred 最多 2 次，之后转 refused，避免无限排期
    defer_count: Mapped[int] = mapped_column(Integer, default=0)
    evaluated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    # 群内发言落库消息 id / 私聊回复落库消息 id
    group_message_id: Mapped[Optional[int]] = mapped_column(nullable=True)
    reply_message_id: Mapped[Optional[int]] = mapped_column(nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )
