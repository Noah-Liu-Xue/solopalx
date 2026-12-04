"""AES-256-GCM 对称加密工具（用于 BYOK 模式下加密用户自带 API Key）。

- 密钥来自环境变量 ENCRYPTION_KEY，绝不与密文同存（密文在数据库，密钥在服务器环境）。
- 每次加密使用随机 12 字节 nonce，密文 = base64(nonce + ciphertext + tag)。
- 密钥需为 32 字节（可用 `python -c "import secrets;print(secrets.token_urlsafe(32))"` 生成，
  再 base64 解码为 32 字节；工具会自动兼容 hex/base64/明文三种输入）。
"""
import base64
import binascii
import hashlib
import secrets

from app.config import settings
from app.utils.logger import get_logger

logger = get_logger("crypto")

_NONCE_LEN = 12
_TAG_LEN = 16
_KEY_LEN = 32

try:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    _HAS_CRYPTO = True
except ImportError:  # pragma: no cover - 依赖缺失时优雅降级
    AESGCM = None
    _HAS_CRYPTO = False


def _derive_key(raw: str) -> bytes:
    """把任意形式的 ENCRYPTION_KEY 规整为 32 字节 AES 密钥。

    兼容三种输入：base64 字符串、hex 字符串、普通明文（统一用 SHA-256 派生为 32 字节）。
    """
    if not raw:
        raise RuntimeError("未配置 ENCRYPTION_KEY，无法加密 API Key")
    raw = raw.strip()
    # 1) base64 解码（若结果恰好 32 字节则直接使用）
    try:
        decoded = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
        if len(decoded) == _KEY_LEN:
            return decoded
    except (binascii.Error, ValueError):
        pass
    # 2) hex 解码
    try:
        decoded = bytes.fromhex(raw)
        if len(decoded) == _KEY_LEN:
            return decoded
    except ValueError:
        pass
    # 3) 回退：用 SHA-256 把任意明文派生为 32 字节
    return hashlib.sha256(raw.encode("utf-8")).digest()


_key_cache: bytes | None = None


def _get_key() -> bytes:
    global _key_cache
    if _key_cache is None:
        _key_cache = _derive_key(settings.encryption_key)
    return _key_cache


def encrypt(plaintext: str) -> str:
    """加密明文，返回 base64(nonce + ciphertext + tag)。"""
    if not _HAS_CRYPTO:
        raise RuntimeError("缺少 cryptography 依赖，无法加密")
    key = _get_key()
    nonce = secrets.token_bytes(_NONCE_LEN)
    ct = AESGCM(key).encrypt(nonce, plaintext.encode("utf-8"), None)
    return base64.urlsafe_b64encode(nonce + ct).decode("ascii")


def decrypt(token: str) -> str:
    """解密 base64(nonce + ciphertext + tag)，返回明文。失败抛 ValueError。"""
    if not _HAS_CRYPTO:
        raise RuntimeError("缺少 cryptography 依赖，无法解密")
    key = _get_key()
    try:
        raw = base64.urlsafe_b64decode(token.encode("ascii"))
    except (binascii.Error, ValueError) as e:
        raise ValueError("密文格式错误") from e
    if len(raw) <= _NONCE_LEN + _TAG_LEN:
        raise ValueError("密文长度不足")
    nonce, ct = raw[:_NONCE_LEN], raw[_NONCE_LEN:]
    try:
        return AESGCM(key).decrypt(nonce, ct, None).decode("utf-8")
    except Exception as e:  # InvalidTag 等
        raise ValueError("解密失败（密钥不匹配或数据损坏）") from e
