"""管理员账号初始化：系统启动时确保默认管理员存在。

管理员账号不通过公开注册入口创建，由本模块在启动时写入（幂等）：
- 用户名 / 密码从环境变量 ADMIN_USERNAME / ADMIN_PASSWORD 读取；
- 默认用户名 admin，密码需在 .env 配置（强密码），未配置则跳过并告警；
- 密码用 bcrypt 哈希存储，绝不落明文。
"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.user import User
from app.utils.logger import get_logger
from app.utils.security import hash_password, verify_password

logger = get_logger("admin_init")

# 默认管理员账号（密码通过 .env 的 ADMIN_PASSWORD 注入，代码不内置明文密码）
DEFAULT_ADMIN_USERNAME = "admin"


async def ensure_admin(db: AsyncSession) -> None:
    """确保管理员账号存在且密码与 .env 一致（幂等）。密码来自 ADMIN_PASSWORD 环境变量。"""
    password = getattr(settings, "admin_password", "") or ""
    username = getattr(settings, "admin_username", "") or DEFAULT_ADMIN_USERNAME

    if not password:
        logger.warning(
            "未在 .env 配置 ADMIN_PASSWORD，跳过管理员初始化；"
            "请配置强密码后重启以创建管理员账号 %s。", username,
        )
        return

    existing = (
        await db.execute(select(User).where(User.username == username))
    ).scalar_one_or_none()

    if existing is not None:
        changed = False
        if existing.role != "admin":
            existing.role = "admin"
            changed = True
        # 密码与 .env 不一致时（例如账号早期用旧密码创建）强制对齐，防止弱密码残留
        if not verify_password(password, existing.password_hash):
            existing.password_hash = hash_password(password)
            changed = True
        if existing.is_banned:
            existing.is_banned = False
            changed = True
        if changed:
            await db.commit()
            logger.info("管理员账号 %s 已对齐（角色/密码/封禁状态）", username)
        return

    admin = User(
        username=username,
        password_hash=hash_password(password),
        nickname=username,
        role="admin",
    )
    db.add(admin)
    await db.commit()
    logger.info("管理员账号 %s 已初始化（密码已哈希存储）", username)
