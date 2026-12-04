"""语音服务：本地 STT（Vosk）+ 在线 TTS（Edge TTS），均无需 API Key，低耦合封装。

- transcribe(audio_rel_path)：ffmpeg 转 16k 单声道 wav → Vosk 识别中文，返回转录文本。
  纯 CPU 密集，调用方用 asyncio.to_thread 包裹，避免阻塞事件循环。
- synthesize(text)：edge-tts 合成 mp3 到 uploads/voice/，返回 (相对路径, 时长秒)。
  异步网络调用，调用方直接 await。

两个函数内部对依赖（vosk / edge_tts / ffmpeg）均做惰性 import + 异常兜底，
依赖缺失时返回空结果而非抛异常，保证语音功能不阻断正常文字聊天主链路。
"""
import asyncio
import json
import logging
import os
import re
import secrets
import shutil
import subprocess
import time
from pathlib import Path

from app.config import settings

logger = logging.getLogger(__name__)

# ---- 内置音色（Edge TTS 中文音色）----
# 与前端 CharacterEditView 的音色选择保持一致；不在白名单一律回退默认，
# 避免脏数据/误传导致 edge-tts 合成失败（失败会静默丢语音）。
DEFAULT_VOICE = "zh-CN-XiaoxiaoNeural"  # 晓晓：温柔女声，默认贴合陪聊角色
VOICE_PRESETS = {
    "zh-CN-XiaoxiaoNeural",            # 晓晓 · 温柔女声
    "zh-CN-XiaoyiNeural",              # 晓伊 · 活泼女声
    "zh-CN-liaoning-XiaobeiNeural",    # 晓北 · 东北女声
    "zh-CN-shaanxi-XiaoniNeural",      # 晓妮 · 陕西女声
    "zh-CN-YunxiNeural",               # 云希 · 清朗男声
    "zh-CN-YunjianNeural",             # 云健 · 沉稳男声
    "zh-CN-YunyangNeural",             # 云扬 · 正派男声
    "zh-CN-YunxiaNeural",              # 云夏 · 少年音
}

# 括号/星号包裹的旁白（动作、神态描写）不朗读，例如「（轻轻亲了亲你的嘴）」「*歪头*」
_STAGE_DIRECTION_RE = re.compile(
    r"[（(【\[]\s*[^）)】\]]{0,120}\s*[）)】\]]"   # 中英文圆括号 / 方括号
    r"|[*＊][^*＊]{0,120}[*＊]"                    # 星号包裹的动作
)


def strip_stage_directions(text: str) -> str:
    """去掉括号/星号包裹的旁白（动作、神态），TTS 只朗读对白本身。

    若整段都是旁白（剥完为空）则退回原文，避免合成出一段空气；
    正常的对白文本原样返回（不改写、不截断）。"""
    if not text or not text.strip():
        return ""
    cleaned = _STAGE_DIRECTION_RE.sub("", text)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"\n{2,}", "\n", cleaned).strip()
    return cleaned or text.strip()


# Vosk 中文小模型目录（服务器部署时下载到 backend/models/ 下，可用环境变量覆盖）
_VOSK_MODEL_DIR = os.environ.get(
    "VOSK_MODEL_DIR",
    str(Path(settings.upload_dir).parent / "models" / "vosk-model-small-cn-0.22"),
)

_model = None


def _get_model():
    """懒加载 Vosk 模型（启动不加载，首次识别才加载，避免拖慢启动/占内存）。"""
    global _model
    if _model is None:
        from vosk import Model  # 惰性导入：未装 vosk 时不影响其它功能

        if not Path(_VOSK_MODEL_DIR).exists():
            raise RuntimeError("Vosk 模型缺失：" + _VOSK_MODEL_DIR)
        _model = Model(_VOSK_MODEL_DIR)
    return _model


def _to_wav(src: str) -> bytes:
    """ffmpeg 把任意音频转 16k 单声道 16bit PCM WAV，返回 wav 字节（Vosk 要求的输入格式）。"""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("服务器未安装 ffmpeg")
    proc = subprocess.run(
        [ffmpeg, "-y", "-i", src, "-ar", "16000", "-ac", "1", "-f", "wav", "pipe:1"],
        capture_output=True, timeout=120,
    )
    if proc.returncode != 0:
        raise RuntimeError("音频转码失败：" + proc.stderr.decode("utf-8", "ignore")[:200])
    return proc.stdout


def transcribe(audio_rel_path: str) -> str:
    """语音识别：返回中文转录文本；失败返回空串（调用方据空串做「语音未识别」兜底）。"""
    try:
        from vosk import KaldiRecognizer

        src = str(Path(settings.upload_dir) / audio_rel_path)
        wav = _to_wav(src)
        rec = KaldiRecognizer(_get_model(), 16000)
        rec.AcceptWaveform(wav)
        data = json.loads(rec.FinalResult())
        return (data.get("text") or "").strip()
    except Exception as e:  # noqa: BLE001
        logger.warning("语音识别失败：%s: %s", type(e).__name__, e)
        return ""


async def synthesize(text: str, voice: str = DEFAULT_VOICE) -> tuple[str, float]:
    """TTS 合成：返回 (相对路径, 时长秒)。失败返回 ("", 0.0)。

    voice 为音色（角色可在编辑页选，见 VOICE_PRESETS）；非法值回退默认晓晓。
    朗读前会剥离括号/星号旁白（如「（轻轻亲了亲你的嘴）」），只读对白。"""
    spoken = strip_stage_directions(text)
    if not spoken:
        return "", 0.0
    if voice not in VOICE_PRESETS:
        voice = DEFAULT_VOICE
    try:
        import edge_tts  # 惰性导入

        upload_dir = Path(settings.upload_dir) / "voice"
        upload_dir.mkdir(parents=True, exist_ok=True)
        name = f"voice_{int(time.time() * 1000)}_{secrets.token_hex(4)}.mp3"
        dest = upload_dir / name
        communicate = edge_tts.Communicate(spoken, voice=voice, rate="+0%", volume="+0%")
        await communicate.save(str(dest))
        duration = _probe_duration(str(dest))
        return f"voice/{name}", duration
    except Exception as e:  # noqa: BLE001
        logger.warning("语音合成失败：%s: %s", type(e).__name__, e)
        return "", 0.0


def _probe_duration(path: str) -> float:
    """用 ffprobe 读取音频时长（秒）。失败返回 0。"""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return 0.0
    try:
        proc = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
            capture_output=True, timeout=30,
        )
        if proc.returncode == 0:
            return float(proc.stdout.decode("utf-8", "ignore").strip() or 0)
    except Exception:  # noqa: BLE001
        pass
    return 0.0
