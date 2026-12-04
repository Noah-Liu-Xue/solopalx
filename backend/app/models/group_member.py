from datetime import datetime

from sqlalchemy import ForeignKey, DateTime, Enum, func, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class GroupMember(Base):
    __tablename__ = "group_members"
    __table_args__ = (UniqueConstraint("room_id", "user_id"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("chat_rooms.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role: Mapped[str] = mapped_column(
        Enum("owner", "admin", "member", name="member_role"), default="member", nullable=False
    )
    joined_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
