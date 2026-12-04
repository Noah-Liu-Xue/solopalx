from datetime import datetime, date
from typing import Optional

from sqlalchemy import String, Text, Date, DateTime, Boolean, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    nickname: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    birthday: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    city: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    personality: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    personality_desc: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    background_story: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    background_image: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    avatar_url: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    # 角色：user（普通用户）/ admin（管理员）。管理员可查看并管理全站数据。
    role: Mapped[str] = mapped_column(String(16), default="user", nullable=False, server_default="user")
    # 封禁标记：管理员封禁后该用户无法登录/使用（软禁用，不删数据）
    is_banned: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, server_default="0")
    # ---- 合规：实名认证 ----
    # 手机号（预留字段，当前未接短信服务商，暂不强制验证）
    phone_number: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    # 邮箱：邮箱验证码（找回密码 / 验证码登录 / 绑定邮箱）的凭据。
    # 唯一索引 uk_users_email 由 migrate.py 幂等创建（MySQL 唯一索引对 NULL 不生效，老用户未绑定时互不冲突）。
    email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, unique=True)
    # 是否完成实名认证（预留，当前默认 False 且不拦截聊天）
    is_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )
