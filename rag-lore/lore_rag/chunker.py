# -*- coding: utf-8 -*-
"""切分：按 Markdown 的小节（## 标题）分段，再在段内按句切，控制长度与重叠。

设计取舍
--------
* 按**字符数**切而不是 token 数：中文里 1 字符≈1 token 的波动远小于英文，
  且不引入 tokenizer 依赖；换英文角色时把 CHUNK_MAX_CHARS 调大即可。
* 边界优先落在**句子**上（。！？；换行），绝不把一句话切成两半——
  半句话的向量会漂移到无关语义，检索时最容易"看起来相关其实答不上"。
* 相邻片段**重叠** 50 字：中文的人称代词与因果常常跨句，
  重叠能保住"她/这件事"的指代对象。
"""
from __future__ import annotations

import re
from typing import Iterable

from . import config

SECTION_RE = re.compile(r"^##\s+(.+?)\s*$", re.M)
SENT_END_RE = re.compile(r"(?<=[。！？；!?;])")


# 文档一级标题（`# 沈知微`）只是文件名的另一种写法，不该成为可检索内容——
# 否则每个角色都会多出一条「概述」片段，召回时白占预算还带噪声。
H1_RE = re.compile(r"\A\s*#\s+.+?\n", re.M)


def split_sections(md: str) -> list[tuple[str, str]]:
    """拆成 [(小节名, 正文)]；去掉 H1 标题后，首个 `##` 之前的内容归入「概述」。"""
    md = H1_RE.sub("", md, count=1)
    matches = list(SECTION_RE.finditer(md))
    if not matches:
        return [("概述", md.strip())]
    out: list[tuple[str, str]] = []
    head = md[: matches[0].start()].strip()
    if head:
        out.append(("概述", head))
    for i, m in enumerate(matches):
        title = m.group(1).strip()
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(md)
        body = md[start:end].strip()
        if body:
            out.append((title, body))
    return out


def _sentences(text: str) -> list[str]:
    """按句末标点切句，保留标点；过长（> max_chars）的句子再按逗号降级切。"""
    parts = [s for s in SENT_END_RE.split(text) if s and s.strip()]
    out: list[str] = []
    for p in parts:
        if len(p) <= config.CHUNK_MAX_CHARS:
            out.append(p)
        else:  # 兜底：超长句按逗号切，避免单句就超预算
            buf = ""
            for piece in re.split(r"(?<=[，,、：:])", p):
                if len(buf) + len(piece) <= config.CHUNK_MAX_CHARS:
                    buf += piece
                else:
                    if buf:
                        out.append(buf)
                    buf = piece
            if buf:
                out.append(buf)
    return out


def chunk_text(text: str, max_chars: int = config.CHUNK_MAX_CHARS,
               overlap: int = config.CHUNK_OVERLAP) -> list[str]:
    """段落内按句累积成片段，相邻片段保留 overlap 字符的尾部作为重叠。"""
    sents = _sentences(text.replace("\r\n", "\n"))
    chunks: list[str] = []
    buf: list[str] = []
    size = 0
    for s in sents:
        s = s.strip()
        if not s:
            continue
        if size + len(s) > max_chars and buf:
            chunks.append("".join(buf).strip())
            # 用尾部若干句做重叠
            tail: list[str] = []
            tail_len = 0
            for prev in reversed(buf):
                if tail_len + len(prev) > overlap:
                    break
                tail.insert(0, prev)
                tail_len += len(prev)
            buf, size = tail, tail_len
        buf.append(s)
        size += len(s)
    if buf:
        chunks.append("".join(buf).strip())
    return [c for c in chunks if len(c) >= 10]      # 丢掉过短碎片（标题残片等）


def build_chunks(md: str, character_id: str, source: str = "",
                 max_chars: int = config.CHUNK_MAX_CHARS,
                 overlap: int = config.CHUNK_OVERLAP) -> list[dict]:
    """生成可直接入库的片段列表（每行自带 chunk_id / character_id / section）。"""
    rows: list[dict] = []
    for section, body in split_sections(md):
        for i, text in enumerate(chunk_text(body, max_chars, overlap)):
            rows.append({
                "chunk_id": f"{character_id}::{section}::{i}",
                "character_id": str(character_id),
                "section": section,
                "text": text,
                "source": source,
            })
    return rows


def iter_character_files(directory: str = config.CHARACTER_DIR) -> Iterable[tuple[str, str]]:
    """(character_id, 文件内容)；文件名约定 character_<id>.md。"""
    import os

    for name in sorted(os.listdir(directory)):
        if not name.startswith("character_") or not name.endswith(".md"):
            continue
        cid = name[len("character_"):-len(".md")]
        with open(os.path.join(directory, name), encoding="utf-8") as f:
            yield cid, f.read()
