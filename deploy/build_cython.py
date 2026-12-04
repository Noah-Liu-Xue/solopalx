# -*- coding: utf-8 -*-
"""分层编译：把 app 下「可安全编译」的层编译成 .so，保护核心业务逻辑。

关键结论（实测验证）：
- 不可编译层（保留 .py）：routers/、websocket/、models/。
  * routers/websocket：大量使用 FastAPI 的 Query/Depends/Body 等依赖注入默认值，
    Cython 编译会破坏 inspect.signature 对它们的识别，报 "Expected int, got Query"。
  * models/：SQLAlchemy 2.0 的 Mapped[Optional[...]] 注解需运行时 eval，Cython 3.x
    会优化掉 typing.Optional 的运行时引用，导致启动崩溃
    "Could not interpret annotation Mapped[Optional[str]]"。
- 可编译层（转 .so）：services/（核心机密：chat_service、delegation_service、
  story_service、director_service 等人设/记忆/提示词/决策算法）、schemas/、
  utils/、middleware/，以及顶层 config.py/database.py/dependencies.py/main.py。

在服务器 venv 运行：/opt/solopalx/backend/venv/bin/python build_cython.py

用法：
  python build_cython.py compile   # 编译可编译层 -> .so（源码保留，.so 与 .py 同级）
  python build_cython.py clean     # 删除已编译层的 .py 源码（只留 .so），routers/websocket 不删
"""
import os
import sys
import shutil
from pathlib import Path

from setuptools import setup, Extension
from Cython.Build import cythonize

APP_DIR = Path(__file__).resolve().parent / "app"

# 保留 .py 的层（FastAPI 依赖注入层 + SQLAlchemy 模型层，编译会破坏路由签名 / Mapped 注解解析）
# - routers/websocket：大量使用 FastAPI 的 Query/Depends/Body 依赖注入默认值，
#   Cython 编译会破坏 inspect.signature 对它们的识别。
# - models/：SQLAlchemy 2.0 的 Mapped[Optional[...]] 注解需在运行时从模块 __dict__ eval，
#   Cython 3.x 会把 from typing import Optional 当作纯类型注解优化掉，导致
#   "Could not interpret annotation Mapped[Optional[str]]" 启动崩溃。
KEEP_PY_DIRS = {"routers", "websocket", "models"}


def collect_targets(only: list[str] | None = None) -> list[str]:
    """收集「可编译」的 .py 文件，返回相对 app 的路径列表（排除 routers/websocket）。

    only 非空时只保留这些文件（支持 `app/services/x.py` 或 `services/x.py` 两种写法）——
    用于「只改了一个文件」的增量部署：全量编译实测约 11 分钟（clean 会清掉 cython_build
    中间目录，所有 .c 都要重新生成），单文件只要几十秒。
    """
    targets = []
    for root, _dirs, files in os.walk(APP_DIR):
        rel_root = Path(root).relative_to(APP_DIR)
        # 跳过保留层
        if rel_root.parts and rel_root.parts[0] in KEEP_PY_DIRS:
            continue
        # 跳过 __pycache__
        if "__pycache__" in rel_root.parts:
            continue
        for f in files:
            if f.endswith(".py"):
                rel = (Path(root) / f).relative_to(APP_DIR)
                targets.append(str(rel))
    targets = sorted(targets)
    if only:
        wanted = set()
        for o in only:
            o = str(o).replace("\\", "/").lstrip("/")
            if o.startswith("app/"):
                o = o[4:]
            wanted.add(o)
        got = {t.replace(os.sep, "/") for t in targets}
        missing = wanted - got
        if missing:
            print(f"⚠️ 指定的文件不在可编译层/不存在：{sorted(missing)}")
        targets = [t for t in targets if t.replace(os.sep, "/") in wanted]
    return targets


def build(only: list[str] | None = None) -> None:
    py_files = collect_targets(only)
    if only and not py_files:
        print("❌ 指定的文件一个都没匹配到，拒绝执行空编译")
        sys.exit(1)
    print(f"将编译 {len(py_files)} 个 .py 文件（排除 {KEEP_PY_DIRS} 层）")
    for p in py_files:
        print("  -", p)
    extensions = [
        Extension(f"app.{p[:-3].replace(os.sep, '.')}", [str(APP_DIR / p)])
        for p in py_files
    ]
    setup(
        name="solopalx_backend",
        ext_modules=cythonize(
            extensions,
            nthreads=os.cpu_count() or 4,
            compiler_directives={
                "language_level": 3,
                # ⚠️ 必须关闭 PEP-484 注解类型推断：Cython 3 默认 annotation_typing=True，
                # 会把 `room_id: int` 这类注解【真正编译成 C 类型】，一旦运行时传入 None
                # （如 Optional 语义的参数恰好为 None）就抛
                # "TypeError: must be real number, not NoneType"，
                # 且因异常发生在 C 层、traceback 不显示行号，极难定位。
                # 关闭后注解只作文档，参数一律按 Python 对象处理。
                "annotation_typing": False,
                # binding + embedsignature：让 FastAPI 的 inspect.signature 能读到函数签名，
                # 否则路由层（即使保留 .py）import 时也会因缺签名报错。
                "binding": True,
                "embedsignature": True,
                "linetrace": False,
                "emit_code_comments": False,
            },
            build_dir=str(Path(__file__).resolve().parent / "cython_build"),
        ),
        script_args=["build_ext", "--inplace"],
    )
    print("\n编译完成。可编译层已生成 .so。")
    print(f"下一步：确认服务正常后，运行 `python build_cython.py clean` 删除可编译层的 .py 源码。")


def clean() -> None:
    """删除「可编译层」的 .py 源码（保留 .so），routers/websocket 层不动。"""
    removed = []
    for root, _dirs, files in os.walk(APP_DIR):
        rel_root = Path(root).relative_to(APP_DIR)
        if rel_root.parts and rel_root.parts[0] in KEEP_PY_DIRS:
            continue
        if "__pycache__" in rel_root.parts:
            continue
        for f in files:
            if f.endswith(".py"):
                p = Path(root) / f
                p.unlink()
                removed.append(str(p.relative_to(APP_DIR)))
    print(f"已删除 {len(removed)} 个 .py 源码（保留 routers/websocket 层）")
    for r in removed:
        print("  rm", r)
    build_dir = Path(__file__).resolve().parent / "cython_build"
    if build_dir.exists():
        shutil.rmtree(build_dir, ignore_errors=True)
        print("已清理 cython_build 中间目录")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "compile"
    if cmd == "compile":
        # 允许 `python build_cython.py compile app/services/x.py [..]` 做增量编译
        build(sys.argv[2:] or None)
    elif cmd == "clean":
        clean()
    else:
        print("用法: python build_cython.py [compile [文件...]|clean]")
        sys.exit(1)
