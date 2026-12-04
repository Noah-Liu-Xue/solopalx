# -*- coding: utf-8 -*-
"""端到端验证「删除角色所有故事」接口：登录 -> 列表 -> 删除不存在角色（不触碰真实数据）。"""
import os
import httpx

base = "http://127.0.0.1:8000"

# 读 ADMIN_PASSWORD / ADMIN_USERNAME
password = None
username = "admin"
for p in ["/opt/solopalx/backend/.env", "/opt/solopalx/.env"]:
    if os.path.exists(p):
        for line in open(p, encoding="utf-8", errors="ignore"):
            s = line.strip()
            if s.startswith("ADMIN_PASSWORD"):
                password = s.split("=", 1)[1].strip().strip('"').strip("'")
            elif s.startswith("ADMIN_USERNAME"):
                username = s.split("=", 1)[1].strip().strip('"').strip("'")
    if password:
        break

print("username =", username, "| password loaded =", bool(password))
c = httpx.Client(timeout=15)

r = c.delete(f"{base}/api/story-groups/1")
print("[1] no-token DELETE ->", r.status_code, "(expect 401/403)")

r = c.post(f"{base}/api/auth/login", json={"username": username, "password": password})
print("[2] login ->", r.status_code)
data = r.json()
tok = data.get("access_token")
if not tok:
    print("    login body:", r.text[:200])
    raise SystemExit(1)
h = {"Authorization": f"Bearer {tok}"}

r = c.get(f"{base}/api/story-groups", headers=h)
n = len(r.json()) if r.status_code == 200 else -1
print("[3] GET /api/story-groups ->", r.status_code, "| groups =", n)

r = c.delete(f"{base}/api/story-groups/99999999", headers=h)
print("[4] DELETE nonexistent ->", r.status_code, r.text[:120], "(expect 404)")

print("DONE")
