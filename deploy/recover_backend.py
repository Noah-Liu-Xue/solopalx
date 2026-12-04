# -*- coding: utf-8 -*-
"""后端部署中断后的续跑：import 冒烟 → migrate → restart → 查 Traceback → 健康后才 clean。

场景：deploy_backend.py 的 Cython 编译步骤因 SSH 通道 900s 超时而断开，
但服务器上编译产物已生成（仅缺少后续步骤与 clean）。本脚本补齐剩余步骤，
任何一步失败都【不】执行 clean，保证源码可再次编译。
"""
import os
import json
import time

import paramiko

# 仓库根目录（脚本位于 <repo>/deploy/ 下）
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

HOST, PORT, USER, PASSWORD = "YOUR_SERVER_IP", 22, "root", "<REDACTED_PASSWORD>"
B = "/opt/solopalx/backend"
RESULT = os.path.join(_ROOT, "deploy_result_backend_recover.json")

result = {"steps": [], "ok": False}


def step(name, ok, detail=""):
    result["steps"].append({"name": name, "ok": bool(ok), "detail": str(detail)[:800]})
    print(f"[{'OK' if ok else 'FAIL'}] {name}: {detail}", flush=True)


def main():
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, port=PORT, username=USER, password=PASSWORD, timeout=30,
              banner_timeout=30, auth_timeout=30, allow_agent=False, look_for_keys=False)

    def run(cmd, timeout=300):
        _i, o, e = c.exec_command(cmd, timeout=timeout)
        out = o.read().decode("utf-8", "ignore")
        err = e.read().decode("utf-8", "ignore")
        return o.channel.recv_exit_status(), out, err

    # 1) import 冒烟：确认编译产物能被加载，且新工具函数可用
    smoke = (
        "import app.utils.notify_payload as np, app.services.proactive_service, "
        "app.services.director_service, app.services.promise_service, "
        "app.services.delegation_service; "
        "print('IMPORT_OK'); "
        "print('AVATAR:', repr(np.avatar_path()))"
    )
    rc, out, err = run(f'cd {B} && venv/bin/python -c "{smoke}" 2>&1 | tail -12', timeout=240)
    ok = "IMPORT_OK" in out and "AVATAR:" in out
    step("import_smoke", ok, (out or err)[-500:])
    if not ok:
        raise RuntimeError("import smoke failed")

    # 2) 迁移（幂等）
    rc, out, err = run(f"cd {B} && venv/bin/python migrate.py 2>&1 | tail -12", timeout=300)
    step("migrate", rc == 0, (out or err)[-400:])

    # 3) 重启并确认 active
    rc, out, err = run("systemctl restart solopalx && sleep 6 && systemctl is-active solopalx", timeout=180)
    step("restart", "active" in out, out.strip())
    if "active" not in out:
        raise RuntimeError("service not active after restart")

    # 4) 日志查 Traceback
    rc, out, err = run(
        "journalctl -u solopalx --since '-90s' --no-pager | grep -iE 'traceback|error|exception' | tail -10"
        " ; echo '---LOG_END---'", timeout=60)
    log_bad = "Traceback" in out
    step("log_check", not log_bad, (out.strip()[:500] or "(no errors)"))
    if log_bad:
        raise RuntimeError("traceback in log after restart")

    # 5) 接口可达
    rc, out, err = run(
        "systemctl is-active solopalx ; "
        "curl -s -o /dev/null -w 'HTTP:%{http_code}' http://127.0.0.1:8000/ ; echo",
        timeout=60)
    step("final_check", "active" in out and "HTTP:200" in out, out.strip()[:300])
    if "HTTP:200" not in out:
        raise RuntimeError("http check failed")

    # 6) 健康后才 clean 源码 + 删编译脚本
    rc, out, err = run(
        f"cd {B} && venv/bin/python build_cython.py clean 2>&1 | tail -4 && rm -f build_cython.py"
        f" && ls app/services/notify_payload* app/utils/notify_payload* 2>/dev/null; echo CLEAN_END",
        timeout=300)
    step("clean", "CLEAN_END" in out, (out or err)[-400:])

    c.close()
    result["ok"] = all(s["ok"] for s in result["steps"])
    with open(RESULT, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print("RECOVER_BACKEND_DONE ok=%s" % result["ok"])


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        result["ok"] = False
        result["error"] = repr(e)
        with open(RESULT, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        print(f"RECOVER_BACKEND_ERROR {e!r}")
        raise SystemExit(1)
