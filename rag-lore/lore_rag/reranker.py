# -*- coding: utf-8 -*-
"""重排（rerank）：把「向量粗排的 top-20」按 query-片段相关性重新打分，再截 top-k。

为什么需要重排
--------------
双塔向量（bi-encoder）把 query 和文档**分别**编码，速度快但拿不到两者的细粒度交互；
交叉编码器（cross-encoder）把 (query, 文档) 拼在一起过一遍模型，相关性判断准得多，
代价是不能预计算、只能对候选集逐条打分。所以标准做法是：
**向量召回候选（便宜、覆盖广）→ 交叉编码器重排（准、但只对 20 条做）**。

两种实现（同一接口，自动降级）
------------------------------
* `BGEReranker`    —— BAAI/bge-reranker-base，CrossEncoder 逐对打分，sigmoid 归一化便于设阈值。
* `KeywordReranker`—— 纯标准库的字符 bigram 覆盖率打分。没有模型/没网时也能跑，
  并且能让仓库的「重排有没有用」这件事在零依赖下就被测出来（见 tests）。
"""
from __future__ import annotations

import math
import re

DEFAULT_MODEL = "BAAI/bge-reranker-base"


class Reranker:
    name = "base"

    def score(self, query: str, texts: list[str]) -> list[float]:
        raise NotImplementedError

    def rerank(self, query: str, chunks: list[dict]) -> list[dict]:
        """返回按重排分倒序的新列表（附 rerank_score），不改动原对象。"""
        if not chunks:
            return []
        scores = self.score(query, [c.get("text") or "" for c in chunks])
        out = [{**c, "rerank_score": round(float(s), 4)} for c, s in zip(chunks, scores)]
        out.sort(key=lambda x: x["rerank_score"], reverse=True)
        return out


def _bigrams(text: str) -> set[str]:
    t = re.sub(r"[\s，。！？、；：“”‘’（）《》…—·,.!?;:\"'()\[\]]+", "", text or "")
    if len(t) < 2:
        return set(t) if t else set()
    return {t[i:i + 2] for i in range(len(t) - 1)}


class KeywordReranker(Reranker):
    """字符 bigram 覆盖率 + 密度惩罚：不需要模型，用来做降级与对照实验。"""

    name = "keyword"

    def score(self, query: str, texts: list[str]) -> list[float]:
        q = _bigrams(query)
        if not q:
            return [0.0] * len(texts)
        out: list[float] = []
        for t in texts:
            tb = _bigrams(t)
            if not tb:
                out.append(0.0)
                continue
            inter = len(q & tb)
            coverage = inter / len(q)                       # 命中覆盖了多少 query 的信息
            density = inter / math.sqrt(len(tb))            # 惩罚"靠长文本堆命中"
            out.append(0.7 * coverage + 0.3 * min(1.0, density * 3))
        return out


class BGEReranker(Reranker):
    """bge-reranker-base（CrossEncoder）。首次运行会下载模型（约 1GB），CPU 可跑。"""

    name = "bge-reranker"

    def __init__(self, model_name: str = DEFAULT_MODEL):
        from sentence_transformers import CrossEncoder  # 延迟导入：没装不影响降级路径

        self.model = CrossEncoder(model_name)

    def score(self, query: str, texts: list[str]) -> list[float]:
        if not texts:
            return []
        logits = self.model.predict([(query, t) for t in texts])
        # bge-reranker 输出 logits（可为负）→ sigmoid 归一到 0~1，方便设"低于阈值就丢弃"的门槛
        return [1.0 / (1.0 + math.exp(-float(x))) for x in logits]


def get_reranker(kind: str = "auto") -> Reranker | None:
    """kind: auto | bge | keyword | none。auto 优先 BGE，失败降级关键词重排。"""
    if kind == "none":
        return None
    if kind in ("bge", "auto"):
        try:
            return BGEReranker()
        except Exception as exc:  # noqa: BLE001
            if kind == "bge":
                raise RuntimeError(
                    f"加载 reranker 失败（{type(exc).__name__}: {exc}）。"
                    "请 pip install -r requirements.txt，或改用 --rerank keyword"
                ) from exc
            print(f"[rerank] BGE 重排不可用（{type(exc).__name__}），降级为关键词重排")
    return KeywordReranker()
