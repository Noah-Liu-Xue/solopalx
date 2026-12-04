# -*- coding: utf-8 -*-
"""跨会话记忆召回的行为测试（纯函数，不连数据库）。

运行： python -B <PROJECT_ROOT>\backend\\tests\\test_group_memory_recall.py

覆盖：文本归一化 / 近似去重 / 话题词抽取 / 召回打分（相关性优先于新鲜度）
—— 最后一项正是「群聊聊完，私聊只记得一部分」的判定标准。
"""
import os
import sys
from datetime import datetime, timedelta, timezone

sys.dont_write_bytecode = True
os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
sys.path.insert(0, _TEST_ROOT)

from app.services.cross_session import (  # noqa: E402

_TEST_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    _norm_memory_text,
    _similar,
    _parse_keywords,
    _recall_score,
    SIMILARITY_THRESHOLD,
)

failures: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(("PASS  " if cond else "FAIL  ") + name + (f"  ({detail})" if detail else ""))
    if not cond:
        failures.append(name)


# ---------- 1. 归一化 ----------
check("归一化去标点/前缀", _norm_memory_text("群里，用户说了：下周三去上海出差！") == "说了下周三去上海出差",
      repr(_norm_memory_text("群里，用户说了：下周三去上海出差！")))
check("归一化去「群里」前缀", _norm_memory_text("群里约好周末看电影") == "约好周末看电影")
check("同义写法判定为同一件事",
      _similar(_norm_memory_text("群里用户说他下周三要去上海出差"),
               _norm_memory_text("用户下周三要去上海出差")) >= SIMILARITY_THRESHOLD)

# ---------- 2. 近似去重（防止同一件事占多个注入额度） ----------
a = _norm_memory_text("群里用户说他下周三要去上海出差")
b = _norm_memory_text("用户下周三要去上海出差")
c = _norm_memory_text("用户养了一只叫团子的猫")
check("近似重复能被识别", _similar(a, b) >= SIMILARITY_THRESHOLD, f"sim={_similar(a, b):.3f}")
check("不同事件不会被误杀", _similar(a, c) < SIMILARITY_THRESHOLD, f"sim={_similar(a, c):.3f}")
check("包含关系判定", _similar("约好周末一起看电影", "群里约好周末一起看电影然后吃饭") >= SIMILARITY_THRESHOLD)
check("超短文本不误判", _similar("你好", "你好像") == 0.0)

# ---------- 3. 话题关键词抽取 ----------
kws = _parse_keywords("我们明天去看电影吧，我请你吃火锅", "群里在聊火锅和电影")
check("抽到话题词", any("火锅" in k or "电影" in k for k in kws), str(kws))
check("停用词被过滤", "我们" not in kws and "什么" not in kws, str(kws))
check("空话题返回空", _parse_keywords(None, "") == [])

# ---------- 4. 召回打分：相关性 > 新鲜度（核心） ----------
now = datetime.now(timezone.utc)
old = now - timedelta(days=20)
recent = now - timedelta(minutes=10)

topic_kw = _parse_keywords("明天去看电影吗")
hit_old = _recall_score("群里约好了周末一起去看电影", _norm_memory_text("群里约好了周末一起去看电影"), topic_kw, 3, old, now)
miss_new = _recall_score("用户养了一只叫团子的猫", _norm_memory_text("用户养了一只叫团子的猫"), topic_kw, 3, recent, now)
check("话题相关的旧记忆 > 话题无关的新记忆", hit_old > miss_new, f"{hit_old:.2f} vs {miss_new:.2f}")

high = _recall_score("用户在群里答应了周末的约定", _norm_memory_text("用户在群里答应了周末的约定"), [], 5, recent, now)
low = _recall_score("用户喜欢蓝色", _norm_memory_text("用户喜欢蓝色"), [], 3, old, now)
check("无话题时高重要度+新鲜排前", high > low, f"{high:.2f} vs {low:.2f}")

very_old = _recall_score("很重要的事", _norm_memory_text("很重要的事"), [], 3, now - timedelta(days=365), now)
check("陈旧记忆仍保留存在感", very_old > 0.9, f"{very_old:.2f}")

print()
if failures:
    print(f"FAILED: {len(failures)} -> {failures}")
    sys.exit(1)
print("ALL PASS")
