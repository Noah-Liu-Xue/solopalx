# aiGf 部署手册（供 Agent / 自动化复用）

本文档是「AI 角色陪聊」项目部署到生产服务器所需的**全部信息**，供 agent 或人工按步骤执行。

---

## 1. 服务器与 SSH

| 项 | 值 |
|---|---|
| 主机 | `YOUR_SERVER_IP` |
| 端口 | `22` |
| 用户 | `root` |
| 密码 | `<REDACTED_PASSWORD>` |

> 凭据同时硬编码在 `deploy/remote.py` 和 `deploy/chunk_upload.py` 的头部常量中（`HOST` / `USER` / `PASSWORD`）。
> 若需更安全的部署，建议改用 SSH 密钥认证。

---

## 2. 服务器目录与组件

| 组件 | 路径 / 说明 |
|---|---|
| 后端代码 | `/opt/solopalx/backend/`（`app/` 是 Python 包，`requirements.txt`，`venv/` 虚拟环境） |
| 后端 venv | `/opt/solopalx/backend/venv/`（Python 3.10.12，uvicorn 入口） |
| 后端配置 | `/opt/solopalx/backend/.env`（环境变量，已含 DeepSeek / DB / JWT 配置） |
| 上传目录 | `/opt/solopalx/backend/uploads/`（`UPLOAD_DIR` 指向） |
| 前端构建产物 | `/opt/solopalx/frontend/dist/`（nginx 静态根目录） |
| nginx | **宝塔面板（BT Panel）**，非 `/etc/nginx/`。主配置 `/www/server/nginx/conf/nginx.conf` |
| nginx 站点配置 | `/www/server/panel/vhost/nginx/solopalx.conf`（宝塔 vhost 目录） |
| 后端服务 | systemd 单元 `solopalx.service`（见 `deploy/solopalx.service`） |
| MySQL | 本地数据库，库名 `ai_gf`（见 `.env` 的 DB_* 配置） |

> ⚠️ 关键：这台服务器用的是**宝塔面板**，nginx 配置在 `/www/server/panel/vhost/nginx/solopalx.conf`，
> 而不是常见的 `/etc/nginx/sites-enabled/`。改 nginx 配置后需用 `nginx -t && nginx -s reload`
> （或宝塔面板重启 Nginx）使其生效。

---

## 3. 部署脚本（本地 `<PROJECT_ROOT>/deploy/`）

| 脚本 | 用途 |
|---|---|
| `remote.py` | 执行远端命令 / SFTP 上传。用法见下。 |
| `chunk_upload.py` | base64 分块上传大文件（稳定，见「上传」章节）。 |
| `solopalx.service` | systemd 服务单元（已在服务器安装，本地留档）。 |
| `solopalx.conf` | nginx 反代配置参考（实际以宝塔面板里的为准）。 |

本地执行环境：paramiko 已装在
`%USERPROFILE%/.workbuddy/binaries/python/envs/deploy/Scripts/python.exe`（deploy 专用 venv）。

---

## 4. 上传文件（关键！）

### 为什么不用 SFTP
SFTP 直传会被 fail2ban / 链路不稳定**中途断连**。必须用 `chunk_upload.py`（base64 分块，
逐块走 SSH exec `printf > /tmp/uparts/N`，最后远端 `cat | base64 -d` 拼接并校验大小）。

### 用法
```bash
cd /e/ai/deploy
MSYS_NO_PATHCONV=1 \
  %USERPROFILE%/.workbuddy/binaries/python/envs/deploy/Scripts/python.exe \
  chunk_upload.py "<本地文件绝对路径>" "<远程目标路径>"
```

### 三条铁律（踩过坑）
1. **一次只传一个文件**，传完立即 `cat /tmp/uparts/* | base64 -d` 解码就位，再 `rm -rf /tmp/uparts`。
   连续传多个文件会互相覆盖 `/tmp/uparts/`。
2. **必须加 `MSYS_NO_PATHCONV=1`**：Git Bash 会把命令行里的 `/tmp/...`、`/opt/...` 这类
   Unix 路径自动转换成 Windows 临时路径，导致远端路径错误。加这个环境变量可禁用转换。
3. 远端路径不要直接写在 chunk_upload.py 的 argv 里靠 Git Bash 传递（同样会被转路径）；
   稳妥做法是「chunk_upload 传到 `/tmp/xxx` → 再用 remote.py run 的**命令串**里写真正的目标路径」。

---

## 5. 执行远端命令

```bash
cd /e/ai/deploy
%USERPROFILE%/.workbuddy/binaries/python/envs/deploy/Scripts/python.exe \
  remote.py run "<shell 命令串>"
```
输出末尾会打印 `__RC__ <退出码>`，`__RC__ 0` 表示成功。

> 所有需要写 `/opt/...`、`/tmp/...` 路径的命令，都放进 `remote.py run "..."` 的字符串里传递，
> 不要作为 Bash 命令行的裸参数（避免 Git Bash 转路径）。

---

## 6. 标准部署流程

### 6.1 后端改动部署
```bash
# 1) 本地打包（保持 app/ 目录结构）
cd /e/ai/backend
rm -rf /tmp/solopalx_patch && mkdir -p /tmp/solopalx_patch/app/services
cp app/services/chat_service.py app/services/autonomy.py \
   app/services/weather_service.py app/services/memory_service.py \
   app/services/cross_session.py /tmp/solopalx_patch/app/services/
cp app/config.py /tmp/solopalx_patch/app/
tar -czf /tmp/backend_patch.tar.gz -C /tmp/solopalx_patch .
# 实际 Windows 路径：%USERPROFILE%/AppData/Local/Temp/backend_patch.tar.gz

# 2) 分块上传到 /tmp
cd /e/ai/deploy
MSYS_NO_PATHCONV=1 .../python.exe chunk_upload.py \
  "%USERPROFILE%/AppData/Local/Temp/backend_patch.tar.gz" "/tmp/backend_patch.tar.gz"

# 3) 远端备份 + 解压覆盖 + 重启
.../python.exe remote.py run "cd /opt/solopalx/backend && \
  cp -r app /tmp/backend_app_bak_$(date +%Y%m%d_%H%M) && \
  tar -xzf /tmp/backend_patch.tar.gz -C /opt/solopalx/backend && \
  systemctl restart solopalx"

# 4) 验证
.../python.exe remote.py run "systemctl is-active solopalx && \
  journalctl -u solopalx --since '1 minute ago' --no-pager -l | tail -30"
```

### 6.2 前端部署
```bash
cd /e/ai/frontend
npm run build
# 打包 dist 上传（同样走 chunk_upload，一次一文件），
# 远端解压到 /opt/solopalx/frontend/dist（先 rm -rf 旧的 assets index.html 再解压），
# curl 验证 index.html 里的新 hash。
```

### 6.3 改 nginx 配置
改 `/www/server/panel/vhost/nginx/solopalx.conf` → `nginx -t && nginx -s reload`（或宝塔面板重启 Nginx）。

---

## 7. 后端服务管理（systemd）

```bash
systemctl restart solopalx      # 重启
systemctl status solopalx       # 状态
systemctl is-active solopalx    # 是否 active
journalctl -u solopalx -f       # 实时日志
journalctl -u solopalx --since '10 minutes ago' --no-pager -l   # 近期日志
```
单元文件：`/etc/systemd/system/solopalx.service`（`deploy/solopalx.service` 是本地留档副本）。
启动命令：`/opt/solopalx/backend/venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000`。

---

## 8. 验证入口

- 后端文档：`curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8000/docs` → `200`
- 前端：`curl http://127.0.0.1:8000/` 返回 index.html
- 线上域名走 nginx 80 端口反代：`/api/` `/uploads/` → 8000，`/ws/` → 8000（WebSocket，带 Upgrade 头）

---

## 9. 关键注意事项汇总

1. **Git Bash 转路径**：所有含 `/tmp` `/opt` 的路径参数都要 `MSYS_NO_PATHCONV=1` 或放进
   `remote.py run "..."` 字符串，否则被转成 Windows 路径。
2. **chunk_upload 一次一文件**，传完立即解码就位，清理 `/tmp/uparts`。
3. **nginx 在宝塔面板**，配置路径非标准。
4. **服务器 `.env` 曾出现 CRLF 换行**导致 `DB_HOST=localhost\r` 无法连接，编辑 `.env` 时保持 LF。
5. **数据库无 alembic 迁移**（用 `create_all`），改模型后旧库需手动 ALTER 或删库重建。
6. 部署后务必 `journalctl -u solopalx` 检查**无 SAWarning**（历史上 `_extract_memory` 后台任务
   误用已关闭的 session 导致连接泄漏，现已在 chat_service 修复）。
7. **天气 API key 尚未配置**：`.env` 需加 `WEATHER_API_KEY`（和风天气 QWeather，https://dev.qweather.com）
   和可选 `WEATHER_DEFAULT_LOCATION`，否则降级为中性占位「我不确定你那里的天气」。

---

## 10. 待办 / 遗留风险

- `frontend/src/stores/auth.ts` 硬编码无效测试 token + `{id:2}`；`router/index.ts` 路由守卫被注释。
- `config.py` 的 `deepseek_model` 默认值待核对线上实际模型名。
- `SettingsView` 仍是账号级人设，需迁到角色维度。
- `chat_rooms` 若旧库缺 `character_id` 列需手动加。
