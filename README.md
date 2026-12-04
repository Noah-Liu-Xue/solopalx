#  SoloPalX

> 一个「AI 角色陪伴」应用：用户可以创建自己的 AI 角色，与她们私聊、群聊，角色会记住过往、
> 也会主动来找你。整套系统（后端 + 前端 + Android 壳 + 检索子模块）由一人独立完成。

> **本仓库是脱敏后的开源版本**：不含任何真实用户数据、密钥或服务器信息。
> 示例角色与对话均为虚构；所有凭据、IP、本地路径已替换为占位符（见文末「脱敏说明」）。

## 它解决了什么问题

| 问题 | 做法 |
|---|---|
| 角色「记不住事」 | 三层记忆（角色记忆 / 群聊摘要 / 长期记忆）+ 私聊与群聊的可见性隔离；越久远的事靠话题预筛 + 向量相似度召回 |
| 角色「不会主动」 | 延迟任务队列 + 调度器：主动私聊（评分/退避/每日上限）、群内自聊、事件委派、「兑现约定」到点提醒 |
| 角色「人设越写越长、上下文被挤爆」 | `rag-lore/`：人设切分 → 向量化 → 按角色隔离检索 → 重排 → 预算注入，注入量恒定在 500 token 内 |
| 长故事「重复成篇」 | 主编评审 + 写手成篇 + 冷却/去重/周配额；并发互斥与候选原子抢占防重复 |
| 多用户「共用一把 Key」 | BYOK：每用户独立 Key，未配 Key 直接拒绝（主聊天 4002，后台任务跳过），不兜底平台 Key |
| 通知「App 被杀就收不到」 | 前台常驻通知服务 + WS 实时推送 + 客户端游标补拉（App 重新打开即补发离线期间错过的消息） |

## 技术栈

| 层 | 选型 |
|---|---|
| 后端 | FastAPI + SQLAlchemy(async) + MySQL；关键模块用 Cython 编译为 `.so` |
| 前端 | Vue3 + Vite + Pinia（构建产物打进 Android 壳的 WebView） |
| Android 壳 | WebView + NanoHTTPD 本地静态服务 + 热更新 + 前台通知服务 + JobScheduler 保活 |
| 检索 | Chroma / BGE(bge-small-zh) / bge-reranker（含零依赖回退实现，见 `rag-lore/`） |
| 部署 | 自研一键脚本：Cython 增量编译 → 上传 → 冒烟 → 迁移 → 重启 → 健康检查 → 失败回滚 |

## 目录

```
backend/        FastAPI 服务（app/ 路由、服务、模型；tests/ 单测；.env.example 配置模板）
frontend/       Vue3 前端（src/ 页面与组件、composables、api）
WebAppShell/    Android 壳工程（app/src/main/java/...）
rag-lore/       角色长期设定检索（RAG）独立子模块，可单独跑与评测
deploy/         部署脚本（后端 / 前端 / APK），路径与服务器信息均为占位符
docs/           设计说明与部署文档
```

## 快速开始

### 后端
```bash
cd backend
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt      # Linux/macOS: .venv/bin/pip
cp .env.example .env                               # 填 MySQL / SMTP / 加密密钥
python -m uvicorn app.main:app --reload
```
> 数据库首次启动由 `create_all` 建表；`app/migrate.py` 里是幂等的结构迁移函数。

### 前端
```bash
cd frontend
npm install
npm run dev        # 开发（接口走相对路径，见 src/api/client.ts）
npm run build      # 产物用于打进 Android 壳
```

### Android 壳
```bash
cd WebAppShell
./gradlew.bat assembleRelease      # Windows；macOS/Linux 用 ./gradlew
```
构建前把 `AppConfig.java` 里的 `RAW_SERVER` / `UPDATE_BASE_URL` 改成你自己的地址。

### RAG 子模块（可独立运行）
```bash
cd rag-lore
python examples/chat_demo.py       # 零依赖即可跑通全链路
python -m lore_rag.eval            # Recall@4 / MRR / 上下文占用
```
详见 `rag-lore/README.md`（含评测口径与实测数据）。

## 关键设计（踩过坑才定下来的）

1. **时间戳一律存 naive UTC**，北京时间只在展示与 prompt 层转换；MySQL 连接显式 `SET time_zone='+00:00'`。
2. **BYOK 不兜底**：`resolve_client()` 拿不到用户 Key 返回 `None`，调用方跳过而不是用平台 Key。
3. **生成接口的 `max_tokens` 要给足**：推理模型的 reasoning 也计入预算，不足会返回「空正文」。
4. **失败不落库**：模型空输出时不伪造一条消息；委派任务标 `cancelled` 并记日志。
5. **时间约定可撤销**：用户说「别叫了」必须把待兑现任务置 `cancelled`；排期后用户已互动则跳过兑现。
6. **消息去重**：消息落库后再组装 prompt，必须 `exclude_msg_id`，否则同一条进 prompt 两遍。
7. **通知**：小图标必须是白色透明剪影；「进会话即已读」不能对**启动自动恢复**的路由生效
   （否则补发出来的通知会被瞬间清掉）。
8. **前端「热更新」链路若不通，前端改动必须重新打包 APK 才算上线**——上线前先验证，别只看服务端有没有新文件。

## 脱敏说明

本仓库在导出时做了以下处理，供你了解其边界：

| 内容 | 处理 |
|---|---|
| 服务器 IP / 域名 | 替换为 `YOUR_SERVER_IP` |
| 邮箱、QQ 号 | 替换为 `your_email@example.com` / `<REDACTED_QQ>` |
| 密码、API Key、SMTP 授权码 | 替换为 `<REDACTED_*>`；`backend/.env` 未收录，仅保留 `.env.example` |
| 本机绝对路径（含 Windows 用户名） | 替换为 `%USERPROFILE%` / `<PROJECT_ROOT>`，脚本改为运行时解析仓库根目录 |
| 生产数据（用户、角色、聊天、记忆） | **完全未收录**（无数据库导出） |
| 示例角色「沈知微」等 | 均为虚构文本，仅用于演示检索效果 |

如果你要基于本项目二次开发：**务必重新生成** `ENCRYPTION_KEY`（用于 BYOK 密钥加密）、
数据库密码与邮件授权码，不要沿用仓库里的任何占位值。

## 已知限制

- 无服务端推送通道（未接 FCM/厂商推送），App 被系统杀掉后只能靠「打开 App 时补拉」；
  国产 ROM 需要手动开启自启动/后台运行。
- 故事/记忆的语义检索依赖用户自己的 API Key 与算力，未做多租户资源隔离调度。
- 前端「热更新」在部分环境未生效，保守做法是前端改动一律重新打包 APK。

## License

MIT
