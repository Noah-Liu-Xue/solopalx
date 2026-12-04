# -*- coding: utf-8 -*-
"""规模实验：设定越写越长时，「全量塞入」线性增长，而「RAG 注入」保持不变。

这是 RAG 在角色设定场景里最值得讲的一点：**注入量与设定规模脱钩**。
比"压缩了百分之多少"更有说服力——因为压缩率会随设定变长而变好看，
而"恒定上限"是一个结构性结论。

    python examples/scale_demo.py
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lore_rag import build_prompt, estimate_tokens, split_sections  # noqa: E402

MD = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                  "data", "characters", "character_shen.md")


def main() -> int:
    with open(MD, encoding="utf-8") as f:
        base = split_sections(f.read())

    print(f"{'设定规模':>8} | {'全量塞入':>8} | {'RAG 注入':>8} | 节省")
    print("-" * 48)
    for n in (1, 3, 5, 10, 20):
        parts = ["# 沈知微"]
        for r in range(n):                     # 同一角色的设定随剧情/关系史不断增补
            for title, body in base:
                suffix = "" if r == 0 else f"（续{r}）"
                parts.append(f"## {title}{suffix}\n{body}")
        full = estimate_tokens("\n\n".join(parts))
        # 极端情况：命中了全部片段，预算仍把注入压到上限（真实检索只会更少）
        chunks = [{"text": body, "section": t} for t, body in base] * n
        _, report = build_prompt(base_card="你是沈知微。", lore_chunks=chunks,
                                 history=[], user_input="疤")
        injected = report["lore_tokens"]
        print(f"{full:>8} | {full:>8} | {injected:>8} | {1 - injected / full:>6.0%}")
    print("\n注：注入量有硬上限（config.BUDGET_LORE），与设定规模无关；"
          "真实检索命中 top-4，通常低于该上限。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
