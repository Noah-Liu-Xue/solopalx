"""只读诊断：客户端 Key 解析 + 模块常量 + 评审窗口。"""
import asyncio
import sys

sys.path.insert(0, "/opt/solopalx/backend")

from sqlalchemy import text  # noqa: E402
from app.database import async_session  # noqa: E402
from app.services import story_service as ss  # noqa: E402


async def main():
    print("[A] story_service 模块常量（确认线上 .so 版本）")
    for k in ("REVIEW_INTERVAL", "REVIEW_INTERVAL_MAX", "CHAPTER_COOLDOWN_HOURS",
              "WEEKLY_CHAPTER_QUOTA", "DAILY_REVIEW_QUOTA", "DEDUP_THRESHOLD",
              "THRESHOLD_MIN", "THRESHOLD_MAX"):
        print("   %-24s = %s" % (k, getattr(ss, k, "<缺失!>")))

    async with async_session() as db:
        print("[B] user_api_keys")
        rows = (await db.execute(text(
            "SELECT id, user_id, LEFT(api_key_encrypted,12), created_at, updated_at FROM user_api_keys"))).fetchall()
        if not rows:
            print("   <无任何用户 Key>")
        for r in rows:
            print("   id=%s user=%s enc=%s... created=%s updated=%s" % tuple(r))

        print("[C] users")
        for r in (await db.execute(text("SELECT id, username FROM users"))).fetchall():
            print("   ", tuple(r))

        print("[D] _client_for_room(2) 实际解析结果（只读）")
        from app.services.chat_service import ChatService
        svc = ChatService(db)
        try:
            c = await svc._client_for_room(2)
        except Exception as e:
            c = "RAISED %s: %s" % (type(e).__name__, e)
        print("   ->", type(c).__name__ if not isinstance(c, str) else c)
        if hasattr(c, "api_key"):
            print("   key 前缀:", (c.api_key or "")[:6], "len:", len(c.api_key or ""))
            print("   model:", c.model, "url:", c.url)

    print("DIAG_DONE")


asyncio.run(main())
