import asyncio
import json
from typing import AsyncGenerator

import httpx

from app.config import settings
from app.utils.logger import get_logger

logger = get_logger("deepseek")

# 进程内共享的 HTTP 客户端：复用 TCP/TLS 连接，避免每次请求都做一次握手
_shared_client: httpx.AsyncClient | None = None
_client_lock = asyncio.Lock()

# 空正文重试的预算上限。
# 口径与 call_meta 一致（×2、封顶），但上限给到 8192：主聊天基础预算已是 4096
# （见 websocket/handler.py），若仍按 4096 封顶会出现 `min(4096*2, 4096) == 4096` → 重试形同虚设。
_MAX_RETRY_TOKENS = 8192


def _add_usage(a: dict | None, b: dict | None) -> dict:
    """合并两次调用的 usage（逐层把数值相加，其余取后者）。

    用于「空正文重试」之后的成本记账——两次调用都真的花了钱，
    只用后一次的 usage 会低估成本（call_meta 的历史行为就是这样）。
    """
    if not a:
        return dict(b or {})
    if not b:
        return dict(a)
    out = dict(a)
    for k, v in b.items():
        cur = out.get(k)
        if isinstance(v, dict) and isinstance(cur, dict):
            out[k] = _add_usage(cur, v)
        elif isinstance(v, (int, float)) and not isinstance(v, bool) \
                and isinstance(cur, (int, float)) and not isinstance(cur, bool):
            out[k] = cur + v
        else:
            out[k] = v
    return out


async def _get_client(verify_ssl: bool) -> httpx.AsyncClient:
    global _shared_client
    if _shared_client is None:
        async with _client_lock:
            if _shared_client is None:
                _shared_client = httpx.AsyncClient(
                    timeout=httpx.Timeout(120.0, connect=10.0),
                    verify=verify_ssl,
                    limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
                )
    return _shared_client


class DeepSeekClient:
    def __init__(self, api_key: str | None = None, url: str | None = None, model: str | None = None):
        # BYOK：api_key 可传入用户自己的 Key（缺省回退平台配置），url/model 同理可覆盖
        self.api_key = api_key or settings.deepseek_api_key
        self.url = url or settings.deepseek_url
        self.model = model or settings.deepseek_model
        # 流式最近一次响应的 usage（stream() 内更新），供调用方在流结束后读取做 token 记账
        self.last_usage: dict | None = None
        # 流式最后一次响应的 finish_reason（stop / length / …），用于诊断「正文为空」的真实原因
        self.last_finish_reason: str | None = None
        # 空正文重试的诊断信息（未重试时为 None）
        self.last_retry_info: dict | None = None

    def _build_body(self, messages: list[dict], stream: bool, max_tokens: int = 300, temperature: float = 0.95, effort: str | None = None) -> dict:
        body = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "top_p": 0.9,
            "frequency_penalty": 0.3,
            "max_tokens": max_tokens,
            "stream": stream,
        }
        # effort：推理档位（low/high/max），仅非 None 时下发；判定/提取类简单任务传 low 降成本
        if effort is not None:
            body["effort"] = effort
        return body

    def _headers(self) -> dict:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
        }

    async def call(self, messages: list[dict], max_tokens: int = 300, temperature: float = 0.95, effort: str | None = None) -> str:
        content, _ = await self.call_meta(messages, max_tokens, temperature, effort)
        return content

    async def call_meta(self, messages: list[dict], max_tokens: int = 300, temperature: float = 0.95, effort: str | None = None) -> tuple[str, dict]:
        """与 call 相同，但额外返回 usage（prompt_tokens/completion_tokens），供审计日志记录成本。"""
        client = await _get_client(settings.deepseek_verify_ssl)
        usage: dict = {}
        resp = await client.post(self.url, json=self._build_body(messages, False, max_tokens, temperature, effort), headers=self._headers())
        resp.raise_for_status()
        data = resp.json()
        choice = data["choices"][0]
        content = choice["message"].get("content") or ""
        usage = data.get("usage") or {}
        # 推理模型：思考内容(reasoning_content)计入 max_tokens 预算。
        # 若思考把预算吃光（finish_reason=length 且正文为空），放大预算重试一次。
        if not content and choice.get("finish_reason") == "length" and choice["message"].get("reasoning_content"):
            # 【token 优化】原重试直接 max_tokens*4，等于翻倍消耗（一次调用花两次钱）。
            # 改为更温和且有上限：倍率降到 2 倍、封顶 4096，避免推理模型偶发空回复导致成本翻数倍。
            retry_tokens = min(max_tokens * 2, 4096)
            resp = await client.post(
                self.url,
                json=self._build_body(messages, False, retry_tokens, temperature, effort),
                headers=self._headers(),
            )
            resp.raise_for_status()
            data = resp.json()
            content = data["choices"][0]["message"].get("content") or ""
            usage = data.get("usage") or usage
        return content, usage

    async def _stream_once(self, messages: list[dict], max_tokens: int, temperature: float,
                           effort: str | None) -> AsyncGenerator[str, None]:
        """单次流式请求：只 yield 正文 token，并把最后一次响应的 usage / finish_reason 记到实例上。

        注意：delta 里只有 `reasoning_content`（思考）时**不计入 yield**——调用方只能拿到正文。
        """
        client = await _get_client(settings.deepseek_verify_ssl)
        body = self._build_body(messages, True, max_tokens, temperature, effort)
        # 请求返回 usage：让服务端在最后一个 chunk 里带上 usage，便于主聊天记账
        body["stream_options"] = {"include_usage": True}
        async with client.stream("POST", self.url, json=body, headers=self._headers()) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    node = json.loads(data)
                    if node.get("usage"):
                        # 只记录 usage，不改变 yield 内容（避免破坏前端流式显示）
                        self.last_usage = node["usage"]
                    choice = node["choices"][0]
                    if choice.get("finish_reason"):
                        self.last_finish_reason = choice["finish_reason"]
                    content = choice.get("delta", {}).get("content")
                    if content:
                        yield content
                except (json.JSONDecodeError, KeyError, IndexError):
                    continue

    async def stream(self, messages: list[dict], max_tokens: int = 300, temperature: float = 0.95, effort: str | None = None) -> AsyncGenerator[str, None]:
        """流式对话，正文为空时放大预算重试一次。

        推理模型会把 `reasoning_content` 计入 `max_tokens`：思路长的时候思考就把预算吃光，
        返回 `finish_reason=length` 且**正文一个字都没有**。线上真实案例：
        `prompt_tokens=5318, completion_tokens=2048, reasoning_tokens=2048` → 正文 0 字，
        调用方（WS 主聊天）只能拿到空字符串，旧实现会把一句「没听清」的兜底文案当成 AI 回复落库。
        这里与 `call_meta` 同口径重试一次（×2、封顶 4096）。

        重试是安全的、对用户不可见的：第一次一个字都没 yield 出来，前端不会看到任何中间态；
        两次调用都真的花了钱，所以 usage 按两次**累加**记账（`retried=True` 标记）。
        """
        self.last_usage = None
        self.last_finish_reason = None
        self.last_retry_info = None

        got = 0
        async for chunk in self._stream_once(messages, max_tokens, temperature, effort):
            got += 1
            yield chunk
        if got:
            return

        first_usage = self.last_usage
        first_finish = self.last_finish_reason
        retry_tokens = min(max_tokens * 2, _MAX_RETRY_TOKENS)
        if retry_tokens <= max_tokens:
            logger.warning(
                "[deepseek] 流式正文为空（finish_reason=%s，已到预算上限 %s），不再重试",
                first_finish, max_tokens,
            )
            self.last_retry_info = {
                "reason": "empty_content", "retried": False,
                "finish_reason": first_finish, "max_tokens": max_tokens,
                "reasoning_tokens": (first_usage or {}).get("completion_tokens_details", {})
                                                          .get("reasoning_tokens"),
            }
            return

        logger.warning(
            "[deepseek] 流式正文为空（finish_reason=%s, reasoning_tokens=%s），放大预算 %s -> %s 重试一次",
            first_finish,
            (first_usage or {}).get("completion_tokens_details", {}).get("reasoning_tokens"),
            max_tokens, retry_tokens,
        )
        async for chunk in self._stream_once(messages, retry_tokens, temperature, effort):
            got += 1
            yield chunk

        self.last_retry_info = {
            "reason": "empty_content", "retried": True,
            "finish_reason": first_finish, "max_tokens": max_tokens,
            "retry_max_tokens": retry_tokens,
            "reasoning_tokens": (first_usage or {}).get("completion_tokens_details", {})
                                                      .get("reasoning_tokens"),
            "recovered": bool(got),
        }
        # 两次都花了钱：usage 累加，避免成本被低估
        merged = _add_usage(first_usage, self.last_usage)
        if merged:
            merged["retried"] = True
        self.last_usage = merged or self.last_usage
        if not got:
            logger.warning(
                "[deepseek] 重试后流式正文仍为空（finish_reason=%s, max_tokens=%s）",
                self.last_finish_reason, retry_tokens,
            )
