# -*- coding: utf-8 -*-
"""SSH exec 通道分块上传：base64 切块 -> 每块一条 printf 命令 -> 远端拼接解码。
用法：python chunk_upload.py <本地文件> <远程文件路径>
"""
import base64
import os
import sys
import time
import paramiko

HOST = "YOUR_SERVER_IP"
PORT = 22
USER = "root"
PASSWORD = "<REDACTED_PASSWORD>"

CHUNK = 30_000  # base64 字符数/块


def connect():
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, port=PORT, username=USER, password=PASSWORD, timeout=30,
              banner_timeout=30, auth_timeout=30, allow_agent=False, look_for_keys=False)
    return c


def run(c, cmd, timeout=120):
    stdin, stdout, stderr = c.exec_command(cmd, timeout=timeout)
    out = stdout.read().decode("utf-8", "ignore")
    err = stderr.read().decode("utf-8", "ignore")
    rc = stdout.channel.recv_exit_status()
    return rc, out, err


def main():
    local, remote = sys.argv[1], sys.argv[2]
    size = os.path.getsize(local)
    b64 = base64.b64encode(open(local, "rb").read()).decode()
    chunks = [b64[i:i + CHUNK] for i in range(0, len(b64), CHUNK)]
    print(f"local={size}B b64={len(b64)}B chunks={len(chunks)}")

    c = connect()
    try:
        rc, out, err = run(c, "mkdir -p /tmp/uparts && rm -f /tmp/uparts/*")
        assert rc == 0, err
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
                    if not attempts_reconnect(c):
                        raise
            else:
                raise RuntimeError(f"chunk {i} failed after retries")
            print(f"chunk {i+1}/{len(chunks)} ok")

        # 校验并解码
        rc, out, err = run(c, "cat /tmp/uparts/* | base64 -d > %s && wc -c < %s" % (remote, remote))
        assert rc == 0, err
        remote_size = int(out.strip())
        print("remote_size", remote_size, "expected", size, "OK" if remote_size == size else "MISMATCH")
        if remote_size != size:
            sys.exit(2)
        run(c, "rm -rf /tmp/uparts")
    finally:
        c.close()


def attempts_reconnect(c):
    try:
        c.close()
    except Exception:
        pass
    for _ in range(3):
        try:
            nc = connect()
            # 用新连接替换：参数 c 无法直接替换，退化为返回 False 触发上层重试
            nc.close()
            return False
        except Exception:
            time.sleep(3)
    return False


if __name__ == "__main__":
    main()
