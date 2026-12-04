# -*- coding: utf-8 -*-
"""可插拔的语义向量模块：远程 embedding 优先、本地哈希向量兜底。

背景：私聊召回跨会话记忆时，需要在「线上未配置任何 embedding 服务」的前提下也能
正常工作，因此把「语义相似度」做成可插拔能力：

1. 远程优先（OpenAI 兼容 /embeddings），环境变量：
   - MEMORY_EMBED_API_KEY   默认空 → 空则直接判定远程不可用，不发任何 HTTP；
   - MEMORY_EMBED_BASE_URL  默认 https://api.siliconflow.cn/v1；
   - MEMORY_EMBED_MODEL     默认 BAAI/bge-m3。
2. 本地兜底（纯标准库 zlib/math/re，不引入 numpy 等新依赖）：
   - 中文按连续汉字段切字符 2-gram，英文/数字按小写词；
   - 特征带符号哈希（crc32 定下标、adler32 最低位奇偶定 ±1）映射到 VECTOR_DIM 维；
   - L2 归一化，空文本返回全零向量。
3. 静默降级：远程超时/连接失败/非 200/结构不符一律只记一次日志并返回 None，
   调用方无需 try/except；失败后 300 秒内不再探测，避免没配 key 时每条记忆都发 HTTP。

对外约定：所有公开函数都不向调用方抛异常（异常只降级为 None / 0.0 / 本地向量）。
"""
from __future__ import annotations

import math
import os
import re
import time
import zlib
from collections import OrderedDict

import httpx

from app.utils.logger import get_logger

logger = get_logger("memory_embedding")

# 本地兜底向量维度（远程维度由 provider 决定，两者互不混用）
VECTOR_DIM: int = 256

_DEFAULT_BASE_URL = "https://api.siliconflow.cn/v1"
_DEFAULT_MODEL = "BAAI/bge-m3"
_REQUEST_TIMEOUT = 5.0
_FAILURE_COOLDOWN_SECONDS = 300.0
_REMOTE_CACHE_SIZE = 512

_ENV_API_KEY = "MEMORY_EMBED_API_KEY"
_ENV_BASE_URL = "MEMORY_EMBED_BASE_URL"
_ENV_MODEL = "MEMORY_EMBED_MODEL"

# 连续汉字段（基本区 + 扩展 A 区 + 兼容区）
_CJK_RUN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")
# 英文/数字词（小写化后整词作为一个特征）
_ALNUM_RE = re.compile(r"[a-z0-9]+")

# ---------------------------------------------------------------------------
# 模块级状态（进程内；uvicorn 单进程，无需 Redis）
# ---------------------------------------------------------------------------
# 远程探测冷却截止点，基于 time.monotonic()；未超过该时刻则不再尝试远程
_remote_retry_after: float = 0.0
# 同一轮故障只 warning 一次，之后降为 debug，避免刷日志
_failure_warned: bool = False
# 远程向量缓存：同一文本在召回循环里会被反复比较，缓存可显著减少 HTTP
_remote_cache: OrderedDict[str, tuple[float, ...]] = OrderedDict()


# ---------------------------------------------------------------------------
# 一、配置读取
# ---------------------------------------------------------------------------
def _env(name: str, default: str = "") -> str:
    """读取环境变量并去除首尾空白；未设置时返回 default。"""
    value = os.environ.get(name)
    if value is None:
        return default
    value = value.strip()
    return value if value else default


def _api_key() -> str:
    """当前配置的 API Key（未配置为空串）。"""
    return _env(_ENV_API_KEY, "")


def _base_url() -> str:
    """embeddings 接口的 base url，去掉末尾斜杠。"""
    return _env(_ENV_BASE_URL, _DEFAULT_BASE_URL).rstrip("/")


def _model() -> str:
    """embeddings 模型名。"""
    return _env(_ENV_MODEL, _DEFAULT_MODEL)


def is_remote_enabled() -> bool:
    """远程 embedding 当前是否可用。

    判定条件：配置了 MEMORY_EMBED_API_KEY，且不处于上一次失败后的冷却期内。
    未配置时恒为 False（线上默认情况），调用方据此直接走本地向量。
    """
    if not _api_key():
        return False
    return time.monotonic() >= _remote_retry_after


# ---------------------------------------------------------------------------
# 二、本地兜底向量（纯标准库）
# ---------------------------------------------------------------------------
def _tokenize(text: str) -> list[str]:
    """切分为特征串：中文取连续汉字段的字符 2-gram，英文/数字取小写词。

    孤立单字（连续汉字段长度为 1）退化为单字特征，避免短文本得到全零向量。
    """
    lowered = text.lower()
    tokens: list[str] = [m.group(0) for m in _ALNUM_RE.finditer(lowered)]
    for run in _CJK_RUN_RE.findall(text):
        if len(run) == 1:
            tokens.append(run)
        else:
            tokens.extend(run[i : i + 2] for i in range(len(run) - 1))
    return tokens


def _feature_index_sign(token: str) -> tuple[int, float]:
    """特征哈希：crc32 定下标，adler32 最低位奇偶定符号（+1/-1）。

    两个独立校验和避免「下标低位」与「符号位」相关，从而降低碰撞造成的系统性偏差；
    crc32/adler32 跨进程稳定（不像内置 hash() 受随机盐影响）。
    """
    data = token.encode("utf-8")
    index = zlib.crc32(data) % VECTOR_DIM
    sign = 1.0 if (zlib.adler32(data) & 1) == 0 else -1.0
    return index, sign


def embed_sync(text: str) -> list[float]:
    """同步计算本地哈希向量（L2 归一化）。

    空文本/纯空白返回全零向量；返回长度恒为 VECTOR_DIM。
    """
    vector = [0.0] * VECTOR_DIM
    if not text or not text.strip():
        return vector
    for token in _tokenize(text):
        index, sign = _feature_index_sign(token)
        vector[index] += sign
    norm = math.sqrt(sum(value * value for value in vector))
    if norm <= 0.0:
        return [0.0] * VECTOR_DIM
    return [value / norm for value in vector]


def cosine(a: list[float], b: list[float]) -> float:
    """余弦相似度；任一为零向量/维度不一致/为空则返回 0.0，自身返回 1.0。"""
    if not a or not b or len(a) != len(b):
        return 0.0
    norm_a = math.sqrt(sum(value * value for value in a))
    norm_b = math.sqrt(sum(value * value for value in b))
    if norm_a <= 0.0 or norm_b <= 0.0:
        return 0.0
    if a == b:
        return 1.0
    dot = sum(x * y for x, y in zip(a, b))
    similarity_value = dot / (norm_a * norm_b)
    # 浮点误差兜底，保证落在 [-1, 1]
    return max(-1.0, min(1.0, similarity_value))


# ---------------------------------------------------------------------------
# 三、远程 embedding（OpenAI 兼容 /embeddings）
# ---------------------------------------------------------------------------
def _cache_get(text: str) -> list[float] | None:
    """读远程向量缓存（LRU：命中后移到队尾）。"""
    cached = _remote_cache.get(text)
    if cached is None:
        return None
    _remote_cache.move_to_end(text)
    return list(cached)


def _cache_put(text: str, vector: list[float]) -> None:
    """写远程向量缓存，超出容量时淘汰最久未用的一条。"""
    _remote_cache[text] = tuple(vector)
    _remote_cache.move_to_end(text)
    while len(_remote_cache) > _REMOTE_CACHE_SIZE:
        _remote_cache.popitem(last=False)


def _note_failure(reason: str) -> None:
    """记录一次远程失败：进入冷却期，同一轮只 warning 一次。"""
    global _remote_retry_after, _failure_warned
    _remote_retry_after = time.monotonic() + _FAILURE_COOLDOWN_SECONDS
    if _failure_warned:
        logger.debug("[memory_embedding] 远程 embedding 仍不可用(%s)，继续使用本地向量", reason)
        return
    _failure_warned = True
    logger.warning(
        "[memory_embedding] 远程 embedding 不可用(%s)，%d 秒内改用本地哈希向量",
        reason,
        int(_FAILURE_COOLDOWN_SECONDS),
    )


def _parse_embeddings(data: object, expected: int) -> list[list[float]] | None:
    """解析 OpenAI 兼容响应；结构不符返回 None（静默降级，不抛异常）。

    校验点：data 为 list、条数一致、每条含非空 embedding 数值数组、维度一致；
    带 index 字段时按 index 回位（保证与入参顺序一致）。
    """
    if not isinstance(data, dict):
        return None
    items = data.get("data")
    if not isinstance(items, list) or len(items) != expected:
        return None
    slots: list[list[float] | None] = [None] * expected
    dimension: int | None = None
    for position, item in enumerate(items):
        if not isinstance(item, dict):
            return None
        raw = item.get("embedding")
        if not isinstance(raw, (list, tuple)) or not raw:
            return None
        try:
            values = [float(value) for value in raw]
        except (TypeError, ValueError):
            return None
        if dimension is None:
            dimension = len(values)
        elif len(values) != dimension:
            return None
        index = item.get("index", position)
        if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < expected:
            index = position
        slots[index] = values
    if any(slot is None for slot in slots):
        return None
    return [slot for slot in slots if slot is not None]


async def embed_remote(texts: list[str]) -> list[list[float]] | None:
    """批量计算远程向量；未配置/失败/结构不符一律返回 None（调用方走本地兜底）。

    - 未配置 API Key：直接返回 None，不发 HTTP；
    - 命中进程内缓存：不重复请求；
    - 任何异常（超时/连接/非 200/JSON 结构不符）只记一次日志并返回 None；
    - 空列表返回空列表（无远程语义，也不视为失败）。
    """
    global _remote_retry_after, _failure_warned
    if not texts:
        return []
    if not is_remote_enabled():
        return None

    results: list[list[float] | None] = [_cache_get(text) for text in texts]
    missing = [position for position, vector in enumerate(results) if vector is None]
    if not missing:
        return [vector for vector in results if vector is not None]

    # 空文本对多数 provider 会报 400，发送前用空格占位（仅影响请求体，不改缓存键）
    payload_input = [texts[position] if (texts[position] or "").strip() else " " for position in missing]
    url = f"{_base_url()}/embeddings"
    headers = {
        "Authorization": f"Bearer {_api_key()}",
        "Content-Type": "application/json",
    }
    body = {"model": _model(), "input": payload_input}

    try:
        async with httpx.AsyncClient(timeout=_REQUEST_TIMEOUT) as client:
            response = await client.post(url, json=body, headers=headers)
        if response.status_code != 200:
            _note_failure(f"http_{response.status_code}")
            return None
        data = response.json()
    except Exception as exc:  # 网络/超时/JSON 解析等：静默降级
        _note_failure(type(exc).__name__)
        return None

    vectors = _parse_embeddings(data, len(missing))
    if vectors is None:
        _note_failure("bad_response")
        return None

    # 成功：解除冷却、复位告警标记，并回填缓存
    _remote_retry_after = 0.0
    _failure_warned = False
    for position, vector in zip(missing, vectors):
        results[position] = vector
        _cache_put(texts[position], vector)
    return [vector if vector is not None else [0.0] * VECTOR_DIM for vector in results]


async def similarity(text_a: str, text_b: str) -> float:
    """两段文本的语义相似度：远程可用时用远程向量，否则/失败时用本地向量。

    该函数不抛异常：远程维度与本地维度不会混用，异常一律回退本地结果。
    """
    left = text_a or ""
    right = text_b or ""
    if is_remote_enabled():
        try:
            vectors = await embed_remote([left, right])
            if vectors is not None and len(vectors) == 2:
                return cosine(vectors[0], vectors[1])
        except Exception as exc:  # 双保险：embed_remote 已自行降级
            _note_failure(f"similarity:{type(exc).__name__}")
    try:
        return cosine(embed_sync(left), embed_sync(right))
    except Exception as exc:  # 理论上不可达；保证调用方拿到数值而非异常
        logger.debug("[memory_embedding] 本地向量计算失败(%s)，返回 0.0", type(exc).__name__)
        return 0.0
