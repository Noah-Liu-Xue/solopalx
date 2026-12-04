# -*- coding: utf-8 -*-
"""向量库适配层：Chroma（生产/本地文件）与 JSON（零依赖回退）同一接口。

为什么要有适配层
----------------
向量库是这类系统里**最容易被换掉**的组件（Chroma → Milvus → pgvector）。
把 `add / search` 两个方法定成协议，上层 retriever 就完全不知道底层是什么，
换库时只改 `open_store()` 一处——面试时也是能讲清楚的分层理由。
"""
from __future__ import annotations

import json
import math
import os
from typing import Any

from . import config


class Store:
    name = "base"

    def add(self, rows: list[dict], vectors: list[list[float]]) -> None:
        raise NotImplementedError

    def search(self, vector: list[float], character_id: str, top_k: int) -> list[tuple[dict, float]]:
        """返回 [(片段, 余弦相似度)]，**必须**在库层面按 character_id 过滤。"""
        raise NotImplementedError

    def count(self, character_id: str | None = None) -> int:
        raise NotImplementedError


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))  # 双方已 L2 归一化，点积即余弦


class JsonStore(Store):
    """把向量和片段存成一个 JSON 文件；小语料（几千片段）纯 Python 遍历足够快。"""

    name = "json"

    def __init__(self, path: str = config.JSON_STORE_FILE):
        self.path = path
        self._rows: list[dict] = []
        self._vecs: list[list[float]] = []
        self._load()

    def _load(self) -> None:
        if not os.path.isfile(self.path):
            return
        with open(self.path, encoding="utf-8") as f:
            data = json.load(f)
        self._rows = data.get("rows", [])
        self._vecs = data.get("vectors", [])

    def _save(self) -> None:
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"rows": self._rows, "vectors": self._vecs}, f, ensure_ascii=False)

    def add(self, rows: list[dict], vectors: list[list[float]]) -> None:
        # 幂等：同 chunk_id 覆盖，避免重复索引后召回翻倍
        index = {r.get("chunk_id"): i for i, r in enumerate(self._rows)}
        for row, vec in zip(rows, vectors):
            i = index.get(row.get("chunk_id"))
            if i is None:
                index[row["chunk_id"]] = len(self._rows)
                self._rows.append(row)
                self._vecs.append(vec)
            else:
                self._rows[i] = row
                self._vecs[i] = vec
        self._save()

    def search(self, vector: list[float], character_id: str, top_k: int) -> list[tuple[dict, float]]:
        scored = [
            (row, _cosine(vector, vec))
            for row, vec in zip(self._rows, self._vecs)
            if str(row.get("character_id")) == str(character_id)   # 物理隔离
        ]
        scored.sort(key=lambda x: x[1], reverse=True)
        return scored[:top_k]

    def count(self, character_id: str | None = None) -> int:
        if character_id is None:
            return len(self._rows)
        return sum(1 for r in self._rows if str(r.get("character_id")) == str(character_id))


class ChromaStore(Store):
    """Chroma PersistentClient：本地文件、免运维；2G 内存的机器也能跑。"""

    name = "chroma"

    def __init__(self, path: str = config.CHROMA_DIR, collection: str = config.COLLECTION_NAME):
        import chromadb  # 延迟导入

        self._client = chromadb.PersistentClient(path=path)
        self._col = self._client.get_or_create_collection(
            collection, metadata={"hnsw:space": "cosine"}
        )

    def add(self, rows: list[dict], vectors: list[list[float]]) -> None:
        if not rows:
            return
        self._col.upsert(
            ids=[r["chunk_id"] for r in rows],
            documents=[r["text"] for r in rows],
            embeddings=[list(map(float, v)) for v in vectors],
            metadatas=[{
                "character_id": str(r["character_id"]),
                "section": r.get("section", ""),
                "source": r.get("source", ""),
            } for r in rows],
        )

    def search(self, vector: list[float], character_id: str, top_k: int) -> list[tuple[dict, float]]:
        res = self._col.query(
            query_embeddings=[list(map(float, vector))],
            n_results=top_k,
            where={"character_id": str(character_id)},   # 物理隔离，别指望 prompt 里"请忽略"
            include=["documents", "metadatas", "distances"],
        )
        out: list[tuple[dict, float]] = []
        ids = (res.get("ids") or [[]])[0]
        docs = (res.get("documents") or [[]])[0]
        metas = (res.get("metadatas") or [[]])[0]
        dists = (res.get("distances") or [[]])[0]
        for i, cid in enumerate(ids):
            meta = metas[i] or {}
            out.append(({
                "chunk_id": cid,
                "character_id": meta.get("character_id", ""),
                "section": meta.get("section", ""),
                "text": docs[i],
                "source": meta.get("source", ""),
            }, 1.0 - float(dists[i])))      # cosine 距离 → 相似度
        return out

    def count(self, character_id: str | None = None) -> int:
        if character_id is None:
            return self._col.count()
        got = self._col.get(where={"character_id": str(character_id)}, include=[])
        return len(got.get("ids") or [])


def open_store(kind: str = "auto") -> Store:
    """kind: auto | chroma | json。auto 优先 Chroma，导入失败降级 JSON。"""
    if kind in ("chroma", "auto"):
        try:
            return ChromaStore()
        except Exception as exc:  # noqa: BLE001
            if kind == "chroma":
                raise RuntimeError(
                    f"打开 Chroma 失败（{type(exc).__name__}: {exc}）。请 pip install -r requirements.txt"
                ) from exc
            print(f"[store] Chroma 不可用（{type(exc).__name__}），降级为 JSON 向量库")
    return JsonStore()
