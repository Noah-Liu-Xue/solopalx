# -*- coding: utf-8 -*-
"""品牌收尾：上传下载页新图标 + 服务器 .env 发件名改 SoloPalX + 页面校验。"""
import paramiko

HOST, PORT, USER, PASSWORD = "YOUR_SERVER_IP", 22, "root", "<REDACTED_PASSWORD>"
LOCAL_ICON = os.path.join(_ROOT, "_archive/solopalx_icons/icon-512.png")

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(HOST, port=PORT, username=USER, password=PASSWORD, timeout=30,
          banner_timeout=30, auth_timeout=30, allow_agent=False, look_for_keys=False)

sftp = c.open_sftp()
sftp.put(LOCAL_ICON, "/opt/solopalx/apk/icon-512.png")
st = sftp.stat("/opt/solopalx/apk/icon-512.png")
import os

# 仓库根目录（脚本位于 <repo>/deploy/ 下）
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
print("[OK] icon-512.png 上传:", os.path.getsize(LOCAL_ICON), "->", st.st_size, "bytes")

def run(cmd, timeout=60):
    _i, o, e = c.exec_command(cmd, timeout=timeout)
    out = o.read().decode("utf-8", "ignore")
    err = e.read().decode("utf-8", "ignore")
    return out, err

# .env 发件名（幂等替换）
out, _ = run(r"sed -i 's/^SMTP_FROM_NAME=.*/SMTP_FROM_NAME=SoloPalX/' /opt/solopalx/backend/.env && "
             r"grep -n '^SMTP_FROM_NAME=' /opt/solopalx/backend/.env")
print("[OK] .env:", out.strip())

# 下载页校验（页面文件本地已改，服务器上的由 deploy_apk 上传——若未重新上传则这里仍是旧文案）
out, _ = run("curl -s http://127.0.0.1/apk/ | grep -oE '<title>[^<]*</title>|<h1>[^<]*</h1>' | head -2")
print("[CHK] 下载页标题:", out.strip() or "(空)")

# 图标可访问性
out, _ = run("curl -s -o /dev/null -w 'icon HTTP %{http_code} %{size_download}B' http://127.0.0.1/apk/icon-512.png")
print("[CHK]", out.strip())

c.close()
print("BRAND_PUSH_DONE")
