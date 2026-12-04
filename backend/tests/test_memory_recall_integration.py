# -*- coding: utf-8 -*-
"""集成测试：验证「记忆召回打分 + 语义向量」串联后的实际排序效果（不连数据库）。

运行： python -B <PROJECT_ROOT>\backend\\tests\\test_memory_recall_integration.py

模拟线上场景：用户刚在群里聊完（有若干条群事件记忆 + 若干条旧记忆），
切到私聊问「我们群里说好周末干嘛来着？」，检查相关记忆是否被排到注入窗口内。
"""
import asyncio
import os
import sys
from datetime import datetime, timedelta, timezone

sys.dont_write_bytecode = True
os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
sys.path.insert(0, _TEST_ROOT)

from app.services.cross_session import (  # noqa: E402

_TEST_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    _embedding_sims,
    _norm_memory_text,
    _parse_keywords,
    _recall_score,
)

failures: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(("PASS  " if cond else "FAIL  ") + name + (f"  ({detail})" if detail else ""))
    if not cond:
        failures.append(name)


now = datetime.now(timezone.utc)

# 模拟一屏记忆：(内容, importance, 多久以前)
memories = [
    ("群里约好周末一起去看电影，用户说他买票", 5, timedelta(minutes=8)),      # 目标（刚发生、重要）
    ("用户在群里说他下周三要去上海出差", 5, timedelta(minutes=6)),
    ("群里苏晚说自己不太喜欢下雨天", 4, timedelta(minutes=5)),
    ("用户养了一只叫团子的猫", 3, timedelta(days=30)),
    ("用户喜欢蓝色", 3, timedelta(days=40)),
    ("用户的公司离家很远", 3, timedelta(days=50)),
    ("用户喜欢喝乌龙茶", 3, timedelta(days=60)),
    ("用户周末常去打篮球", 3, timedelta(days=70)),
    ("用户不喜欢吃香菜", 3, timedelta(days=80)),
    ("用户有个妹妹在上高中", 3, timedelta(days=90)),
    ("用户最近在学吉他", 3, timedelta(days=100)),
    ("用户的生日是 3 月 12 日", 3, timedelta(days=110)),
]


def rank(topic: str, limit: int = 10) -> list[str]:
    """复刻 build_role_memories 的打分与排序（不含 DB 查询），返回被选中的记忆。"""
    keywords = _parse_keywords(topic, "")
    scored = []
    for content, importance, age in memories:
        norm = _norm_memory_text(content)
        scored.append((_recall_score(content, norm, keywords, importance, now - age, now), content, norm))
    scored.sort(key=lambda x: x[0], reverse=True)

    sims = asyncio.run(_embedding_sims(topic, [n for _, _, n in scored[:12]]))
    if sims:
        for idx, sim in enumerate(sims):
            if sim > 0:
                base, content, norm = scored[idx]
                scored[idx] = (base + 1.2 * sim, content, norm)
        scored.sort(key=lambda x: x[0], reverse=True)
    return [c for _, c, _ in scored[:limit]]


# 1) 关键词层就能命中的场景
topic = "我们群里说好周末干嘛来着？"
picked = rank(topic)
check("关键词命中：目标记忆进入前 10", "群里约好周末一起去看电影，用户说他买票" in picked,
      f"第 {picked.index('群里约好周末一起去看电影，用户说他买票') + 1} 位")
check("相关记忆排在无关旧记忆之前",
      picked.index("群里约好周末一起去看电影，用户说他买票") < picked.index("用户喜欢蓝色"))

# 2) 语义层：用户用同义改写提问（没有「周末/电影」这些字面词）
topic_syn = "下次出去玩的事定下来了没"
picked_syn = rank(topic_syn)
target = "群里约好周末一起去看电影，用户说他买票"
check("语义加成：同义提问仍能把目标拉进前 10", target in picked_syn,
      f"第 {picked_syn.index(target) + 1} 位")

# 3) 语义相似度数值符合 embedding 队员的标定
sims = asyncio.run(_embedding_sims(
    "我下周三要去上海出差",
    ["说他下周三要去上海出差", "用户养了一只叫团子的猫"],
))
check("批量相似度返回两条结果", sims is not None and len(sims) == 2, str(sims))
if sims:
    check("同义改写相似度 > 无关文本", sims[0] > sims[1], f"{sims[0]:.3f} vs {sims[1]:.3f}")
    check("同义改写命中合并阈值 0.86", sims[0] >= 0.86, f"{sims[0]:.3f}")

# 4) 空话题时不崩
check("空话题不崩", isinstance(rank(""), list))

print()
if failures:
    print(f"FAILED: {len(failures)} -> {failures}")
    sys.exit(1)
print("ALL PASS")
