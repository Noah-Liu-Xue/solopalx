# -*- coding: utf-8 -*-
"""角色长期设定检索（RAG）。

一条链路：
    Markdown 人设 → 按小节/句子切分（带重叠）→ 向量化 → 按 character_id 隔离入库
    → 每轮按用户输入检索 top-k → 按预算注入 system prompt → 检索不可用时降级为纯人设卡
"""
from .chunker import build_chunks, chunk_text, split_sections
from .embedder import BGEEmbedder, HashEmbedder, get_embedder
from .prompt_builder import build_prompt, estimate_tokens, format_report
from .reranker import BGEReranker, KeywordReranker, get_reranker
from .retriever import LoreRetriever
from .store import ChromaStore, JsonStore, open_store

__version__ = "0.1.0"
__all__ = [
    "LoreRetriever", "build_chunks", "chunk_text", "split_sections",
    "get_embedder", "BGEEmbedder", "HashEmbedder",
    "open_store", "ChromaStore", "JsonStore",
    "get_reranker", "BGEReranker", "KeywordReranker",
    "build_prompt", "estimate_tokens", "format_report",
]
