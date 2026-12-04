# -*- coding: utf-8 -*-
"""通过 SSH exec 通道（cat > file）上传文件，绕开 SFTP 子系统。
用法：python upload_dist.py <本地文件> <远程路径>
"""
import sys
import paramiko

HOST = "YOUR_SERVER_IP"
PORT = 22
USER = "root"
PASSWORD = "<REDACTED_PASSWORD>"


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


def upload_stream(c, local, remote):
    data = open(local, "rb").read()
    stdin, stdout, stderr = c.exec_command("cat > '%s'" % remote, timeout=120)
    stdin.write(data)
    stdin.channel.shutdown_write()
    rc = stdout.channel.recv_exit_status()
    err = stderr.read().decode("utf-8", "ignore")
    return rc, err


if __name__ == "__main__":
    local, remote = sys.argv[1], sys.argv[2]
    c = connect()
    try:
        rc, err = upload_stream(c, local, remote)
        print("UPLOAD_RC", rc, err.strip())
        if rc != 0:
            sys.exit(1)
    finally:
        c.close()
