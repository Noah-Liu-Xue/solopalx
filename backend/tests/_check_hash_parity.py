# -*- coding: utf-8 -*-
"""一次性的跨模块口径核对（Lead 用，非常规测试）。

运行： python -B <PROJECT_ROOT>\backend\\tests\\_check_hash_parity.py
"""
import os
import sys

sys.path.insert(0, _TEST_ROOT)
sys.dont_write_bytecode = True

from app.services.cross_session import _norm_memory_text as app_norm, content_fingerprint as app_fp
from migrate import norm_memory_text as mig_norm, memory_content_hash as mig_hash

_TEST_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

samples = [
    "群里，用户说了：下周三去上海出差！",
    "AI角色苏晚：我不太喜欢下雨天～～",
    "群里约好周末看电影。",
    "  用户 喜欢 蓝色  ",
    "纯标点：，。！？",
    "群里用户说他下周三要去上海出差",
    "用户养了一只叫团子的猫",
]
ok = True
for s in samples:
    if app_norm(s) != mig_norm(s):
        ok = False
        print("  NORM MISMATCH", repr(s), "| app=", repr(app_norm(s)), "| mig=", repr(mig_norm(s)))
    if app_fp(s) != mig_hash(s):
        ok = False
        print("  HASH MISMATCH", repr(s), "| app=", app_fp(s), "| mig=", mig_hash(s))
print("归一化/指纹口径 cross_session == migrate :", ok)

empty_norm = app_norm("，。！？")
print("空归一化内容: app_norm ->", repr(empty_norm), "| app fingerprint ->", repr(app_fp("，。！？")))
print("同一内容两次指纹是否一致:", app_fp(samples[0]) == app_fp(samples[0]))
print("不同内容指纹是否不同:", app_fp("用户喜欢蓝色") != app_fp("用户喜欢红色"))

src = open(os.path.join(_TEST_ROOT, "app/services/cross_session.py")), encoding="utf-8").read()
print("RoleMemory 写入点数量:", src.count("db.add(RoleMemory("), "| 带 content_hash:", "content_hash=fingerprint" in src)
print("IntegrityError 兜底:", "except IntegrityError" in src)

sys.exit(0 if ok else 1)
