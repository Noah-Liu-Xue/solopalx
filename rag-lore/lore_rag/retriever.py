# -*- coding: utf-8 -*-
"""检索：候选召回 → 角色物理隔离 → 去重 → 截断到 top-k，全程异常可降级。

关键点（面试最常被追问的三条）
------------------------------
1. **隔离在库层做**：`store.search(..., character_id=...)` 里就过滤掉别的角色，
   而不是召回后再在 prompt 里写"请忽略其他角色的设定"——后者既不可靠也浪费预算。
2. **候选放宽、最终收窄**：先取 20 条候选（recall 优先），再截到 4 条（预算优先）；
   直接 top-4 召回会把"排名 5~8 但确实相关"的片段漏掉。
3. **异常必须降级**：向量库挂了/模型加载失败 → 返回空列表，上层只用人设卡继续对话，
   绝不能因为"锦上添花"的检索把主链路带崩。
"""
from __future__ import annotations

import json
import os

from . import config
from .chunker import build_chunks, iter_character_files
from .embedder import Embedder, get_embedder
from .store import Store, open_store


class LoreRetriever:
    def __init__(self, store: Store | None = None, embedder: Embedder | None = None,
                 top_k: int = config.TOP_K, candidates: int = config.RECALL_CANDIDATES,
                 rerank=None):
        self.store = store or open_store("auto")
        self.embedder = embedder or get_embedder("auto")
        self.top_k = top_k
        self.candidates = max(candidates, top_k)
        self.rerank = rerank          # 可选：Reranker 对象或 callable(query, [chunk]) -> 重排后的列表

    @property
    def rerank_name(self) -> str:
        if not self.rerank:
            return "none"
        return getattr(self.rerank, "name", "custom")

    # ---------------- 建库 ----------------
    def index_character(self, character_id: str, md_text: str, source: str = "") -> int:
        rows = build_chunks(md_text, character_id, source=source or f"character_{character_id}.md")
        if not rows:
            return 0
        vectors = self.embedder.encode([r["text"] for r in rows], is_query=False)
        self.store.add(rows, vectors)
        return len(rows)

    def index_dir(self, directory: str = config.CHARACTER_DIR) -> dict[str, int]:
        out: dict[str, int] = {}
        for cid, md in iter_character_files(directory):
            out[cid] = self.index_character(cid, md, source=f"character_{cid}.md")
        return out

    def export_chunks(self, path: str = config.CHUNKS_FILE,
                      directory: str = config.CHARACTER_DIR) -> int:
        """导出 JSONL（可提交进仓库，方便复现切分结果）。"""
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        n = 0
        with open(path, "w", encoding="utf-8") as f:
            for cid, md in iter_character_files(directory):
                for row in build_chunks(md, cid, source=f"character_{cid}.md"):
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")
                    n += 1
        return n

    # ---------------- 检索 ----------------
    def retrieve(self, character_id: str, query: str, top_k: int | None = None) -> list[dict]:
        k = top_k or self.top_k
        if not query or not str(query).strip():
            return []
        try:
            qv = self.embedder.encode([query], is_query=True)[0]
            hits = self.store.search(qv, character_id, max(self.candidates, k))
        except Exception as exc:  # noqa: BLE001 —— 检索失败不影响对话
            print(f"[retriever] 检索失败，降级为空结果：{type(exc).__name__}: {exc}")
            return []

        # 去重（同 chunk 或同文本只留最高分的一条）
        seen_id: set[str] = set()
        seen_text: set[str] = set()
        uniq: list[dict] = []
        for row, score in hits:
            cid = row.get("chunk_id", "")
            text = (row.get("text") or "").strip()
            if cid in seen_id or text in seen_text:
                continue
            seen_id.add(cid)
            seen_text.add(text)
            uniq.append({**row, "score": round(float(score), 4)})

        if self.rerank:
            try:
                # 既支持 Reranker 对象（有 .rerank），也支持裸函数——方便接第三方实现
                if hasattr(self.rerank, "rerank"):
                    uniq = list(self.rerank.rerank(query, uniq))
                else:
                    uniq = list(self.rerank(query, uniq))
            except Exception as exc:  # noqa: BLE001 —— 重排是锦上添花，失败退回向量序
                print(f"[retriever] 重排失败，沿用向量排序：{type(exc).__name__}: {exc}")

        return uniq[:k]

    def safe_retrieve(self, character_id: str, query: str, top_k: int | None = None) -> list[dict]:
        """对外统一入口：任何异常都返回 []，由 prompt_builder 走降级路径。"""
        try:
            return self.retrieve(character_id, query, top_k)
        except Exception as exc:  # noqa: BLE001
            print(f"[retriever] safe_retrieve 捕获异常：{type(exc).__name__}: {exc}")
            return []
