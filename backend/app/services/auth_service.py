from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User
from app.utils.security import hash_password, verify_password, create_access_token, create_refresh_token


class AuthService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def register(self, username: str, password: str, nickname: str | None = None) -> User:
        existing = await self.db.execute(select(User).where(User.username == username))
        if existing.scalar_one_or_none():
            raise ValueError("用户名已存在")
        user = User(username=username, password_hash=hash_password(password), nickname=nickname or username)
        self.db.add(user)
        try:
            await self.db.commit()
        except IntegrityError:
            # 【修复 2026-10-03】并发注册同名时，前面的 SELECT 都查不到，靠唯一约束兜底；
            # 原实现不捕获会直接 500，这里转成与「已存在」一致的友好错误。
            await self.db.rollback()
            raise ValueError("用户名已存在")
        await self.db.refresh(user)
        return user

    async def login(self, username: str, password: str) -> dict:
        result = await self.db.execute(select(User).where(User.username == username))
        user = result.scalar_one_or_none()
        if not user or not verify_password(password, user.password_hash):
            raise ValueError("用户名或密码错误")
        if user.is_banned:
            raise ValueError("账号已被封禁，请联系管理员")
        return self._issue_tokens(user.id, user.role)

    @staticmethod
    def _issue_tokens(user_id: int, role: str = "user") -> dict:
        return {
            "access_token": create_access_token(user_id),
            "refresh_token": create_refresh_token(user_id),
            "token_type": "bearer",
            "role": role,
        }
