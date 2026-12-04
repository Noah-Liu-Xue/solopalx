"""BYOK 用户自带 API Key 的服务：验证、加密存储、查询、解密、删除。

安全要点：
- 完整 Key 只在内存中短暂存在，绝不写日志、绝不回传前端。
- 验证用最小请求（max_tokens=1），失败分类为明确错误码。
- 加密用 app.utils.crypto 的 AES-256-GCM，密钥来自 ENCRYPTION_KEY。
"""
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.user_api_key import UserApiKey
from app.services.deepseek_client import DeepSeekClient
from app.utils.crypto import decrypt, encrypt
from app.utils.logger import get_logger

logger = get_logger("api_key_service")

# 支持的 provider 及其 API endpoint / 模型
PROVIDERS = {
    "deepseek": {
        "url": settings.deepseek_url,
        "model": settings.deepseek_model,
        "label": "DeepSeek",
        "apply_url": "https://platform.deepseek.com/",
    },
    "glm": {
        "url": "https://open.bigmodel.cn/api/paas/v4/chat/completions",
        "model": "glm-4-flash",
        "label": "智谱 GLM",
        "apply_url": "https://open.bigmodel.cn/",
    },
}


def _format_hint(api_key: str) -> str:
    """只保留后四位，前缀脱敏为 sk-...xxxx。"""
    tail = api_key[-4:] if len(api_key) >= 4 else api_key
    return f"sk-...{tail}"


def _error_code(exc: Exception) -> tuple[str, str]:
    """把 httpx 异常归类为明确错误码与用户可读提示。"""
    import httpx

    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        try:
            detail = exc.response.json()
        except Exception:
            detail = {}
        msg = ""
        if isinstance(detail, dict):
            err = detail.get("error") or {}
            if isinstance(err, dict):
                msg = str(err.get("message") or err.get("code") or "")
        if status == 401:
            return "KEY_INVALID", "Key 无效或已过期，请检查是否完整复制"
        if status == 403:
            return "KEY_FORBIDDEN", "Key 无权限访问，请检查服务商控制台"
        if status == 402:
            return "BALANCE_INSUFFICIENT", "账户余额不足，请先充值"
        if status == 429:
            return "RATE_LIMITED", "请求过于频繁或超出限额，请稍后再试"
        return "PROVIDER_ERROR", f"服务商返回错误（{status}）{msg}"[:200]
    if isinstance(exc, httpx.TimeoutException):
        return "NETWORK_TIMEOUT", "验证请求超时，请检查网络后重试"
    if isinstance(exc, httpx.ConnectError):
        return "NETWORK_ERROR", "无法连接服务商，请检查网络"
    return "VERIFY_FAILED", "验证失败，请检查 Key 是否完整"


def _validate_format(api_key: str) -> None:
    """校验 Key 格式，非法时抛 ValueError。"""
    if not api_key or not api_key.strip():
        raise ValueError("Key 不能为空")
    key = api_key.strip()
    if len(key) < 8:
        raise ValueError("Key 格式错误：过短，请确认已完整复制")
    if "\n" in key or " " in key or "\r" in key:
        raise ValueError("Key 格式错误：包含空格或换行，请重新复制")
    return None


async def verify_key(api_key: str, provider: str = "deepseek") -> None:
    """用最小请求验证 Key 有效性，失败抛 ValueError（带用户可读原因）。"""
    _validate_format(api_key)
    if provider not in PROVIDERS:
        raise ValueError("不支持的服务商")
    cfg = PROVIDERS[provider]
    client = DeepSeekClient(api_key=api_key.strip(), url=cfg["url"], model=cfg["model"])
    try:
        await client.call(
            [{"role": "user", "content": "ping"}],
            max_tokens=1,
            temperature=0.0,
        )
    except Exception as e:
        # 不打印 Key，只打印错误类型与脱敏信息
        logger.warning("[api-key] 验证失败 provider=%s err=%s", provider, type(e).__name__)
        code, msg = _error_code(e)
        raise ValueError(f"[{code}] {msg}") from e


class ApiKeyService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get(self, user_id: int) -> UserApiKey | None:
        result = await self.db.execute(
            select(UserApiKey).where(UserApiKey.user_id == user_id)
        )
        return result.scalar_one_or_none()

    async def save(self, user_id: int, api_key: str, provider: str = "deepseek") -> dict:
        """验证并保存 Key。验证通过后加密存储，返回状态摘要。"""
        key = api_key.strip()
        await verify_key(key, provider)
        encrypted = encrypt(key)
        hint = _format_hint(key)
        existing = await self.get(user_id)
        if existing:
            existing.provider = provider
            existing.key_encrypted = encrypted
            existing.key_hint = hint
            existing.is_active = True
        else:
            self.db.add(UserApiKey(
                user_id=user_id,
                provider=provider,
                key_encrypted=encrypted,
                key_hint=hint,
                is_active=True,
            ))
        await self.db.commit()
        logger.info("[api-key] 已保存 user=%s provider=%s hint=%s", user_id, provider, hint)
        return {"provider": provider, "keyHint": hint, "isActive": True}

    async def status(self, user_id: int) -> dict:
        """查询 Key 状态（绝不返回完整 Key）。"""
        row = await self.get(user_id)
        if not row or not row.key_hint:
            return {"provider": None, "keyHint": None, "isActive": False}
        return {"provider": row.provider, "keyHint": row.key_hint, "isActive": bool(row.is_active)}

    async def delete(self, user_id: int) -> bool:
        """删除（物理删除）用户 Key。返回是否确有删除。"""
        row = await self.get(user_id)
        if not row:
            return False
        await self.db.delete(row)
        await self.db.commit()
        logger.info("[api-key] 已删除 user=%s", user_id)
        return True

    async def get_plain_key(self, user_id: int) -> str | None:
        """解密得到用户真实 Key（仅供聊天调用使用，内存短暂存在，不落日志）。"""
        row = await self.get(user_id)
        if not row or not row.is_active:
            return None
        try:
            return decrypt(row.key_encrypted)
        except Exception as e:
            logger.warning("[api-key] 解密失败 user=%s err=%s", user_id, type(e).__name__)
            return None

    async def get_client_for(self, user_id: int) -> tuple[DeepSeekClient | None, dict]:
        """返回 (客户端, status)。未配置或解密失败返回 (None, status)。"""
        row = await self.get(user_id)
        if not row or not row.is_active:
            return None, {"provider": None, "keyHint": None, "isActive": False}
        plain = None
        try:
            plain = decrypt(row.key_encrypted)
        except Exception as e:
            logger.warning("[api-key] 解密失败 user=%s err=%s", user_id, type(e).__name__)
        if not plain:
            return None, {"provider": row.provider, "keyHint": row.key_hint, "isActive": False}
        cfg = PROVIDERS.get(row.provider, PROVIDERS["deepseek"])
        client = DeepSeekClient(api_key=plain, url=cfg["url"], model=cfg["model"])
        return client, {"provider": row.provider, "keyHint": row.key_hint, "isActive": True}


async def resolve_client(db: AsyncSession, user_id: int | None) -> DeepSeekClient | None:
    """后台任务通用：按 user_id 取用户自带 Key，未配置返回 None（由调用方跳过）。

    每个用户 Key 独立，不兜底平台 Key：未配 Key 的后台任务（主动关怀 / 委派 /
    摘要 / 分层记忆等）直接跳过，主聊天由 WS 层 close 4002 提示用户去设置。
    """
    if user_id:
        try:
            client, _ = await ApiKeyService(db).get_client_for(user_id)
            if client is not None:
                return client
        except Exception as e:
            logger.warning("[api-key] resolve_client(%s) 解析失败：%s", user_id, type(e).__name__)
    return None


async def resolve_room_client(db: AsyncSession, room_id: int) -> DeepSeekClient | None:
    """后台任务通用：按房间 owner 取用户自带 Key，未配置返回 None（由调用方跳过）。"""
    from app.models.chat_room import ChatRoom

    try:
        room = (await db.execute(select(ChatRoom).where(ChatRoom.id == room_id))).scalar_one_or_none()
        if room and room.owner_id:
            return await resolve_client(db, room.owner_id)
    except Exception as e:
        logger.warning("[api-key] resolve_room_client(%s) 解析失败：%s", room_id, type(e).__name__)
    return None
