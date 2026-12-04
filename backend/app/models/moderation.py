"""合规审核相关数据模型：审核日志、违规记录、投诉申诉。

- moderation_logs：双向内容审核日志（input/output），保留不少于 6 个月
- violation_records：每用户违规累计（用于阈值封禁）
- complaints：用户投诉与申诉
"""
from datetime import datetime
from typing import Optional

from sqlalchemy import String, Text, Integer, Boolean, DateTime, Index, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class ModerationLog(Base):
    """内容审核日志：记录每一次输入/输出审核的判定结果。留存 ≥ 6 个月。"""
    __tablename__ = "moderation_logs"
    __table_args__ = (
        Index("idx_modlog_user_created", "user_id", "created_at"),
        Index("idx_modlog_direction", "direction", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False)
    direction: Mapped[str] = mapped_column(String(10), nullable=False)  # input / output
    content: Mapped[str] = mapped_column(Text, nullable=False)
    violation_type: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    action_taken: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)  # pass / block / warn
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class ViolationRecord(Base):
    """用户违规累计：按 user_id 一行，累计违规次数 + 封禁状态。"""
    __tablename__ = "violation_records"
    __table_args__ = (
        Index("idx_violation_user", "user_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, unique=True)
    total_violations: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_violation_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    is_banned: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, server_default="0")
    banned_until: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class Complaint(Base):
    """用户投诉与申诉：类型（ai_content / account / privacy / other）+ 状态流转。"""
    __tablename__ = "complaints"
    __table_args__ = (
        Index("idx_complaint_user", "user_id", "created_at"),
        Index("idx_complaint_status", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False)
    type: Mapped[str] = mapped_column(String(30), nullable=False)  # ai_content / account / privacy / other
    description: Mapped[str] = mapped_column(Text, nullable=False)
    # pending / processing / resolved / rejected
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False, server_default="pending")
    admin_reply: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
