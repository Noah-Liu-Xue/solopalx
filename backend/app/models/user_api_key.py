from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, DateTime, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class UserApiKey(Base):
    """BYOK：用户自带 API Key（AES-256-GCM 加密存储，每个用户一行）。"""

    __tablename__ = "user_api_keys"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    # 服务商：deepseek / glm
    provider: Mapped[str] = mapped_column(String(20), default="deepseek", nullable=False)
    # AES-256-GCM 密文（base64），绝不存明文
    key_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    # 只存后四位用于展示（如 "sk-...abc1"）
    key_hint: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )
