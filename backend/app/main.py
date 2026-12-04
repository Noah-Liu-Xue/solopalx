from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.config import settings
from app.database import engine, Base, async_session
from app.routers import auth, users, chat, rooms, scenes, characters, stories, ai, api_key, admin, compliance, notify
from app.services.scheduler import start_scheduler
from app.services.admin_init import ensure_admin
from app.websocket.handler import chat_ws, notify_ws


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    # 确保管理员账号存在（幂等，密码来自 .env 的 ADMIN_PASSWORD）
    async with async_session() as db:
        await ensure_admin(db)
    # 启动 AI 自主聊天调度器（恢复遗留任务 + 常驻后台循环）
    await start_scheduler()
    yield
    await engine.dispose()


app = FastAPI(title="AI Girlfriend API", version="2.0.0", lifespan=lifespan)

# CORS 白名单：从配置读取（逗号分隔），* 表示全部放行。
# 生产环境应在 .env 设 CORS_ORIGINS 为具体前端域名，避免任意网站跨域调用 API。
_cors_origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins or ["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 登录/注册接口限流（防暴力破解）
from app.middleware.rate_limit import RateLimitMiddleware
app.add_middleware(
    RateLimitMiddleware,
    limit=settings.auth_rate_limit,
    window_seconds=settings.auth_rate_limit_seconds,
    paths=["/api/auth/login", "/api/auth/register"],
)

# BYOK API Key 保存/验证接口限流（防暴力测试 Key）
app.add_middleware(
    RateLimitMiddleware,
    limit=10,
    window_seconds=60,
    paths=["/api/user/api-key"],
)

upload_dir = Path(settings.upload_dir)
for sub in ["backgrounds", "avatars", "chat"]:
    (upload_dir / sub).mkdir(parents=True, exist_ok=True)
app.mount("/uploads", StaticFiles(directory=str(upload_dir)), name="uploads")

app.include_router(auth.router)
app.include_router(users.router)
app.include_router(chat.router)
app.include_router(rooms.router)
app.include_router(scenes.router)
app.include_router(characters.router)
app.include_router(stories.router)
app.include_router(ai.router)
app.include_router(api_key.router)
app.include_router(admin.router)
app.include_router(compliance.router)
app.include_router(notify.router)

app.websocket("/ws/chat")(chat_ws)
# 用户级全局通知通道：跨房间接收 AI 主动消息提醒
app.websocket("/ws/notify")(notify_ws)

# ---- 前端单页应用（SPA）：把最新构建的 dist 交给后端同源服务，
#      手机直接访问 http://服务器IP:8080 即为最新前端，API/WS 同源不再跨域 ----
frontend_dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if frontend_dist.is_dir():
    app.mount("/assets", StaticFiles(directory=str(frontend_dist / "assets")), name="assets")
    if (frontend_dist / "icons").is_dir():
        app.mount("/icons", StaticFiles(directory=str(frontend_dist / "icons")), name="icons")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_spa(full_path: str):
        # API/WS 路径不回退前端页面：不存在的接口直接 404，避免返回 index.html 造成误判
        if full_path.startswith("api/") or full_path.startswith("ws"):
            raise HTTPException(status_code=404, detail="Not Found")
        # 真实存在的静态资源直接返回；history 路由路径回退到 index.html
        target = (frontend_dist / full_path).resolve()
        # 路径穿越防护：目标必须落在 frontend/dist 目录内（is_relative_to 比字符串前缀更稳健）
        try:
            target.relative_to(frontend_dist.resolve())
        except ValueError:
            raise HTTPException(status_code=404, detail="Not Found")
        if target.is_file():
            return FileResponse(target)
        # index.html 禁止缓存：保证手机端每次访问都拿到最新前端（资源带 hash 会随之更新）
        return FileResponse(frontend_dist / "index.html", headers={"Cache-Control": "no-store"})
