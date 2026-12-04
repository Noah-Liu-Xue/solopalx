# -*- coding: utf-8 -*-
"""后端部署中断后的状态诊断（只读）：服务状态 / 编译产物 mtime / 源码残留 / 是否仍在编译。"""
import paramiko

HOST, PORT, USER, PASSWORD = "YOUR_SERVER_IP", 22, "root", "<REDACTED_PASSWORD>"
B = "/opt/solopalx/backend"

CMDS = [
    "systemctl is-active solopalx",
    "systemctl show solopalx -p ExecMainStartTimestamp --value",
    f"ls -la --time-style=+%H:%M:%S {B}/app/services/*.so 2>/dev/null | awk '{{print $6, $7}}'",
    f"ls -la --time-style=+%H:%M:%S {B}/app/utils/*.so 2>/dev/null | awk '{{print $6, $7}}'",
    f"ls {B}/app/services/*.py 2>/dev/null | head -20",
    f"ls {B}/app/utils/*.py 2>/dev/null",
    "ps -eo pid,etime,cmd | grep -E 'build_cython|cc1|gcc|cython' | grep -v grep | head -20",
    f"ls -la {B}/build_cython.py 2>/dev/null",
    f"ls -la --time-style=+%H:%M:%S {B}/cython_build 2>/dev/null | head -3",
    "date",
]

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(HOST, port=PORT, username=USER, password=PASSWORD, timeout=30,
          banner_timeout=30, auth_timeout=30, allow_agent=False, look_for_keys=False)
for cmd in CMDS:
    _i, o, e = c.exec_command(cmd, timeout=60)
    out = o.read().decode("utf-8", "ignore").strip()
    err = e.read().decode("utf-8", "ignore").strip()
    print(f"$ {cmd}\n{out or err or '(empty)'}\n")
c.close()
