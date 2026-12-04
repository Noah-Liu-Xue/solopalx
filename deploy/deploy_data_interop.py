# -*- coding: utf-8 -*-
"""一次性部署脚本：上传后端源码 + 前端 dist + 迁移 SQL，远端编译部署。
路径全部硬编码在脚本内，避免 Git Bash 把 argv 里的 /tmp/... 转成 Windows 路径。"""
import base64
import os
import sys
import time

import paramiko

# 仓库根目录（脚本位于 <repo>/deploy/ 下）
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

HOST = "YOUR_SERVER_IP"
USER = "root"
PASSWORD = "<REDACTED_PASSWORD>"
CHUNK = 30000

LOCAL_BACKEND = os.path.join(_ROOT, "deploy/backend_app.tar.gz")
LOCAL_DIST = os.path.join(_ROOT, "deploy/dist.tar.gz")
LOCAL_SQL = os.path.join(_ROOT, "deploy/migrate_data_interop.sql")
REMOTE_BACKEND = "/tmp/backend_app.tar.gz"
REMOTE_DIST = "/tmp/dist.tar.gz"
REMOTE_SQL = "/tmp/migrate_data_interop.sql"


def connect():
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, port=22, username=USER, password=PASSWORD, timeout=30,
              banner_timeout=30, auth_timeout=30, allow_agent=False, look_for_keys=False)
    return c


def run(c, cmd, timeout=600):
    stdin, stdout, stderr = c.exec_command(cmd, timeout=timeout)
    out = stdout.read().decode("utf-8", "ignore")
    err = stderr.read().decode("utf-8", "ignore")
    rc = stdout.channel.recv_exit_status()
    return rc, out, err


def upload(c, local, remote):
    size = os.path.getsize(local)
    b64 = base64.b64encode(open(local, "rb").read()).decode()
    chunks = [b64[i:i + CHUNK] for i in range(0, len(b64), CHUNK)]
    print(f"upload {local} ({size}B) -> {remote}, {len(chunks)} chunks")
    run(c, "mkdir -p /tmp/uparts && rm -f /tmp/uparts/*")
    for i, ch in enumerate(chunks):
        part = f"/tmp/uparts/{i:04d}"
        cmd = "printf %%s '%s' > %s" % (ch, part)
        for attempt in range(1, 6):
            try:
                rc, out, err = run(c, cmd)
                if rc == 0:
                    break
            except Exception as e:
                print(f"chunk {i} attempt {attempt} error: {e}")
                time.sleep(2)
                c = connect()
        else:
            raise RuntimeError(f"chunk {i} failed")
    rc, out, err = run(c, "cat /tmp/uparts/* | base64 -d > %s && wc -c < %s" % (remote, remote))
    remote_size = int(out.strip())
    ok = remote_size == size
    print(f"remote_size={remote_size} expected={size} {'OK' if ok else 'MISMATCH'}")
    if not ok:
        sys.exit(2)
    run(c, "rm -rf /tmp/uparts")


def main():
    c = connect()
    try:
        upload(c, LOCAL_BACKEND, REMOTE_BACKEND)
        upload(c, LOCAL_DIST, REMOTE_DIST)
        upload(c, LOCAL_SQL, REMOTE_SQL)
        print("ALL UPLOADED")
    finally:
        c.close()


if __name__ == "__main__":
    main()
