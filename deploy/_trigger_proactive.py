# -*- coding: utf-8 -*-
"""走真实链路触发一条主动私聊消息（含 WS 推送），用于验证通知链路。"""
import asyncio
import sys

sys.path.insert(0, "/opt/solopalx/backend")
from sqlalchemy import select  # noqa: E402

from app.database import async_session  # noqa: E402
from app.models.character import Character  # noqa: E402
from app.models.chat_room import ChatRoom  # noqa: E402


class _T:                       # 模拟 delay_tasks 行
    payload = {}
    id = 0
    created_at = None


async def main():
    async with async_session() as db:
        room = (await db.execute(select(ChatRoom).where(ChatRoom.id == 2))).scalar_one_or_none()
        ch = (await db.execute(select(Character).where(Character.room_id == 2))).scalars().first() \
            if False else (await db.execute(select(Character).where(Character.id == room.character_id))).scalar_one_or_none()
        print("room:", room.id, "char:", ch.id, ch.name, "owner:", room.owner_id)

    t = _T()
    t.payload = {"room_id": 2, "character_id": ch.id, "owner_id": room.owner_id}
    from app.services import proactive_service as ps
    await ps.handle_proactive_private(t)
    print("TRIGGER_DONE")


asyncio.run(main())
