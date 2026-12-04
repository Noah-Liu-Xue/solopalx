# -*- coding: utf-8 -*-
"""Embedding：抽象成同一接口，BGE 与零依赖回退可无痛切换。

* `BGEEmbedder` —— BAAI/bge-small-zh-v1.5，CPU 可跑、512 维、中文效果稳。
  **查询侧必须加官方指令前缀**（见 QUERY_PREFIX），漏了 Recall 会明显掉。
* `HashEmbedder` —— 纯标准库的字符 n-gram 哈希向量。不是"玩具"：
  它让仓库在没有 GPU/没装依赖、甚至没网的环境里也能立刻验证整条链路（切分→检索→评测），
  同时也是一条真实的降级路径（模型加载失败时不让功能瘫痪）。

换线上 embedding（通义 / 智谱 / OpenAI）只需再实现一个类，其余代码不动。
"""
from __future__ import annotations

import hashlib
import math
import re

DEFAULT_MODEL = "BAAI/bge-small-zh-v1.5"


class Embedder:
    name = "base"
    dim = 512

    def encode(self, texts: list[str], is_query: bool = False) -> list[list[float]]:
        raise NotImplementedError


class HashEmbedder(Embedder):
    """字符 1~3-gram 哈希到固定维度 + L2 归一化（纯词法，无学习参数）。"""

    name = "hash"

    def __init__(self, dim: int = 512):
        self.dim = dim

    def _one(self, text: str) -> list[float]:
        v = [0.0] * self.dim
        t = re.sub(r"\s+", "", text or "")
        for n in (1, 2, 3):
            for i in range(len(t) - n + 1):
                gram = t[i:i + n]
                h = int.from_bytes(hashlib.md5(gram.encode("utf-8")).digest()[:4], "big")
                v[h % self.dim] += 1.0
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / norm for x in v]

    def encode(self, texts: list[str], is_query: bool = False) -> list[list[float]]:
        return [self._one(t) for t in texts]


class BGEEmbedder(Embedder):
    """bge-small-zh-v1.5（512 维）。首次调用会下载模型（约 100MB）。"""

    name = "bge"
    QUERY_PREFIX = "为这个句子生成表示以用于检索相关文章："

    def __init__(self, model_name: str = DEFAULT_MODEL):
        from sentence_transformers import SentenceTransformer  # 延迟导入：没装不影响回退路径

        self.model = SentenceTransformer(model_name)
        dim = self.model.get_sentence_embedding_dimension()
        self.dim = int(dim) if dim else 512

    def encode(self, texts: list[str], is_query: bool = False) -> list[list[float]]:
        if is_query:
            texts = [self.QUERY_PREFIX + t for t in texts]
        return self.model.encode(
            texts, normalize_embeddings=True, batch_size=32, show_progress_bar=False
        ).tolist()


def get_embedder(kind: str = "auto") -> Embedder:
    """kind: auto | bge | hash。auto 优先 BGE，失败静默降级（保留可观测日志）。"""
    if kind in ("bge", "auto"):
        try:
            return BGEEmbedder()
        except Exception as exc:  # noqa: BLE001
            if kind == "bge":
                raise RuntimeError(
                    f"加载 BGE 失败（{type(exc).__name__}: {exc}）。"
                    "请 pip install -r requirements.txt，或改用 --embedder hash"
                ) from exc
            print(f"[embedder] BGE 不可用（{type(exc).__name__}），降级为 hash 词法向量")
    return HashEmbedder()
