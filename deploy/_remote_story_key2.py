"""只读诊断：客户端 Key 解析（修正列名）。"""
import asyncio
import sys

sys.path.insert(0, "/opt/solopalx/backend")

from sqlalchemy import text  # noqa: E402
from app.database import async_session  # noqa: E402


async def main():
    async with async_session() as db:
        print("[B] user_api_keys")
        rows = (await db.execute(text(
            "SELECT user_id, provider, key_hint, is_active, created_at, updated_at FROM user_api_keys"))).fetchall()
        if not rows:
            print("   <无任何用户 Key>")
        for r in rows:
            print("   user=%s provider=%s hint=%s active=%s created=%s updated=%s" % tuple(r))

        print("[C] users")
        for r in (await db.execute(text("SELECT id, username, created_at FROM users"))).fetchall():
            print("   ", tuple(r))

        print("[D] _client_for_room(2)（只读解析）")
        from app.services.chat_service import ChatService
        svc = ChatService(db)
        try:
            c = await svc._client_for_room(2)
        except Exception as e:
            c = None
            print("   RAISED", type(e).__name__, e)
        if c is None:
            print("   -> None  （客户端 = None ⇒ maybe_review 会被跳过！）")
        else:
            print("   -> 已解析 model=%s url=%s key_len=%s" % (c.model, c.url, len(c.api_key or "")))

        print("[E] 每个房间 owner 的 Key 是否存在")
        rows = (await db.execute(text(
            "SELECT r.id, r.type, r.owner_id, "
            "(SELECT COUNT(*) FROM user_api_keys k WHERE k.user_id=r.owner_id AND k.is_active=1) has_key "
            "FROM chat_rooms r ORDER BY r.id"))).fetchall()
        for r in rows:
            print("   room=%-4s %-8s owner=%-4s has_key=%s" % tuple(r))

    print("DIAG2_DONE")


asyncio.run(main())
