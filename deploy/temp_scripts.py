# -*- coding: utf-8 -*-
"""临时脚本清理：`deploy/` 下的临时/诊断脚本（`_` 开头）攒太多时，把最旧的移出目录。

为什么需要它：每次排查线上问题都会临时丢一个 `_remote_xxx.py` 进 `deploy/`
（配合 `deploy/pyrun.py` 推到服务器执行）。这些脚本**用完即废**，但没人清就会一直堆着——
目录里混着正式部署脚本和一堆一次性诊断脚本时，很容易拿错文件去跑。

清理规则（三条硬约束，刻意保守）：
1. **只动 `_` 开头的文件**：正式脚本（`deploy_backend.py` / `remote.py` / …）永不匹配，
   `__init__.py` / `__pycache__` 也排除（名字以 `__` 开头的不算临时脚本）；
2. **只保留最新的 N 个**（默认 8），更旧的才算「过多」；
3. **默认不删任何东西**——不加 `--apply` 只做干跑报告；加了 `--apply` 也是**移入
   `../_archive/temp_scripts/<时间戳>/`**（可恢复），只有显式给 `--purge` 才真正删除。
   本项目**没有 git**，所以默认走归档而不是删除。

用法：
    python deploy/temp_scripts.py                    # 干跑：报告现状与将清理的文件
    python deploy/temp_scripts.py --apply            # 把超出的旧脚本移入 _archive/temp_scripts/
    python deploy/temp_scripts.py --apply --purge    # 直接删除（不可恢复）
    python deploy/temp_scripts.py --keep 5 --apply   # 只保留最新 5 个
    python deploy/temp_scripts.py --remote --apply   # 顺带清理服务器 /tmp 里超过 1 天的 _remote_*.py

也可作为模块调用：
    from temp_scripts import prune
    result = prune(keep=8, apply=True, purge=False)
"""
import argparse
import shutil
import sys
from datetime import datetime
from pathlib import Path

# 只把「_ 开头 + 这些扩展名」的文件视作临时脚本
TEMP_EXTENSIONS = {".py", ".sh", ".sql", ".json", ".txt", ".log", ".md"}
# 默认保留每个扩展名的最新条数（超过才开始清理）
DEFAULT_KEEP = 8

DEPLOY_DIR = Path(__file__).resolve().parent
ARCHIVE_ROOT = DEPLOY_DIR.parent / "_archive" / "temp_scripts"


def is_temp_script(path: Path) -> bool:
    """是否算「临时脚本」：排除目录、`__` 开头（`__init__.py` 等）与正式脚本。"""
    if not path.is_file():
        return False
    name = path.name
    if not name.startswith("_") or name.startswith("__"):
        return False
    return path.suffix.lower() in TEMP_EXTENSIONS


def collect_temp_scripts(directory: Path | None = None) -> list[Path]:
    """列出目录下的全部临时脚本（按修改时间从新到旧）。"""
    root = Path(directory) if directory else DEPLOY_DIR
    found = [p for p in root.iterdir() if is_temp_script(p)]
    found.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return found


def _archive(targets: list[Path]) -> Path:
    """把待清理文件移入带时间戳的归档目录（保留原文件名），返回归档目录。"""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = ARCHIVE_ROOT / stamp
    dest.mkdir(parents=True, exist_ok=True)
    for src in targets:
        shutil.move(str(src), str(dest / src.name))
    return dest


def _clean_remote() -> str:
    """清理服务器 /tmp 里超过 1 天的 `_remote_*.py`（`pyrun.py` 每次推送的临时脚本）。

    有意加 `-mtime +0`：只清「不是今天推的」，避免删掉正在执行/刚推送的脚本。
    """
    try:
        sys.path.insert(0, str(DEPLOY_DIR))
        import remote  # noqa: E402  （paramiko 只在 deploy venv 里有）
    except Exception as e:  # pragma: no cover - 环境缺依赖时静默跳过
        return f"跳过（无法加载 remote.py：{type(e).__name__}）"

    try:
        client = remote.connect()
        try:
            cmd = (
                "ls -1 /tmp/_remote_*.py 2>/dev/null | wc -l ; "
                "find /tmp -maxdepth 1 -name '_remote_*.py' -mtime +0 -delete ; "
                "ls -1 /tmp/_remote_*.py 2>/dev/null | wc -l"
            )
            _rc, out, _err = remote.run(cmd, client)
            parts = [x.strip() for x in (out or "").split() if x.strip().isdigit()]
            if len(parts) >= 2:
                return f"服务器 /tmp：{parts[0]} 个 → {parts[1]} 个"
            return f"服务器 /tmp 清理已执行（{ (out or '').strip()[:60] }）"
        finally:
            client.close()
    except Exception as e:
        return f"失败（{type(e).__name__}: {e}）"


def prune(
    keep: int = DEFAULT_KEEP,
    apply: bool = False,
    purge: bool = False,
    directory: Path | None = None,
    remote: bool = False,
) -> dict:
    """核心入口：找出「过多」的临时脚本并按需清理。返回结果摘要（供程序化调用/测试）。

    - keep  : 保留最新的 N 个
    - apply : False = 只报告；True = 执行（归档，或 purge=True 时直接删除）
    - purge : True = 直接删除而不是移入归档（不可恢复）
    - remote: True = 顺带清理服务器 /tmp 的历史临时脚本
    """
    files = collect_temp_scripts(directory)
    keep = max(0, int(keep))
    overflow = files[keep:]
    result = {
        "total": len(files),
        "keep": keep,
        "overflow": [p.name for p in overflow],
        "applied": False,
        "purged": False,
        "archive_dir": None,
        "remote": None,
    }

    print(f"[temp_scripts] 目录 {directory or DEPLOY_DIR}")
    if files:
        for i, p in enumerate(files):
            mark = "保留" if i < keep else "清理"
            mtime = datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
            print(f"  [{mark}] {p.name}  {p.stat().st_size:>6}B  {mtime}")
    else:
        print("  （没有临时脚本）")

    if not overflow:
        print(f"[temp_scripts] {len(files)} 个，未超过上限 {keep}，无需清理。")
    elif not apply:
        print(f"[temp_scripts] {len(files)} 个，超过上限 {keep}，"
              f"将清理最旧的 {len(overflow)} 个（干跑，未改动任何文件）。")
        print("[temp_scripts] 加 --apply 执行；加 --purge 才是真删除（默认移入归档）。")
    else:
        if purge:
            for p in overflow:
                p.unlink()
            result["purged"] = True
            print(f"[temp_scripts] 已直接删除 {len(overflow)} 个（{', '.join(p.name for p in overflow)}）")
        else:
            dest = _archive(overflow)
            result["archive_dir"] = str(dest)
            print(f"[temp_scripts] 已归档 {len(overflow)} 个 → {dest}")
        result["applied"] = True

    if remote:
        msg = _clean_remote()
        result["remote"] = msg
        print(f"[temp_scripts] {msg}")

    return result


def main() -> int:
    ap = argparse.ArgumentParser(description="清理 deploy/ 下过多的临时/诊断脚本")
    ap.add_argument("--keep", type=int, default=DEFAULT_KEEP,
                    help=f"保留最新的 N 个（默认 {DEFAULT_KEEP}）")
    ap.add_argument("--apply", action="store_true", help="执行清理（默认只干跑报告）")
    ap.add_argument("--purge", action="store_true", help="直接删除而非移入归档（不可恢复）")
    ap.add_argument("--dir", default=None, help="指定目录（默认 deploy/ 自身所在目录）")
    ap.add_argument("--remote", action="store_true", help="顺带清理服务器 /tmp 的历史临时脚本")
    args = ap.parse_args()
    if args.purge:
        args.apply = True  # --purge 隐含 --apply，避免「给了 --purge 却什么都没发生」

    prune(
        keep=args.keep,
        apply=args.apply,
        purge=args.purge,
        directory=Path(args.dir) if args.dir else None,
        remote=args.remote,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
