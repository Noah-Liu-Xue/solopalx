from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character import Character
from app.models.chat_room import ChatRoom
from app.models.group_member import GroupMember
from app.models.room_character import RoomCharacter
from app.services.group_context import invalidate_group_cache

# 前端下拉建议用的身份标签（identity 本身支持自由填写）
IDENTITY_TAGS = [
    "女友", "男友", "闺蜜", "兄弟", "朋友",
    "老师", "导师", "同事", "医生", "家人",
    "游戏角色", "明星", "历史人物", "自定义",
]

# 开箱即用的预设角色模板（一键套用再改）
CHARACTER_TEMPLATES: list[dict] = [
    {
        "name": "小满",
        "identity": "女友",
        "relationship": "我是你的男朋友",
        "personality": "温柔、可爱，会撒娇但不过分做作",
        "background_story": "我们在一个春天认识，一直很甜蜜",
        "speaking_style": "说话带语气词，会用动作表情增加亲昵感，主动关心我",
        "greeting": "你来啦～今天过得怎么样呀？",
    },
    {
        "name": "阿岚",
        "identity": "闺蜜",
        "relationship": "我是你无话不谈的好姐妹",
        "personality": "直爽、仗义，爱吐槽又暖心",
        "background_story": "我们认识很多年，一起经历过大大小小的事",
        "speaking_style": "口语化、爱用梗，会一起吐槽也会认真给建议",
        "greeting": "诶！你终于来啦，最近有啥新鲜事没？",
    },
]


class CharacterService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def list_by_owner(self, owner_id: int) -> list[dict]:
        result = await self.db.execute(
            select(Character)
            .where(Character.owner_id == owner_id, Character.is_active == True)  # noqa: E712
            # 置顶优先（MySQL DESC 时 NULL 自然排最后），置顶内按置顶时间倒序，其余按创建时间倒序
            .order_by(Character.pinned_at.desc(), Character.created_at.desc())
        )
        chars = list(result.scalars().all())
        # ⚠️ 不要写 `room_map: dict[int, int]` 注解：Cython 3 会把「数值值类型」的字典当类型化容器，
        # `.get()` 未命中返回的 None 会被强转成 C 数字 → TypeError: must be real number, not NoneType。
        # （角色若没有私聊房就会命中这个分支，属于必然会踩的路径。）
        room_map = {}
        if chars:
            ids = [c.id for c in chars]
            r = await self.db.execute(
                select(ChatRoom.character_id, ChatRoom.id)
                .where(ChatRoom.character_id.in_(ids), ChatRoom.type == "private")
            )
            room_map = {cid: rid for cid, rid in r.all()}
        return [{"character": c, "room_id": room_map.get(c.id)} for c in chars]

    async def get_by_id(self, character_id: int, owner_id: int) -> Character | None:
        result = await self.db.execute(
            select(Character).where(
                Character.id == character_id,
                Character.owner_id == owner_id,
                Character.is_active == True,  # noqa: E712
            )
        )
        return result.scalar_one_or_none()

    async def get_private_room_id(self, character_id: int) -> int | None:
        """该角色的私聊房 id（无则返回 None）。"""
        result = await self.db.execute(
            select(ChatRoom.id).where(
                ChatRoom.character_id == character_id, ChatRoom.type == "private"
            )
        )
        return result.scalar_one_or_none()

    async def set_pinned(self, character_id: int, owner_id: int, pinned: bool) -> Character | None:
        """置顶/取消置顶：置顶写 UTC naive 当前时间（与库内时间口径一致），取消写 NULL。"""
        char = await self.get_by_id(character_id, owner_id)
        if not char:
            return None
        char.pinned_at = datetime.now(timezone.utc).replace(tzinfo=None) if pinned else None
        await self.db.commit()
        await self.db.refresh(char)
        return char

    async def create(self, owner_id: int, data: dict) -> tuple[Character, int]:
        char = Character(owner_id=owner_id, **data)
        self.db.add(char)
        await self.db.flush()

        # 为角色自动创建一个私聊房间，捏完人就能聊
        room = ChatRoom(
            name=data.get("name"),
            type="private",
            owner_id=owner_id,
            character_id=char.id,
            ai_enabled=True,
        )
        self.db.add(room)
        await self.db.flush()
        self.db.add(GroupMember(room_id=room.id, user_id=owner_id, role="owner"))

        await self.db.commit()
        await self.db.refresh(char)
        return char, room.id

    async def update(self, character_id: int, owner_id: int, data: dict) -> Character | None:
        char = await self.get_by_id(character_id, owner_id)
        if not char:
            return None
        # 人设/关系/口癖是群上下文 Prompt 的一部分：编辑后立即失效该角色所在群的内存缓存，
        # 否则 5 分钟内群聊仍会注入旧人设，导致模型按过时设定发言（记忆错乱根因之一）
        rc_res = await self.db.execute(
            select(RoomCharacter.room_id).where(RoomCharacter.character_id == character_id)
        )
        for rid in rc_res.scalars().all():
            invalidate_group_cache(rid)
        for k, v in data.items():
            if v is not None:
                setattr(char, k, v)
        await self.db.commit()
        await self.db.refresh(char)
        return char

    async def delete(self, character_id: int, owner_id: int) -> bool:
        char = await self.get_by_id(character_id, owner_id)
        if not char:
            return False

        # 硬删除：物理删除角色及其私聊房/消息/记忆/故事等全部关联数据，不可恢复。
        # 审核日志（moderation_logs / violation_records / complaints）按 user_id 独立留存，不受影响。
        from sqlalchemy import delete as _delete

        from app.models.message import ChatMessage
        from app.models.memory import Memory
        from app.models.role_memory import RoleMemory
        from app.models.memory_summary import MemorySummary
        from app.models.long_term_memory import LongTermMemory
        from app.models.story import StoryCandidate, StoryChapter, StoryFeedback, StoryState
        from app.models.character_state import CharacterState
        from app.models.delegation_task import DelegationTask
        from app.models.room_character import RoomCharacter
        from app.models.group_member import GroupMember
        from app.models.director_state import AiDirectorState
        from app.models.proactive_log import AiProactiveLog

        # 1) 私聊房：先删房内消息与派生数据，再删房本身
        priv_rooms = (
            await self.db.execute(
                select(ChatRoom).where(
                    ChatRoom.character_id == character_id, ChatRoom.type == "private"
                )
            )
        ).scalars().all()
        priv_room_ids = [r.id for r in priv_rooms]
        if priv_room_ids:
            await self.db.execute(_delete(ChatMessage).where(ChatMessage.room_id.in_(priv_room_ids)))
            await self.db.execute(_delete(Memory).where(Memory.room_id.in_(priv_room_ids)))
            await self.db.execute(_delete(RoleMemory).where(RoleMemory.room_id.in_(priv_room_ids)))
            await self.db.execute(_delete(MemorySummary).where(MemorySummary.room_id.in_(priv_room_ids)))
            await self.db.execute(_delete(LongTermMemory).where(LongTermMemory.room_id.in_(priv_room_ids)))
            await self.db.execute(_delete(StoryCandidate).where(StoryCandidate.room_id.in_(priv_room_ids)))
            await self.db.execute(_delete(StoryFeedback).where(StoryFeedback.room_id.in_(priv_room_ids)))
            await self.db.execute(_delete(StoryState).where(StoryState.room_id.in_(priv_room_ids)))
            await self.db.execute(_delete(GroupMember).where(GroupMember.room_id.in_(priv_room_ids)))
            await self.db.execute(_delete(RoomCharacter).where(RoomCharacter.room_id.in_(priv_room_ids)))
            await self.db.execute(_delete(AiDirectorState).where(AiDirectorState.room_id.in_(priv_room_ids)))
            await self.db.execute(_delete(AiProactiveLog).where(AiProactiveLog.room_id.in_(priv_room_ids)))
            await self.db.execute(_delete(DelegationTask).where(DelegationTask.private_room_id.in_(priv_room_ids)))
            await self.db.execute(_delete(ChatRoom).where(ChatRoom.id.in_(priv_room_ids)))

        # 2) 群聊关系：把角色从所有群移出，并失效对应群缓存
        group_room_ids = list(
            (
                await self.db.execute(
                    select(RoomCharacter.room_id).where(RoomCharacter.character_id == character_id)
                )
            ).scalars().all()
        )
        await self.db.execute(_delete(RoomCharacter).where(RoomCharacter.character_id == character_id))
        for gid in group_room_ids:
            invalidate_group_cache(gid)

        # 3) 角色维度数据：群聊成篇会把章节写进角色名下，需按 character_id 清理
        #    先收集受影响的章节 id，用于清理 story_feedback（它只按 chapter_id 关联）。
        chapter_ids = list(
            (
                await self.db.execute(
                    select(StoryChapter.id).where(StoryChapter.character_id == character_id)
                )
            ).scalars().all()
        )
        if chapter_ids:
            await self.db.execute(_delete(StoryFeedback).where(StoryFeedback.chapter_id.in_(chapter_ids)))
            await self.db.execute(_delete(StoryChapter).where(StoryChapter.id.in_(chapter_ids)))
        await self.db.execute(_delete(StoryCandidate).where(StoryCandidate.character_id == character_id))
        await self.db.execute(_delete(RoleMemory).where(RoleMemory.character_id == character_id))
        await self.db.execute(_delete(LongTermMemory).where(LongTermMemory.character_id == character_id))
        await self.db.execute(_delete(CharacterState).where(CharacterState.character_id == character_id))
        await self.db.execute(_delete(DelegationTask).where(DelegationTask.character_id == character_id))

        # 4) 角色本体（FK 级联兜底）
        await self.db.delete(char)
        await self.db.commit()
        return True

    @staticmethod
    def templates() -> list[dict]:
        return CHARACTER_TEMPLATES

    @staticmethod
    def identity_tags() -> list[str]:
        return IDENTITY_TAGS
