# -*- coding: utf-8 -*-
"""按真实代码路径补发一条主动私聊（跳过评分闸门，其余完全一致：生成→落库→广播→全局推送）。"""
import asyncio
import sys
from datetime import datetime

sys.path.insert(0, "/opt/solopalx/backend")
from sqlalchemy import select  # noqa: E402

from app.database import async_session  # noqa: E402
from app.models.character import Character  # noqa: E402
from app.models.message import ChatMessage  # noqa: E402
from app.models.chat_room import ChatRoom  # noqa: E402
from app.services.api_key_service import resolve_client  # noqa: E402
from app.utils.notify_payload import avatar_path  # noqa: E402
from app.utils.time import CHINA_TZ, utc_iso  # noqa: E402
from app.websocket.manager import manager  # noqa: E402


async def main():
    async with async_session() as db:
        room = (await db.execute(select(ChatRoom).where(ChatRoom.id == 2))).scalar_one_or_none()
        ch = (await db.execute(select(Character).where(Character.id == room.character_id))).scalar_one_or_none()
        client = await resolve_client(db, room.owner_id)
        if client is None:
            print("NO_BYOK_KEY")
            return
        from app.services import proactive_service as ps
        hist = await ps._recent_context(db, 2, ch, 6)
        last_user = (await db.execute(
            select(ChatMessage.created_at).where(ChatMessage.room_id == 2, ChatMessage.role == "user")
            .order_by(ChatMessage.id.desc()).limit(1)
        )).scalar_one_or_none()
        content, usage = await ps._generate(ch, hist, last_user, datetime.now(CHINA_TZ), client)
        print("生成:", (content or "")[:60], "| usage:", usage)
        if not content:
            print("EMPTY_CONTENT")
            return
        msg = ChatMessage(
            room_id=2, sender_id=room.owner_id, role="assistant", content=content,
            sender_name=ch.name, character_id=ch.id, is_proactive=True,
            proactive_type="proactive_private",
            meta={"trigger_type": "manual_test", "trigger_reason": "通知链路验证（人工触发）"},
        )
        db.add(msg)
        await db.commit()
        await db.refresh(msg)
        await manager.broadcast_to_room(2, {
            "type": "ai_message", "role": "assistant", "id": msg.id, "content": msg.content,
            "sender_name": msg.sender_name, "is_proactive": True,
            "proactive_type": "proactive_private",
            "created_at": utc_iso(msg.created_at), "room_id": 2,
        })
        await manager.push_to_user(room.owner_id, {
            "type": "ai_message_notify", "room_id": 2, "content": msg.content,
            "sender_name": msg.sender_name, "proactive_type": "proactive_private",
            "avatar_url": avatar_path(room, ch), "room_name": room.name or "",
            "created_at": utc_iso(msg.created_at),
        })
        print("已发送 msg_id=", msg.id)
    print("TRIGGER2_DONE")


asyncio.run(main())
