# -*- coding: utf-8 -*-
"""服务器不可达时的守候脚本：轮询 SSH 端口，一通就自动完成本次增量部署。

背景：2026-10-05 23:39 起 YOUR_SERVER_IP 的 22/80/443/888/8888 全部连接超时
（本机出网正常，tracert 显示路由在中国移动骨干后消失）→ 判定为服务器侧不可达。
本次待部署的改动已在本地验证通过，只是缺「上传+编译+重启」这一步。

用法（Git Bash）：
    MSYS_NO_PATHCONV=1 <deploy venv python> deploy/_watch_and_deploy.py [守候分钟数，默认 15]

退出码：0=部署成功；1=部署失败（脚本自身会回滚 .so）；2=守候超时仍未恢复（未做任何改动）。
"""
import os
import socket
import subprocess
import sys
import time

HOST, PORT = "YOUR_SERVER_IP", 22
FILES = [
    "app/services/deepseek_client.py",   # 可编译：空正文重试上限 8192
    "app/services/delegation_service.py",  # 可编译：失败不落库
    "app/websocket/handler.py",           # 保留层：主聊天基础预算 4096
]
DEADLINE_MIN = float(sys.argv[1]) if len(sys.argv) > 1 else 15.0
DEPLOY_DIR = os.path.dirname(os.path.abspath(__file__))
POLL_SECONDS = 45


def reachable(timeout: float = 6.0) -> bool:
    try:
        s = socket.create_connection((HOST, PORT), timeout=timeout)
        s.close()
        return True
    except Exception:
        return False


def main() -> int:
    t0 = time.time()
    attempt = 0
    while time.time() - t0 < DEADLINE_MIN * 60:
        attempt += 1
        if reachable():
            mins = (time.time() - t0) / 60
            print("[watch] 第 %d 次探测：%s:%s 已可达（等待 %.1f 分钟），开始部署" % (attempt, HOST, PORT, mins))
            env = dict(os.environ, MSYS_NO_PATHCONV="1")
            p = subprocess.run(
                [sys.executable, os.path.join(DEPLOY_DIR, "deploy_backend.py"), *FILES],
                cwd=DEPLOY_DIR, env=env, capture_output=True, text=True, timeout=1800,
            )
            print(p.stdout[-3000:])
            if p.stderr.strip():
                print("STDERR:", p.stderr[-800:])
            print("WATCH_DEPLOY_DONE rc=%s" % p.returncode)
            return 0 if p.returncode == 0 else 1
        time.sleep(POLL_SECONDS)
    print("[watch] %.0f 分钟内 %s 仍不可达，放弃（未做任何改动）" % (DEADLINE_MIN, HOST))
    print("WATCH_DEPLOY_TIMEOUT")
    return 2


if __name__ == "__main__":
    sys.exit(main())
