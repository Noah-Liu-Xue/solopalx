from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.config import settings

engine = create_async_engine(
    settings.database_url,
    pool_size=20,
    max_overflow=10,
    pool_recycle=3600,
    # 把每个连接的会话时区显式钉成 UTC。
    # 项目铁律：所有 DATETIME 一律存 naive UTC（`utc_now()`）。线上 MySQL 的 system 时区
    # 目前恰好是 UTC，但这是「环境巧合」——凡是用 `server_default=func.now()` 落库的列
    # （如 delay_tasks.created_at / chat_messages 的部分写入路径）取的是**会话时区**，
    # 一旦换服务器或改了 MySQL 时区，就会和 Python 写入的 naive UTC 在**同一张表里**错位 8 小时
    # （表现为「AI 以为几小时没聊天，其实刚聊完」）。显式 SET 一次即可让两条写入路径口径恒定一致。
    connect_args={"init_command": "SET time_zone='+00:00'"},
)
async_session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


async def get_db() -> AsyncSession:  # type: ignore[misc]
    async with async_session() as session:
        yield session
