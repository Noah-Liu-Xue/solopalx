from datetime import datetime
from typing import Optional

from sqlalchemy import String, Text, DateTime, ForeignKey, Index, JSON, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class AdminAuditLog(Base):
    """管理员操作审计日志：谁、什么时间、对谁做了什么。"""

    __tablename__ = "admin_audit_logs"
    __table_args__ = (
        Index("idx_audit_admin", "admin_id", "created_at"),
        Index("idx_audit_target", "target_type", "target_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    admin_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    admin_username: Mapped[str] = mapped_column(String(50), nullable=False)
    action: Mapped[str] = mapped_column(String(50), nullable=False)  # login/view_user/ban/unban/delete_user/change_role/view_stats
    target_type: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)  # user/character/conversation/message
    target_id: Mapped[Optional[int]] = mapped_column(nullable=True)
    detail: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    ip: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
