# -*- coding: utf-8 -*-
"""部署前端到服务器：网站 dist 原子替换 + App 热更新包（app.zip + version.json）。
所有结果写入 <PROJECT_ROOT>/deploy_result.json，最后打印唯一标记 DEPLOY_SITE_DONE_<nonce>。
"""
import hashlib
import json
import os
import sys
import tarfile
import time
import zipfile

import paramiko

# 仓库根目录（脚本位于 <repo>/deploy/ 下）
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

HOST = "YOUR_SERVER_IP"
PORT = 22
USER = "root"
PASSWORD = "<REDACTED_PASSWORD>"
DIST = os.path.join(_ROOT, "frontend/dist")
WORK = os.path.join(_ROOT, "deploy")
RESULT = os.path.join(_ROOT, "deploy_result.json")
NONCE = "DPL7Q3"

result = {"steps": [], "ok": False}


def step(name, ok, detail=""):
    result["steps"].append({"name": name, "ok": bool(ok), "detail": str(detail)[:500]})
    print(f"[{'OK' if ok else 'FAIL'}] {name}: {detail}")


def main():
    os.makedirs(WORK, exist_ok=True)
    ts = int(time.time())

    # 0) 【安全阀】构建失败/产物为空时**绝不上传**。
    #    2026-10-06 踩过：前端 TS 编译失败 → dist 被清空，而部署脚本照常把 22 字节的
    #    "空包" 传上去并原子替换 → 线上整站 403。dist 必须同时满足：
    #    index.html 存在、assets 目录文件数 ≥ 20、index.html 体积 ≥ 1KB。
    idx = os.path.join(DIST, "index.html")
    assets_dir = os.path.join(DIST, "assets")
    n_assets = len([f for f in os.listdir(assets_dir)]) if os.path.isdir(assets_dir) else 0
    if not os.path.exists(idx) or os.path.getsize(idx) < 1000 or n_assets < 20:
        print(f"[FAIL] pre_check: dist 不完整（index.html={os.path.exists(idx)}, "
              f"assets={n_assets}）→ 拒绝部署。请先修复前端构建。")
        result["steps"].append({"name": "pre_check", "ok": False,
                                "detail": f"dist 不完整: index.html={os.path.exists(idx)}, assets={n_assets}"})
        result["ok"] = False
        with open(RESULT, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        print("DEPLOY_SITE_ABORTED_DPL7Q3（未对线上做任何改动）")
        raise SystemExit(1)

    # 1) 打包网站 tar.gz（服务器解压用）
    tgz = os.path.join(WORK, "site.tgz")
    with tarfile.open(tgz, "w:gz") as tf:
        tf.add(DIST, arcname=".")
    step("pack_tgz", os.path.getsize(tgz) > 10000, f"{os.path.getsize(tgz)} bytes")

    # 2) 打包热更新 zip（App 端解压 zip）+ sha256
    zpath = os.path.join(WORK, "app.zip")
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as zf:
        for root, _dirs, files in os.walk(DIST):
            for f in files:
                fp = os.path.join(root, f)
                zf.write(fp, os.path.relpath(fp, DIST))
    sha = hashlib.sha256(open(zpath, "rb").read()).hexdigest()
    step("pack_zip", os.path.getsize(zpath) > 10000, f"{os.path.getsize(zpath)} bytes sha256={sha[:16]}...")

    # 3) version.json（对齐 release.sh 格式，version 用 epoch）
    vjson = json.dumps({
        "version": ts,
        "zipUrl": f"http://{HOST}/updates/app.zip",
        "sha256": sha,
        "force": False,
        "minAppVersion": 1,
    }, indent=2)
    vpath = os.path.join(WORK, "version.json")
    with open(vpath, "w", encoding="utf-8") as f:
        f.write(vjson)
    step("version_json", True, vjson)

    # 4) 连接服务器
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, port=PORT, username=USER, password=PASSWORD, timeout=30,
              banner_timeout=30, auth_timeout=30, allow_agent=False, look_for_keys=False)
    step("ssh_connect", True, "connected")

    def run(cmd, timeout=120):
        _stdin, stdout, stderr = c.exec_command(cmd, timeout=timeout)
        out = stdout.read().decode("utf-8", "ignore")
        err = stderr.read().decode("utf-8", "ignore")
        rc = stdout.channel.recv_exit_status()
        return rc, out, err

    # 5) SFTP 上传三个文件
    sftp = c.open_sftp()
    sftp.put(tgz, f"/tmp/solopalx_site_{ts}.tgz")
    sftp.put(zpath, "/opt/solopalx/app-updates/app.zip.new")
    sftp.put(vpath, "/opt/solopalx/app-updates/version.json.new")
    sftp.close()
    step("sftp_upload", True, f"site={os.path.getsize(tgz)}B zip={os.path.getsize(zpath)}B")

    # 6) 服务器端：dist 原子替换（先备份）
    remote = f"""
set -e
TS={ts}
BAK=/opt/solopalx/frontend/dist_bak_$TS
if [ -d /opt/solopalx/frontend/dist ]; then cp -a /opt/solopalx/frontend/dist $BAK; fi
mkdir -p /opt/solopalx/frontend/dist_new_$TS
tar xzf /tmp/solopalx_site_{ts}.tgz -C /opt/solopalx/frontend/dist_new_$TS
if [ -d /opt/solopalx/frontend/dist ]; then mv /opt/solopalx/frontend/dist /opt/solopalx/frontend/dist_old; fi
mv /opt/solopalx/frontend/dist_new_$TS /opt/solopalx/frontend/dist
rm -rf /opt/solopalx/frontend/dist_old
echo "DIST_SWAP_OK"
ls /opt/solopalx/frontend/dist | head -6
"""
    rc, out, err = run(remote, timeout=180)
    step("site_swap", rc == 0 and "DIST_SWAP_OK" in out, f"rc={rc} out={out.strip()} err={err.strip()}")

    # 7) 热更新包原子替换 + 校验
    remote2 = f"""
set -e
mv /opt/solopalx/app-updates/app.zip.new /opt/solopalx/app-updates/app.zip
mv /opt/solopalx/app-updates/version.json.new /opt/solopalx/app-updates/version.json
SHA=$(sha256sum /opt/solopalx/app-updates/app.zip | awk '{{print $1}}')
echo "REMOTE_SHA=$SHA"
cat /opt/solopalx/app-updates/version.json
"""
    rc, out, err = run(remote2, timeout=60)
    sha_ok = f"REMOTE_SHA={sha}" in out
    step("hotupdate_swap", rc == 0 and sha_ok, f"rc={rc} sha_match={sha_ok} out={out.strip()[:300]}")

    # 8) HTTP 校验（本机 curl 必须带 Host 头）
    rc, out, err = run(
        "curl -s -o /dev/null -w '%{http_code}' -H 'Host: YOUR_SERVER_IP' http://127.0.0.1/ ; echo ; "
        "curl -s -H 'Host: YOUR_SERVER_IP' http://127.0.0.1/updates/version.json | head -c 200", timeout=30)
    step("http_check", rc == 0 and ("200" in out), out.strip()[:300])

    c.close()

    result["ok"] = all(s["ok"] for s in result["steps"])
    with open(RESULT, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(f"DEPLOY_SITE_DONE_{NONCE} ok={result['ok']}")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        result["ok"] = False
        result["error"] = repr(e)
        with open(RESULT, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        print(f"DEPLOY_SITE_ERROR_{NONCE} {e!r}")
        sys.exit(1)
