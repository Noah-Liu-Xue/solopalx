# -*- coding: utf-8 -*-
"""按预算拼 prompt：基础卡 + 检索片段 + 历史 + 输出预留。

预算表（与项目实际使用的 4096 对齐）
------------------------------------
    system 基础卡   150   （固定不变，可被 provider 侧缓存）
    system 设定片段 500   （检索 top-k，超预算按整段截断）
    历史            2000  （从最近往前塞，塞不下就丢最老的）
    输出预留        1400  （推理模型的 reasoning 也吃这块，必须留够）
    --------------------------------------------------
    合计            4050  ≤ 4096

降级：检索为空 / 全部超预算 → 只保留基础卡，绝不注入"（无相关设定）"这类噪声。
"""
from __future__ import annotations

import math
from typing import Any, Iterable

from . import config


def estimate_tokens(text: str) -> int:
    """粗略但稳定的 token 估算：CJK 1 字符≈1 token，其他字符≈1/3.5 token。

    不引 tiktoken 的原因：中文场景下误差 <10%，而多一个依赖会让"开箱即跑"变难；
    真要精确，把这里替换成 provider 的 tokenizer 即可（接口不变）。
    """
    if not text:
        return 0
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other = len(text) - cjk
    return int(math.ceil(cjk + other / 3.5))


def _truncate(text: str, budget: int) -> tuple[str, bool]:
    """按估算 token 截断（按比例裁字符，避免逐字循环）。"""
    if estimate_tokens(text) <= budget:
        return text, False
    approx_chars = max(1, int(len(text) * budget / max(1, estimate_tokens(text))))
    cut = text[:approx_chars].rstrip()
    # 尽量断在句末，避免出现半句话
    for sep in ("。", "！", "？", "；", "\n"):
        idx = cut.rfind(sep)
        if idx > approx_chars * 0.6:
            cut = cut[: idx + 1]
            break
    return cut + "\n[truncated]", True


def build_prompt(*, base_card: str, lore_chunks: Iterable[dict], history: Iterable[dict],
                 user_input: str,
                 budget_base: int = config.BUDGET_BASE_CARD,
                 budget_lore: int = config.BUDGET_LORE,
                 budget_history: int = config.BUDGET_HISTORY,
                 budget_output: int = config.BUDGET_OUTPUT) -> tuple[list[dict], dict[str, Any]]:
    """返回 (messages, report)。messages 直接可喂给 OpenAI 兼容接口。"""
    lore_list = [c for c in (lore_chunks or []) if (c.get("text") or "").strip()]

    base_text, base_truncated = _truncate(base_card or "", budget_base)
    report: dict[str, Any] = {
        "base_tokens": estimate_tokens(base_text),
        "lore_tokens": 0,
        "history_tokens": 0,
        "output_reserve": budget_output,
        "lore_count": 0,
        "truncated": base_truncated,
        "degraded": False,
        "degrade_reason": "",
    }

    # ---- 设定片段：按检索顺序装，装不下就停（不切半句）----
    lore_parts: list[str] = []
    used = 0
    for c in lore_list:
        text = (c.get("text") or "").strip()
        cost = estimate_tokens(text)
        if used + cost > budget_lore:
            if not lore_parts:                      # 第一条就超预算：截断后仍要有一条
                text, cut = _truncate(text, budget_lore)
                lore_parts.append(text)
                used += estimate_tokens(text)
                report["truncated"] = report["truncated"] or cut
            else:
                report["truncated"] = True
            break
        lore_parts.append(text)
        used += cost
    report["lore_tokens"] = used
    report["lore_count"] = len(lore_parts)

    # ---- system ----
    system_parts = [base_text.strip()]
    if lore_parts:
        system_parts.append("【相关设定】\n" + "\n---\n".join(lore_parts))
    else:
        report["degraded"] = True
        report["degrade_reason"] = "no_lore"
    system_text = "\n\n".join(p for p in system_parts if p)

    # ---- 历史：从最近往前装 ----
    hist = list(history or [])
    kept: list[dict] = []
    h_used = 0
    for msg in reversed(hist):
        content = str(msg.get("content") or "")
        cost = estimate_tokens(content)
        if h_used + cost > budget_history:
            report["truncated"] = True
            break
        kept.insert(0, {"role": msg.get("role", "user"), "content": content})
        h_used += cost
    report["history_tokens"] = h_used

    messages = [{"role": "system", "content": system_text}]
    messages.extend(kept)
    messages.append({"role": "user", "content": user_input})

    report["prompt_tokens"] = (
        estimate_tokens(system_text) + h_used + estimate_tokens(user_input)
    )
    report["total_with_output"] = report["prompt_tokens"] + budget_output
    return messages, report


def format_report(report: dict[str, Any]) -> str:
    flags = []
    if report.get("degraded"):
        flags.append(f"降级({report.get('degrade_reason')})")
    if report.get("truncated"):
        flags.append("有截断")
    return (
        f"基础卡 {report['base_tokens']} + 设定 {report['lore_tokens']}({report['lore_count']} 段)"
        f" + 历史 {report['history_tokens']} + 输出预留 {report['output_reserve']}"
        f" = {report['total_with_output']} token"
        + ("｜" + "｜".join(flags) if flags else "")
    )
