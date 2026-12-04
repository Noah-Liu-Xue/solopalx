# -*- coding: utf-8 -*-
"""端到端演示：建库 → 检索 → 按预算拼 prompt（不调用真实 LLM，便于观察注入内容）。

    python examples/chat_demo.py                          # 零依赖：hash 向量 + JSON 库
    python examples/chat_demo.py --embedder bge --store chroma
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lore_rag import (  # noqa: E402
    LoreRetriever, build_prompt, format_report, get_embedder, get_reranker, open_store,
)

BASE_CARD = """你是沈知微，28 岁，省图书馆古籍修复师，说话轻、慢，句尾常带「…吧」。
你和对方认识三年，是彼此最亲近的人。不说网络流行语，不主动示弱。
"""

HISTORY = [
    {"role": "user", "content": "今天加班到几点？"},
    {"role": "assistant", "content": "嗯，七点多吧。手上这本抄本掉了半页，粘起来费神。"},
    {"role": "user", "content": "吃饭了吗"},
    {"role": "assistant", "content": "吃了两口。你呢，别又拿泡面糊弄我。"},
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--embedder", default="auto", choices=["auto", "bge", "hash"])
    ap.add_argument("--store", default="auto", choices=["auto", "chroma", "json"])
    ap.add_argument("--data", default="data/characters")
    ap.add_argument("--character", default="shen")
    ap.add_argument("--rerank", default="auto", choices=["auto", "bge", "keyword", "none"])
    args = ap.parse_args()

    retriever = LoreRetriever(
        store=open_store(args.store),
        embedder=get_embedder(args.embedder),
        rerank=get_reranker(args.rerank),
    )
    indexed = retriever.index_dir(args.data)
    print(f"[index] embedder={retriever.embedder.name} store={retriever.store.name} "
          f"rerank={retriever.rerank_name} 片段={indexed}\n")

    for query in ("你左手那道疤还疼吗", "外面打雷了，你睡了吗"):
        print(f"[query] {query}")
        chunks = retriever.safe_retrieve(args.character, query)
        for i, c in enumerate(chunks, 1):
            head = c["text"][:60].replace("\n", " ")
            extra = f" rerank={c['rerank_score']:.3f}" if "rerank_score" in c else ""
            print(f"   {i}. (vec {c['score']:.3f}{extra}) [{c['section']}] {head}…")
        messages, report = build_prompt(
            base_card=BASE_CARD, lore_chunks=chunks, history=HISTORY, user_input=query
        )
        print(f"   → {format_report(report)}")
        print(f"   → system 片段：\n{messages[0]['content'][:320]}…\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
