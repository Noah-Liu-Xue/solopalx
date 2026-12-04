# -*- coding: utf-8 -*-
"""background constants."""
from __future__ import annotations

# ---- 切分 ----
CHUNK_MAX_CHARS = 300      # 单片段最大字符数（中文按字符切，稳定且不依赖 tokenizer）
CHUNK_OVERLAP = 50         # 相邻片段重叠字符数（保住跨段的指代与因果）

# ---- 召回 ----
RECALL_CANDIDATES = 20     # 先粗排候选数
TOP_K = 4                  # 最终注入片段数
DEDUP_SIM = 0.92           # 片段间去重阈值（余弦）

# ---- 上下文预算（单位：估算 token）----
BUDGET_BASE_CARD = 150     # 角色基础卡（身份/性格/口癖，固定不变，可缓存）
BUDGET_LORE = 500          # 检索到的设定片段
BUDGET_HISTORY = 2000      # 最近对话历史
BUDGET_OUTPUT = 1400       # 输出预留
BUDGET_TOTAL = 4096        # 单轮总预算（4096 = 项目实际使用的值）

# ---- 路径 ----
DATA_DIR = "data"
CHARACTER_DIR = "data/characters"
CHUNKS_FILE = "data/chunks.jsonl"
QUESTIONS_FILE = "eval/questions.jsonl"
JSON_STORE_FILE = "data/store.json"
CHROMA_DIR = "data/chroma_db"

COLLECTION_NAME = "character_lore"
