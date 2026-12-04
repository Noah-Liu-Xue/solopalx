# -*- coding: utf-8 -*-
"""服务器 -> 本地 MySQL 全量镜像同步脚本（服务器为源，本地为备份）。
用法：python sync.py
依赖：paramiko（SSH）、pymysql（本地库），均已装在 deploy venv。
"""
import sys
import paramiko
import pymysql
from pymysql.constants import CLIENT

SERVER_HOST = "YOUR_SERVER_IP"
SERVER_PORT = 22
SERVER_USER = "root"
SERVER_PW = "<REDACTED_PASSWORD>"

SERVER_DB_PW = "be231247c8b96c1d"
SERVER_DB = "ai_gf"

LOCAL_HOST = "127.0.0.1"
LOCAL_PORT = 3306
LOCAL_USER = "root"
LOCAL_PW = "123456"
LOCAL_DB = "ai_gf"


def dump_from_server():
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(SERVER_HOST, port=SERVER_PORT, username=SERVER_USER, password=SERVER_PW,
              timeout=30, banner_timeout=30, auth_timeout=30, allow_agent=False, look_for_keys=False)
    cmd = ("mysqldump -uroot -p'%s' --single-transaction --skip-lock-tables "
           "--skip-comments --no-tablespaces --set-gtid-purged=OFF %s" % (SERVER_DB_PW, SERVER_DB))
    stdin, stdout, stderr = c.exec_command(cmd, timeout=180)
    dump = stdout.read().decode("utf-8", "ignore")
    err = stderr.read().decode("utf-8", "ignore")
    rc = stdout.channel.recv_exit_status()
    c.close()
    if rc != 0:
        raise RuntimeError("mysqldump 失败: " + err.strip())
    return dump


def apply_to_local(dump):
    conn = pymysql.connect(host=LOCAL_HOST, port=LOCAL_PORT, user=LOCAL_USER,
                           password=LOCAL_PW, database=LOCAL_DB, charset="utf8mb4",
                           client_flag=CLIENT.MULTI_STATEMENTS, connect_timeout=10)
    try:
        cur = conn.cursor()
        cur.execute(dump)
        while cur.nextset():
            pass
        conn.commit()
    finally:
        conn.close()


if __name__ == "__main__":
    try:
        dump = dump_from_server()
        apply_to_local(dump)
        print("SYNC_OK bytes=%d" % len(dump))
    except Exception as e:
        print("SYNC_FAIL %s: %s" % (type(e).__name__, e))
        sys.exit(1)
