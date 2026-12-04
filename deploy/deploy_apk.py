# -*- coding: utf-8 -*-
"""一键发布 APK 到服务器下载页。

做四件事：
1. 上传 APK → /opt/solopalx/apk/app.apk（备份最近一版，自动清理更早的备份）
2. 写 /opt/solopalx/apk/version.json（版本 / 日期 / 体积 / sha256）→ 下载页动态读取，避免写死版本号
3. 上传下载页 /opt/solopalx/apk/index.html
4. 全量校验：远端 sha256 一致、下载页/version.json/app.apk 均可访问

用法：
    python deploy_apk.py [apk路径] [版本标签]

版本标签缺省时从 WebAppShell 的 AppConfig.java 里解析 BUILD_TAG（如 "v15"）。
结果写 <PROJECT_ROOT>/deploy_result_apk.json，成功打印 DEPLOY_APK_DONE_<nonce>。
"""
import hashlib
import json
import os
import re
import sys
import time

import paramiko

# 仓库根目录（脚本位于 <repo>/deploy/ 下）
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

HOST = "YOUR_SERVER_IP"
PORT = 22
USER = "root"
PASSWORD = "<REDACTED_PASSWORD>"
RESULT = os.path.join(_ROOT, "deploy_result_apk.json")
NONCE = "APK9K2"

DEFAULT_APK = os.path.join(_ROOT, "WebAppShell/app/build/outputs/apk/release/app-release.apk")
APPCONFIG = os.path.join(_ROOT, "WebAppShell/app/src/main/java/com/example/webappshell/AppConfig.java")
PAGE = os.path.join(_ROOT, "deploy/apk_download_page.html")

REMOTE_DIR = "/opt/solopalx/apk"

result = {"steps": [], "ok": False}


def step(name, ok, detail=""):
    result["steps"].append({"name": name, "ok": bool(ok), "detail": str(detail)[:400]})
    print(f"[{'OK' if ok else 'FAIL'}] {name}: {detail}")


def read_build_tag():
    try:
        src = open(APPCONFIG, encoding="utf-8").read()
        m = re.search(r'BUILD_TAG\s*=\s*"([^"]+)"', src)
        if m:
            return m.group(1)
    except OSError:
        pass
    return "v?"


def human_size(n):
    if n >= 1024 * 1024:
        return f"{n / 1024 / 1024:.1f} MB"
    return f"{n / 1024:.0f} KB"


def main():
    apk = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_APK
    tag = sys.argv[2] if len(sys.argv) > 2 else read_build_tag()

    if not os.path.isfile(apk):
        raise FileNotFoundError(apk)
    size = os.path.getsize(apk)
    sha = hashlib.sha256(open(apk, "rb").read()).hexdigest()
    step("local_apk", True, f"{apk} {size}B sha256={sha[:16]}... tag={tag}")

    meta = {
        "version": tag,
        "tag": tag,
        "date": time.strftime("%Y-%m-%d"),
        "size": size,
        "sizeText": human_size(size),
        "sha256": sha,
    }

    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, port=PORT, username=USER, password=PASSWORD, timeout=30,
              banner_timeout=30, auth_timeout=30, allow_agent=False, look_for_keys=False)
    step("ssh_connect", True, "connected")

    def run(cmd, timeout=180):
        _i, o, e = c.exec_command(cmd, timeout=timeout)
        out = o.read().decode("utf-8", "ignore")
        err = e.read().decode("utf-8", "ignore")
        return o.channel.recv_exit_status(), out, err

    ts = int(time.time())
    sftp = c.open_sftp()
    sftp.put(apk, f"/tmp/apk_new_{ts}.apk")
    with sftp.open("/tmp/apk_version.json.new", "wb") as vf:
        vf.write(json.dumps(meta, ensure_ascii=False, indent=2).encode("utf-8"))
    if os.path.isfile(PAGE):
        sftp.put(PAGE, "/tmp/apk_index.html.new")
    sftp.close()
    step("sftp_upload", True, f"apk={size}B version.json page={'yes' if os.path.isfile(PAGE) else 'no'}")

    # 原子替换 + 备份（保留最近 1 个备份，清理更早的）
    remote = f"""
set -e
cd {REMOTE_DIR}
if [ -f app.apk ]; then cp -a app.apk app_bak_{ts}.apk; fi
mv /tmp/apk_new_{ts}.apk app.apk
mv /tmp/apk_version.json.new version.json
if [ -f /tmp/apk_index.html.new ]; then mv /tmp/apk_index.html.new index.html; fi
# 备份只留最近 1 个
ls -1t app_bak_*.apk 2>/dev/null | tail -n +2 | xargs -r rm -f
echo "APK_SWAP_OK"
ls -l app.apk version.json index.html
echo "REMOTE_SHA=$(sha256sum app.apk | awk '{{print $1}}')"
echo "BEFORES=$(ls -1 app_bak_*.apk 2>/dev/null | wc -l)"
"""
    rc, out, err = run(remote)
    ok = rc == 0 and "APK_SWAP_OK" in out and f"REMOTE_SHA={sha}" in out
    step("apk_swap", ok, f"rc={rc} sha_match={f'REMOTE_SHA={sha}' in out} {out.strip()[:260]} {err.strip()[:120]}")

    # 线上校验：下载页 / version.json / app.apk
    check = (
        "curl -s -o /dev/null -w 'APK:%{http_code} %{size_download}\\n' -H 'Host: YOUR_SERVER_IP' http://127.0.0.1/apk/app.apk; "
        "curl -s -H 'Host: YOUR_SERVER_IP' http://127.0.0.1/apk/version.json; echo; "
        "curl -s -o /dev/null -w 'PAGE:%{http_code}\\n' -H 'Host: YOUR_SERVER_IP' http://127.0.0.1/apk/; "
        "curl -s -H 'Host: YOUR_SERVER_IP' http://127.0.0.1/apk/ | grep -c 'version.json'"
    )
    rc, out, err = run(check, timeout=60)
    size_ok = f"APK:200 {size}" in out
    page_ok = "PAGE:200" in out
    step("http_check", rc == 0 and size_ok and page_ok,
         f"size_match={size_ok} page={page_ok} {out.strip()[:300]}")

    c.close()
    result["meta"] = meta
    result["ok"] = all(s["ok"] for s in result["steps"])
    with open(RESULT, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(f"DEPLOY_APK_DONE_{NONCE} ok={result['ok']} version={tag} size={size}")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        result["ok"] = False
        result["error"] = repr(e)
        with open(RESULT, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        print(f"DEPLOY_APK_ERROR_{NONCE} {e!r}")
        sys.exit(1)
