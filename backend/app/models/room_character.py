from sqlalchemy import ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class RoomCharacter(Base):
    """群聊房间与 AI 角色的多对多关系：一个群可拉入多个已创建的角色。"""

    __tablename__ = "room_characters"
    __table_args__ = (UniqueConstraint("room_id", "character_id", name="uq_room_character"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("chat_rooms.id", ondelete="CASCADE"), nullable=False)
    character_id: Mapped[int] = mapped_column(ForeignKey("characters.id", ondelete="CASCADE"), nullable=False)
