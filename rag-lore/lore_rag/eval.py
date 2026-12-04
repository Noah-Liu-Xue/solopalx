# -*- coding: utf-8 -*-
"""评测：Recall@k / MRR / 上下文占用。

为什么必须做评测
----------------
RAG 最容易被"感觉挺准"骗过去。只有预先定义「答案只存在于某个片段」的问题集，
才能把"检索真的命中"和"模型自己编出来了"区分开。

数据集格式（eval/questions.jsonl，每行一条）：
    {"character_id": "shen", "question": "她左手腕上的疤是怎么来的？",
     "gold_section": "背景", "gold_keyword": "疤"}

命中判定：top-k 里存在一个片段 `section == gold_section` 且包含 `gold_keyword`。
用「小节+关键词」而不是 chunk_id，是为了让切分参数变化后数据集依然有效。
"""
from __future__ import annotations

import argparse
import json
import os

from . import config
from .embedder import get_embedder
from .prompt_builder import build_prompt, estimate_tokens
from .reranker import get_reranker
from .retriever import LoreRetriever
from .store import open_store


def load_questions(path: str = config.QUESTIONS_FILE) -> list[dict]:
    rows: list[dict] = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("//"):
                rows.append(json.loads(line))
    return rows


def _first_hit_rank(chunks: list[dict], q: dict) -> int:
    for i, c in enumerate(chunks):
        if c.get("section") != q.get("gold_section"):
            continue
        kw = q.get("gold_keyword")
        if not kw or kw in (c.get("text") or ""):
            return i
    return -1


def evaluate(retriever: LoreRetriever, questions: list[dict], k: int = config.TOP_K) -> dict:
    hits = 0
    rr = 0.0
    lore_tokens: list[int] = []
    for q in questions:
        chunks = retriever.safe_retrieve(q["character_id"], q["question"], k)
        rank = _first_hit_rank(chunks, q)
        if rank >= 0:
            hits += 1
            rr += 1.0 / (rank + 1)
        # 统计**预算裁剪后真正注入的** token（不是召回片段的原始长度），
        # 否则数字会虚高、和线上实际占用对不上。
        _, report = build_prompt(base_card="", lore_chunks=chunks, history=[],
                                 user_input=q["question"])
        lore_tokens.append(report["lore_tokens"])
    n = max(1, len(questions))
    return {
        "n": len(questions),
        f"recall@{k}": round(hits / n, 4),
        "mrr": round(rr / n, 4),
        "avg_lore_tokens": round(sum(lore_tokens) / n, 1),
    }


def full_lore_tokens(directory: str = config.CHARACTER_DIR) -> int:
    """改造前"把整份人设塞进 prompt"的 token 数（用于对比）。"""
    total = 0
    for name in sorted(os.listdir(directory)):
        if name.startswith("character_") and name.endswith(".md"):
            with open(os.path.join(directory, name), encoding="utf-8") as f:
                total += estimate_tokens(f.read())
    return total


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="角色设定 RAG 评测")
    ap.add_argument("--embedder", default="auto", choices=["auto", "bge", "hash"])
    ap.add_argument("--store", default="auto", choices=["auto", "chroma", "json"])
    ap.add_argument("--data", default=config.CHARACTER_DIR)
    ap.add_argument("--questions", default=config.QUESTIONS_FILE)
    ap.add_argument("--k", type=int, default=config.TOP_K)
    ap.add_argument("--rerank", default="auto", choices=["auto", "bge", "keyword", "none"],
                    help="重排方式：auto 优先 bge-reranker，失败降级 keyword")
    ap.add_argument("--out", default="", help="把结果写成 JSON（便于对比不同参数）")
    args = ap.parse_args(argv)

    retriever = LoreRetriever(
        store=open_store(args.store),
        embedder=get_embedder(args.embedder),
        rerank=get_reranker(args.rerank),
    )
    indexed = retriever.index_dir(args.data)
    questions = load_questions(args.questions)

    print(f"embedder={retriever.embedder.name}({retriever.embedder.dim}d)  "
          f"store={retriever.store.name}  rerank={retriever.rerank_name}")
    print(f"索引片段：{indexed}  评测问题：{len(questions)} 条  k={args.k}")
    result = evaluate(retriever, questions, args.k)
    before = full_lore_tokens(args.data)

    print("-" * 58)
    print(f"  Recall@{args.k}      {result[f'recall@{args.k}']:.4f}")
    print(f"  MRR              {result['mrr']:.4f}")
    print(f"  平均注入设定     {result['avg_lore_tokens']:.0f} token/轮")
    print(f"  改造前全量设定   {before} token/轮")
    print(f"  上下文压缩       {before} → {result['avg_lore_tokens']:.0f} token"
          f"（{result['avg_lore_tokens'] / before:.0%}）" if before else "")
    print("-" * 58)

    if args.out:
        payload = {**result, "embedder": retriever.embedder.name,
                   "store": retriever.store.name, "rerank": retriever.rerank_name,
                   "full_lore_tokens": before}
        os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        print(f"结果已写入 {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
