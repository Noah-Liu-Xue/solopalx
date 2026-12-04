"""统一只读投影（数据互通核心）。

私聊与群聊消息物理上同表 chat_messages，按 room_id 逻辑隔离。本模块提供
「按 user_id 聚合」的只读查询层，把用户相关的消息（私聊发送/接收 + 群聊发送/接收）
合并成统一消息流，带 source_type / source_id 来源标记，供故事、记忆、AI 检索消费。

硬约束（防污染）：
- 本模块【只读】：只 select，绝不 insert/update/delete 任何原始表。
- 统一视图过滤软删除/撤回状态，不返回已删除消息给不该看的人。
- 派生数据消费本层时保留 source_type + source_id，可追溯、可删除、可重建。
"""
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from sqlalchemy import select

from app.models.chat_room import ChatRoom
from app.models.group_member import GroupMember
from app.models.message import ChatMessage
from app.utils.time import utc_iso


@dataclass
class UnifiedMessage:
    """统一消息投影（只读）。"""
    message_id: int
    source_type: str          # private / group
    source_id: int            # room_id
    sender_id: Optional[int]
    character_id: Optional[int]  # AI 消息的归属角色
    role: str                 # user / assistant / system
    content: str
    image_url: Optional[str]
    status: str               # normal / recalled / deleted
    deleted_at: Optional[datetime]
    created_at: Optional[str]  # 北京时间 ISO 字符串（utc_iso）


def _to_unified(msg: ChatMessage, source_type: str) -> UnifiedMessage:
    return UnifiedMessage(
        message_id=msg.id,
        source_type=source_type,
        source_id=msg.room_id,
        sender_id=msg.sender_id,
        character_id=msg.character_id,
        role=msg.role,
        content=msg.content or "",
        image_url=msg.image_url,
        status=msg.status or "normal",
        deleted_at=msg.deleted_at,
        created_at=utc_iso(msg.created_at) if msg.created_at else None,
    )


async def get_room_source_type(db, room_id: int) -> str:
    """房间类型 → source_type。"""
    room = (await db.execute(select(ChatRoom).where(ChatRoom.id == room_id))).scalar_one_or_none()
    return room.type if room else "private"


async def list_user_messages(
    db,
    user_id: int,
    *,
    limit: int = 100,
    before_id: int | None = None,
    include_deleted: bool = False,
) -> list[UnifiedMessage]:
    """按 user_id 聚合该用户可见的全部消息（私聊 + 群聊），按时间倒序。

    范围：
    - 私聊：用户是其私聊房 owner 的所有房间消息（私聊房 member 仅 owner 一人，故含全部）。
    - 群聊：用户加入的群（group_members）里的消息。

    默认过滤软删除/撤回（status != normal 或 deleted_at 非空）。
    """
    # 用户加入的所有房间（私聊 + 群聊）
    room_ids = (
        await db.execute(select(GroupMember.room_id).where(GroupMember.user_id == user_id))
    ).scalars().all()
    if not room_ids:
        return []

    conds = [ChatMessage.room_id.in_(room_ids)]
    if not include_deleted:
        conds.append(ChatMessage.deleted_at.is_(None))
        conds.append(ChatMessage.status == "normal")
    if before_id is not None:
        conds.append(ChatMessage.id < before_id)

    stmt = (
        select(ChatMessage)
        .where(*conds)
        .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
        .limit(limit)
    )
    rows = (await db.execute(stmt)).scalars().all()

    # 批量取房间类型，映射 source_type
    room_types: dict[int, str] = {}
    room_rows = (
        await db.execute(select(ChatRoom.id, ChatRoom.type).where(ChatRoom.id.in_(room_ids)))
    ).all()
    for rid, rtype in room_rows:
        room_types[rid] = rtype

    out = []
    for m in rows:
        st = room_types.get(m.room_id, "private")
        out.append(_to_unified(m, st))
    out.reverse()  # 升序返回，便于按时间消费
    return out


async def list_user_messages_by_character(
    db,
    character_id: int,
    *,
    limit: int = 100,
    include_deleted: bool = False,
) -> list[UnifiedMessage]:
    """按角色聚合消息：该角色私聊房的消息 + 该角色加入的群里的消息。

    用于「我们的故事」整合群聊：一个角色的故事既来自与它的私聊，也来自它参与的群。
    """
    priv_room_id = (
        await db.execute(
            select(ChatRoom.id).where(ChatRoom.character_id == character_id, ChatRoom.type == "private")
        )
    ).scalar_one_or_none()

    from app.models.room_character import RoomCharacter
    group_room_ids = (
        await db.execute(select(RoomCharacter.room_id).where(RoomCharacter.character_id == character_id))
    ).scalars().all()

    room_ids = [r for r in group_room_ids]
    if priv_room_id is not None:
        room_ids.append(priv_room_id)
    if not room_ids:
        return []

    conds = [ChatMessage.room_id.in_(room_ids)]
    if not include_deleted:
        conds.append(ChatMessage.deleted_at.is_(None))
        conds.append(ChatMessage.status == "normal")
    stmt = (
        select(ChatMessage)
        .where(*conds)
        .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
        .limit(limit)
    )
    rows = (await db.execute(stmt)).scalars().all()

    room_types: dict[int, str] = {}
    room_rows = (
        await db.execute(select(ChatRoom.id, ChatRoom.type).where(ChatRoom.id.in_(room_ids)))
    ).all()
    for rid, rtype in room_rows:
        room_types[rid] = rtype

    out = [_to_unified(m, room_types.get(m.room_id, "private")) for m in rows]
    out.reverse()
    return out
