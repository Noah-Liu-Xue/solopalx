"""群聊上下文构建：把群名称、公告、成员列表（真人 + AI）注入生成 Prompt。

问题背景：AI 在群里发言时不知道群叫什么、群里有哪些人、谁是用户谁是 AI、各自昵称和人设，
导致称呼错误、发言不自然。此模块在每次生成群聊回复/自聊/委派发言前调用，查库组装成员列表，
群名称必注入，成员过多时按「最近 7 天活跃度」截断；跨会话委派复用同一套加载逻辑。

缓存：成员列表变动不频繁，内存 TTL 缓存 5 分钟（项目无 Redis）；成员变更时调用
invalidate_group_cache() 主动失效。
"""
import time
from datetime import timedelta
from typing import Optional

from sqlalchemy import select, func

from app.models.chat_room import ChatRoom
from app.models.character import Character
from app.models.group_member import GroupMember
from app.models.message import ChatMessage
from app.models.room_character import RoomCharacter
from app.models.user import User
from app.services.task_queue import utc_now

# 内存 TTL 缓存：room_id -> (过期时间戳, 成员数据)
_cache: dict[int, tuple[float, dict]] = {}
CACHE_TTL_S = 300       # 5 分钟
MAX_MEMBERS = 10        # 注入成员上限，超出截断
MAX_CONTEXT_CHARS = 1200  # 群上下文总字符上限：大群 + 长人设会把这行系统提示撑爆、成倍消耗 token
ACTIVE_WINDOW_DAYS = 7  # 「最近活跃」统计窗口


def invalidate_group_cache(room_id: int) -> None:
    """成员/群信息变更时调用，强制下次重新查库。"""
    _cache.pop(room_id, None)


def _truncate(text: Optional[str], n: int) -> str:
    text = (text or "").strip().replace("\n", " ")
    return text if len(text) <= n else text[:n] + "…"


async def load_group_members(db, room_id: int) -> dict:
    """查群信息 + 成员列表（真人用户 + AI 角色，带活跃度），带 5 分钟 TTL 缓存。"""
    now = time.time()
    hit = _cache.get(room_id)
    if hit and hit[0] > now:
        return hit[1]

    room = (await db.execute(select(ChatRoom).where(ChatRoom.id == room_id))).scalar_one_or_none()

    # 真人成员：group_members + users
    users: list[dict] = []
    if room is not None:
        rows = await db.execute(
            select(GroupMember, User)
            .join(User, User.id == GroupMember.user_id)
            .where(GroupMember.room_id == room_id)
        )
        for gm, u in rows.all():
            users.append({
                "id": None,
                "nickname": u.nickname or u.username or "用户",
                "member_type": "user",
                "role_in_group": gm.role,
                "persona": None,
                "relationship": None,
                "active": 0,
            })

    # AI 成员：room_characters + characters，按最近 7 天发言次数排序（活跃优先）
    # 软删角色（is_active=False）不再出现在群成员里（否则 AI 会以为它还在群里并提到它）
    chars = (
        await db.execute(
            select(Character).join(RoomCharacter, RoomCharacter.character_id == Character.id)
            .where(
                RoomCharacter.room_id == room_id,
                Character.is_active == True,  # noqa: E712
            ).order_by(RoomCharacter.id)
        )
    ).scalars().all()
    ai: list[dict] = []
    if chars:
        since = utc_now() - timedelta(days=ACTIVE_WINDOW_DAYS)
        cnt_res = await db.execute(
            select(ChatMessage.sender_name, func.count(ChatMessage.id))
            .where(
                ChatMessage.room_id == room_id,
                ChatMessage.role == "assistant",
                ChatMessage.created_at >= since,
                ChatMessage.deleted_at.is_(None),
            )
            .group_by(ChatMessage.sender_name)
        )
        counts = dict(cnt_res.all())
        for c in chars:
            persona = "、".join(x for x in [c.identity, c.personality] if x)
            ai.append({
                "id": c.id,
                "nickname": c.name,
                "member_type": "ai",
                "role_in_group": "member",
                "persona": _truncate(persona, 60),
                "relationship": _truncate(c.relationship, 40),
                "active": counts.get(c.name, 0),
            })
        ai.sort(key=lambda x: x["active"], reverse=True)

    data = {
        "room_id": room_id,
        "name": room.name if room else None,
        "announcement": room.announcement if room else None,
        "users": users,
        "ai": ai,
    }
    _cache[room_id] = (now + CACHE_TTL_S, data)
    return data


def _member_line(m: dict, *, is_me: bool = False) -> str:
    who = f"- 你：{m['nickname']}" if is_me else f"- {m['nickname']}"
    if m["member_type"] == "user":
        desc = f"（用户，{m['role_in_group']}）"
    else:
        persona = m["persona"] or "AI"
        rel = f"，与你的关系：{m['relationship']}" if m["relationship"] else ""
        desc = f"（AI，{persona}{rel}）"
    return who + desc


async def build_group_context(db, room_id: int, speaker_character_id: Optional[int] = None, user_name: Optional[str] = None) -> str:
    """组装「你正在参与群聊…」系统提示片段。

    - speaker_character_id 传入（自聊/委派等以某个角色身份发言）时，标记「你：xxx」；
    - 不传（群聊回复由模型按人设选谁开口）时，平铺所有成员；
    - user_name 传入时，明确标注「正在和你对话的用户」叫什么名字，让 AI 能答出「用户是谁」；
    - 群名称必注入；成员过多按活跃度截断到 MAX_MEMBERS。
    """
    data = await load_group_members(db, room_id)
    name = data.get("name") or "群聊"
    lines = [f"你正在参与群聊「{name}」。"]
    ann = data.get("announcement")
    if ann:
        lines.append(f"群公告：{ann}")

    # 明确告诉模型：正在对话的用户（我）是谁。这是 AI 能答出「用户叫什么名字」的关键。
    if user_name:
        lines.append(f"正在和你对话的用户叫「{user_name}」。")

    members = list(data.get("users", [])) + list(data.get("ai", []))
    candidates = members[:MAX_MEMBERS]
    # 总字符数硬上限（原实现仅按成员数 MAX_MEMBERS 截断）：成员多、人设长时这段提示可达数千字，
    # 每次群聊请求都重复注入 → token 成倍浪费。这里在成员数截断之外再按累计字符数截一刀，
    # 超出时停止列出后续成员，并在末尾保留「更多成员未列出」提示。
    hint = "（更多成员未列出）"
    budget = MAX_CONTEXT_CHARS - len("\n".join(lines)) - len("\n" + hint)
    listed_ids: set = set()
    member_lines: list[str] = []
    for m in candidates:
        is_me = speaker_character_id is not None and m.get("id") == speaker_character_id
        line = _member_line(m, is_me=is_me)
        if budget - len(line) < 0:
            break
        member_lines.append(line)
        listed_ids.add(m.get("id"))
        budget -= len(line) + 1
    lines.extend(member_lines)
    # 当前发言角色被截断未列出时，仍要标注「你」是谁
    if speaker_character_id is not None and speaker_character_id not in listed_ids:
        speaker = next((m for m in members if m.get("id") == speaker_character_id), None)
        if speaker:
            lines.append(_member_line(speaker, is_me=True))

    rest = len(members) - len(member_lines)
    if rest > 0:
        lines.append(hint)
    return "\n".join(lines)
