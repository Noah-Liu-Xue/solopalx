import io
import secrets
import time
from pathlib import Path

from app.config import settings

# 注册 HEIF/HEIC 解码支持（iPhone 照片默认格式）。服务器已装 pillow-heif，
# 注册后 Pillow 的 Image.open 可直接解码 .heic/.heif 并转 JPEG，
# 否则前端 <img> 无法渲染 .heic，导致「头像/背景图/聊天图上传后不显示」。
# 注册失败（未装 pillow-heif）时降级：HEIC 保持原样上传，不影响其它格式。
try:
    import pillow_heif  # type: ignore

    pillow_heif.register_heif_opener()
    _HEIF_OK = True
except Exception:  # pragma: no cover
    _HEIF_OK = False

ALLOWED_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".heic", ".heif"}
MAX_FILE_SIZE = 10 * 1024 * 1024  # 10MB

# 语音消息音频：WebView MediaRecorder 输出 webm/opus，兼容常见格式（供 STT 转码）
AUDIO_ALLOWED_EXTENSIONS = {".webm", ".ogg", ".opus", ".mp3", ".m4a", ".aac", ".wav", ".mp4"}
MAX_AUDIO_SIZE = 15 * 1024 * 1024  # 15MB（语音消息可能较长）

# 服务端压缩参数：背景图/头像按最长边缩放，导出 JPEG，显著减小体积、加快加载
_MAX_EDGE = 1080
# 头像在列表/图标里最多显示 104px，压到 512px 足够清晰、体积小一个量级，列表加载明显更快
_AVATAR_EDGE = 512
_JPEG_QUALITY = 82
# 需要压缩的目录（图片用于展示，客户端已做预压缩，服务端兜底再压一次，覆盖历史大图场景）
# chat 加入：聊天图片是加载频率最高的图片，客户端压缩失败/超大图/HEIC 兜底转出的图都需服务端兜底压到 1080px
_COMPRESS_SUBFOLDERS = {"backgrounds", "avatars", "chat"}

# 各格式的真实文件头（magic bytes），用于校验「后缀与实际内容一致」，防止伪造图片上传恶意文件
_MAGIC_SIGNATURES: dict[str, tuple[tuple[int, ...], ...]] = {
    ".png": ((0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A),),
    ".jpg": ((0xFF, 0xD8, 0xFF),),
    ".jpeg": ((0xFF, 0xD8, 0xFF),),
    ".gif": ((0x47, 0x49, 0x46, 0x38),),
    ".webp": ((0x52, 0x49, 0x46, 0x46),),  # RIFF，随后 8 字节处应为 WEBP，下面单独校验
    ".heic": None,   # HEIF/HEIC：ISO BMFF 容器，前 4 字节为 box size、随后为 ftyp，见 _match_magic 单独校验
    ".heif": None,
}


def _match_magic(content: bytes, suffix: str) -> bool:
    """校验文件头是否与声明后缀匹配。webp/heic 额外校验容器内标记。"""
    if suffix in (".heic", ".heif"):
        # HEIF/HEIC（ISO BMFF）：字节 4-8 应为 'ftyp' 品牌 box
        return len(content) >= 12 and content[4:8] == b"ftyp"
    sigs = _MAGIC_SIGNATURES.get(suffix)
    if not sigs:
        return False
    if not any(content.startswith(bytes(s)) for s in sigs):
        return False
    if suffix == ".webp":
        # RIFF .... WEBP：前 4 字节 RIFF，8-11 字节应为 WEBP
        if len(content) < 12 or content[8:12] != b"WEBP":
            return False
    return True


def _compress_image(content: bytes, suffix: str, max_edge: int = _MAX_EDGE) -> tuple[bytes, str]:
    """用 Pillow 把图片压缩到最长边 _MAX_EDGE、导出 JPEG。返回 (新内容, 新后缀)。

    - HEIC/HEIF：已注册 pillow-heif 时解码并转 JPEG；未注册时保持原样。
    - 动图（gif）跳过，避免丢帧。
    - 压缩失败（解码失败/无 Pillow）时返回原图与原后缀，绝不因压缩阻断上传。
    - 压缩后反而更大（极小图）时保留原图。
    """
    if suffix == ".gif":
        return content, suffix
    if suffix in (".heic", ".heif") and not _HEIF_OK:
        # 无 HEIF 解码器：保持原样（前端无法渲染，但至少不阻断上传）
        return content, suffix
    try:
        from PIL import Image  # 惰性导入，避免无 Pillow 环境启动即崩
    except Exception:
        return content, suffix
    try:
        img = Image.open(io.BytesIO(content))
        img.load()
        # 透明图（png/webp）铺白底，避免转 JPEG 后变黑
        if img.mode in ("RGBA", "LA", "P"):
            rgba = img.convert("RGBA")
            bg = Image.new("RGB", rgba.size, (255, 255, 255))
            bg.paste(rgba, mask=rgba.split()[-1])
            img = bg
        else:
            img = img.convert("RGB")
        w, h = img.size
        longest = max(w, h)
        if longest > max_edge:
            ratio = max_edge / longest
            img = img.resize((max(1, int(w * ratio)), max(1, int(h * ratio))), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=_JPEG_QUALITY, optimize=True)
        out = buf.getvalue()
        # 压缩后更小才采用，否则保留原图与原后缀
        return (out, ".jpg") if len(out) < len(content) else (content, suffix)
    except Exception:
        return content, suffix


def save_upload(file_content: bytes, original_filename: str, subfolder: str) -> str:
    if not file_content:
        raise ValueError("上传内容为空")
    suffix = Path(original_filename).suffix.lower() if "." in original_filename else ""
    if suffix not in ALLOWED_EXTENSIONS:
        raise ValueError("仅支持 png/jpg/jpeg/gif/webp/heic 格式的图片")
    if len(file_content) > MAX_FILE_SIZE:
        raise ValueError("图片大小不能超过 10MB")
    # 内容校验：后缀与真实文件头必须一致，防止把非图片文件伪装成图片上传
    if not _match_magic(file_content, suffix):
        raise ValueError("文件内容与图片格式不符，已拒绝上传")

    upload_dir = Path(settings.upload_dir) / subfolder
    upload_dir.mkdir(parents=True, exist_ok=True)

    # 服务端兜底压缩：头像压到 512px、背景图压到 1080px，加速前端加载
    if subfolder in _COMPRESS_SUBFOLDERS:
        edge = _AVATAR_EDGE if subfolder == "avatars" else _MAX_EDGE
        file_content, suffix = _compress_image(file_content, suffix, edge)

    # 文件名 = 毫秒时间戳 + 随机后缀：仅用毫秒时间戳时，同毫秒并发上传会互相覆盖
    # （跨用户头像串号）。加随机串保证唯一。
    new_name = f"{subfolder[:-1]}_{int(time.time() * 1000)}_{secrets.token_hex(4)}{suffix}"
    dest = upload_dir / new_name
    dest.write_bytes(file_content)
    return new_name


def save_audio(file_content: bytes, original_filename: str) -> str:
    """保存语音消息音频到 uploads/voice/，返回文件名（含扩展名）。

    音频不做图片压缩 / magic 校验，只做后缀与大小校验；后续 STT 统一由
    speech_service 转码成 16k 单声道 wav 再识别，故这里对编码不挑剔。"""
    if not file_content:
        raise ValueError("上传内容为空")
    suffix = Path(original_filename).suffix.lower() if "." in original_filename else ""
    if suffix not in AUDIO_ALLOWED_EXTENSIONS:
        raise ValueError("仅支持 webm/ogg/mp3/m4a/wav 等音频格式")
    if len(file_content) > MAX_AUDIO_SIZE:
        raise ValueError("音频大小不能超过 15MB")

    upload_dir = Path(settings.upload_dir) / "voice"
    upload_dir.mkdir(parents=True, exist_ok=True)
    new_name = f"voice_{int(time.time() * 1000)}_{secrets.token_hex(4)}{suffix}"
    (upload_dir / new_name).write_bytes(file_content)
    return new_name
