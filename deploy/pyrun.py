"""把本地 Py 脚本 base64 推到服务器并用 venv python 执行（避免多层引号/换行被 shell 吃掉）。

用法：
    python deploy/pyrun.py <local_py_path> [remote_py_path]
"""
import os
import base64
import sys

sys.path.insert(0, os.path.join(_ROOT, "deploy"))
import remote  # noqa: E402

# 仓库根目录（脚本位于 <repo>/deploy/ 下）
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main():
    local = sys.argv[1]
    remote_path = sys.argv[2] if len(sys.argv) > 2 else "/tmp/_remote_run.py"
    with open(local, "rb") as f:
        b64 = base64.b64encode(f.read()).decode("ascii")

    c = remote.connect()
    try:
        # 分块 echo 长度可控（单条命令过长会被 SSH 拒绝），这里脚本都不大，直接一次写
        rc, out, err = remote.run(
            "echo %s | base64 -d > %s && wc -c %s" % (b64, remote_path, remote_path), c
        )
        print("UPLOAD rc=%s %s %s" % (rc, out.strip(), err.strip()))
        rc, out, err = remote.run(
            "cd /opt/solopalx/backend && venv/bin/python %s" % remote_path, c
        )
        print("RUN rc=%s" % rc)
        print((out or "")[-4000:])
        if err:
            print("STDERR:", err[-1500:])
    finally:
        c.close()


if __name__ == "__main__":
    main()
