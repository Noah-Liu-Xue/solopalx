"""统一名字解析层。

角色名字唯一真相源是 characters.name。本项目为单用户自用，改名即改角色基础名，
不引入用户级别名表。本模块提供统一解析入口，供所有「展示角色名 / 注入 AI prompt」
的读取点调用，确保改名后私聊顶部、群聊成员、历史消息、AI prompt 立即一致生效。

历史消息不保留旧名（动态显示新名）：AI 消息按 character_id 反查 characters.name，
旧数据（无 character_id 时）回退 sender_name 冗余字段，逐步淘汰冗余写入。
"""
from sqlalchemy import select

from app.models.character import Character
from app.models.chat_room import ChatRoom
from app.models.message import ChatMessage
from app.models.user import User


async def resolve_character_name(db, character_id: int | None) -> str | None:
    """实时查角色基础名。返回 None 表示角色不存在或未传 id。"""
    if not character_id:
        return None
    char = (await db.execute(select(Character).where(Character.id == character_id))).scalar_one_or_none()
    return char.name if char else None


async def resolve_ai_name_for_message(db, msg: ChatMessage, room: ChatRoom | None) -> str:
    """AI 消息的归属显示名。

    优先级：消息落库时的 character_id → 房间绑定角色名 → sender_name 冗余（旧数据兜底）
    → 房主昵称 → "AI"。改名后历史 AI 消息自动显示新名。
    """
    # 1) 消息级 character_id（群聊多角色时精确归属）
    name = await resolve_character_name(db, msg.character_id)
    if name:
        return name
    # 2) 房间绑定角色（私聊专属角色）
    if room and room.character_id:
        name = await resolve_character_name(db, room.character_id)
        if name:
            return name
    # 3) 旧数据冗余 sender_name 兜底
    if msg.sender_name:
        return msg.sender_name
    # 4) 房主昵称兜底
    if room and room.owner_id:
        owner = (await db.execute(select(User).where(User.id == room.owner_id))).scalar_one_or_none()
        if owner:
            return owner.nickname or owner.username or "AI"
    return "AI"


async def resolve_user_name(db, user_id: int | None) -> str | None:
    """真人用户昵称（昵称优先，回退用户名）。"""
    if not user_id:
        return None
    u = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if not u:
        return None
    return u.nickname or u.username


async def prefetch_ai_names(db, msgs, room) -> dict[int, str]:
    """批量解析一批消息的 AI 归属名，返回 {message_id: name}。

    优先级与 `resolve_ai_name_for_message` 完全一致（消息级 character_id → 房间角色名 →
    sender_name 冗余 → 房主昵称 → "AI"），但整批只打 1~2 次库。

    为什么需要：`prepare_messages` 组装群聊 Prompt 时原本在 for 循环里逐条调用
    `resolve_ai_name_for_message`，每条最多 3 次查询 × 最多 20 条历史 = 每次发消息多打
    几十次库（热路径 N+1）。改用本函数一次预取即可。
    """
    char_ids: set[int] = set()
    for m in msgs:
        if m.role == "assistant" and m.character_id:
            char_ids.add(m.character_id)
    if room and room.character_id:
        char_ids.add(room.character_id)
    name_map: dict[int, str] = {}
    if char_ids:
        res = await db.execute(select(Character).where(Character.id.in_(char_ids)))
        name_map = {c.id: c.name for c in res.scalars().all()}
    room_name = name_map.get(room.character_id) if (room and room.character_id) else None
    owner_name: str | None = None
    out: dict[int, str] = {}
    for m in msgs:
        name = name_map.get(m.character_id) if m.character_id else None
        if not name:
            name = room_name
        if not name:
            name = m.sender_name
        if not name and room and room.owner_id:
            if owner_name is None:
                owner = (await db.execute(select(User).where(User.id == room.owner_id))).scalar_one_or_none()
                owner_name = (owner.nickname or owner.username or "AI") if owner else "AI"
            name = owner_name
        out[m.id] = name or "AI"
    return out
