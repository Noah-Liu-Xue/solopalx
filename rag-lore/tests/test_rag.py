# -*- coding: utf-8 -*-
"""单元测试：切分边界 / 向量确定性 / 角色隔离 / 预算与降级 / 评测可复现。

运行：python -m unittest discover -s tests -v
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lore_rag import (  # noqa: E402
    HashEmbedder, KeywordReranker, LoreRetriever, build_chunks, build_prompt, chunk_text,
    estimate_tokens, open_store, split_sections,
)
from lore_rag import config  # noqa: E402
from lore_rag.eval import evaluate, full_lore_tokens, load_questions  # noqa: E402
from lore_rag.store import JsonStore  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHEN_MD = os.path.join(ROOT, "data", "characters", "character_shen.md")
QUESTIONS = os.path.join(ROOT, "eval", "questions.jsonl")

OTHER_MD = """## 背景
林晚，31 岁，成都人，开了一家只做手冲的咖啡馆，店名叫「迟到」。她的左手腕上没有任何疤，
倒是右手虎口有一块被摩卡壶烫出来的月牙形旧痕。

## 禁忌
不许问她为什么把店开在巷子最深处。
"""


def _load_md(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


class TestChunker(unittest.TestCase):
    def test_sections(self):
        sections = split_sections(_load_md(SHEN_MD))
        names = [s[0] for s in sections]
        self.assertEqual(names, ["背景", "性格", "说话习惯", "与用户的关系", "禁忌", "生活习惯"])

    def test_chunk_length_and_overlap(self):
        body = split_sections(_load_md(SHEN_MD))[0][1]
        chunks = chunk_text(body, max_chars=120, overlap=30)
        self.assertTrue(chunks)
        for c in chunks:
            self.assertLessEqual(len(c), 120 + 30)      # 允许重叠带来的轻微超出
        # 相邻片段应有可观察的重叠（否则跨句指代会断）
        if len(chunks) >= 2:
            self.assertTrue(any(chunks[i][-12:] in chunks[i + 1] for i in range(len(chunks) - 1)))

    def test_chunk_ids_unique(self):
        rows = build_chunks(_load_md(SHEN_MD), "shen")
        self.assertGreaterEqual(len(rows), 5)
        self.assertEqual(len({r["chunk_id"] for r in rows}), len(rows))
        for r in rows:
            self.assertEqual(r["character_id"], "shen")
            self.assertTrue(r["section"])


class TestEmbedder(unittest.TestCase):
    def test_deterministic_and_normalized(self):
        e = HashEmbedder(dim=256)
        a = e.encode(["她左手腕上有疤"])[0]
        b = e.encode(["她左手腕上有疤"])[0]
        self.assertEqual(a, b)                              # 跨进程稳定（md5 而非内置 hash）
        norm = sum(x * x for x in a) ** 0.5
        self.assertAlmostEqual(norm, 1.0, places=6)

    def test_similarity_ordering(self):
        e = HashEmbedder(dim=512)
        v = e.encode(["她左手腕上的疤是怎么来的"])[0]
        near = e.encode(["左手腕有一道七厘米的旧疤"])[0]
        far = e.encode(["早上喝美式，不加糖不加奶"])[0]
        dot = lambda x, y: sum(i * j for i, j in zip(x, y))  # noqa: E731
        self.assertGreater(dot(v, near), dot(v, far))


class TestIsolation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.retriever = LoreRetriever(
            store=open_store("json"), embedder=HashEmbedder()
        )
        self.retriever.store = __import__("lore_rag.store", fromlist=["JsonStore"]).JsonStore(
            os.path.join(self.tmp.name, "store.json")
        )
        self.retriever.index_character("shen", _load_md(SHEN_MD))
        self.retriever.index_character("lin", OTHER_MD)

    def tearDown(self):
        self.tmp.cleanup()

    def test_retrieve_never_crosses_characters(self):
        for q in ("她手腕上的疤", "店开在哪里", "她怕什么"):
            for c in self.retriever.safe_retrieve("shen", q, top_k=10):
                self.assertEqual(c["character_id"], "shen", f"跨角色泄漏：{c}")
        for c in self.retriever.safe_retrieve("lin", "手腕上的疤", top_k=10):
            self.assertEqual(c["character_id"], "lin")

    def test_unknown_character_returns_empty(self):
        self.assertEqual(self.retriever.safe_retrieve("nobody", "疤"), [])


class TestPromptBudget(unittest.TestCase):
    def test_budget_and_counts(self):
        lore = [{"text": "她左手腕上有一道七厘米的旧疤，缝了九针。" * 6, "section": "背景"}]
        messages, report = build_prompt(
            base_card="你是沈知微。", lore_chunks=lore,
            history=[{"role": "user", "content": "在吗"}], user_input="你的疤怎么来的",
        )
        self.assertTrue(messages[0]["content"].startswith("你是沈知微"))
        self.assertLessEqual(report["lore_tokens"], config.BUDGET_LORE + 5)
        self.assertLessEqual(report["total_with_output"], config.BUDGET_TOTAL)
        self.assertGreater(report["lore_count"], 0)

    def test_degrade_without_lore(self):
        messages, report = build_prompt(
            base_card="你是沈知微。", lore_chunks=[], history=[], user_input="在吗",
        )
        self.assertTrue(report["degraded"])
        self.assertNotIn("【相关设定】", messages[0]["content"])
        self.assertLessEqual(report["total_with_output"], config.BUDGET_TOTAL)

    def test_estimate_tokens_monotonic(self):
        self.assertLess(estimate_tokens("你好"), estimate_tokens("你好，今天过得怎么样"))


class TestEval(unittest.TestCase):
    def test_recall_reasonable(self):
        retriever = LoreRetriever(store=open_store("json"), embedder=HashEmbedder())
        retriever.index_dir(os.path.join(ROOT, "data", "characters"))
        result = evaluate(retriever, load_questions(QUESTIONS), k=config.TOP_K)
        self.assertGreaterEqual(result["n"], 15)
        # hash 回退是纯词法匹配，门槛按它设；换 BGE 应显著更高
        self.assertGreaterEqual(result[f"recall@{config.TOP_K}"], 0.55,
                                f"Recall 过低，检查切分/召回：{result}")
        self.assertGreaterEqual(result["mrr"], 0.45)
        self.assertGreater(full_lore_tokens(os.path.join(ROOT, "data", "characters")), 0)



class TestReranker(unittest.TestCase):
    CHUNKS = [
        {"text": "早上一定要喝美式，不加糖不加奶；晚上改成温的桂花乌龙。", "section": "生活习惯"},
        {"text": "她左手腕内侧有一道约七厘米的旧疤，缝了九针，从不主动提。", "section": "背景"},
        {"text": "不许碰修复台上的工具，哪怕只是想帮她递一下。", "section": "禁忌"},
    ]

    def test_keyword_lifts_matching_chunk(self):
        out = KeywordReranker().rerank("她左手腕上的疤", list(self.CHUNKS))
        self.assertEqual(out[0]["section"], "背景")
        self.assertIn("rerank_score", out[0])
        # 重排不改原对象（避免污染候选池）
        self.assertNotIn("rerank_score", self.CHUNKS[0])

    def test_empty_input(self):
        self.assertEqual(KeywordReranker().rerank("随便", []), [])

    def test_rerank_failure_falls_back_to_vector_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            retriever = LoreRetriever(
                store=JsonStore(os.path.join(tmp, "s.json")), embedder=HashEmbedder(),
                rerank=lambda q, cs: (_ for _ in ()).throw(RuntimeError("boom")),
            )
            retriever.index_dir(os.path.join(ROOT, "data", "characters"))
            res = retriever.safe_retrieve("shen", "左手腕的疤")
            self.assertTrue(res, "重排异常时不应吞掉结果")
            self.assertTrue(all("character_id" in c for c in res))

    def test_rerank_improves_mrr(self):
        """实测：hash 向量 MRR 0.59 → 关键词重排 0.80；这里锁住"不退化"。"""
        qs = load_questions(QUESTIONS)
        with tempfile.TemporaryDirectory() as tmp:
            plain = LoreRetriever(store=JsonStore(os.path.join(tmp, "a.json")),
                                  embedder=HashEmbedder(), rerank=None)
            reranked = LoreRetriever(store=JsonStore(os.path.join(tmp, "b.json")),
                                     embedder=HashEmbedder(), rerank=KeywordReranker())
            for r in (plain, reranked):
                r.index_dir(os.path.join(ROOT, "data", "characters"))
            base = evaluate(plain, qs, k=config.TOP_K)
            with_rr = evaluate(reranked, qs, k=config.TOP_K)
        self.assertGreaterEqual(with_rr["mrr"], base["mrr"])
        self.assertGreaterEqual(with_rr[f"recall@{config.TOP_K}"], base[f"recall@{config.TOP_K}"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
