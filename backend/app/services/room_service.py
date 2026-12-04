from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.chat_room import ChatRoom
from app.models.character import Character
from app.models.group_member import GroupMember
from app.models.room_character import RoomCharacter
from app.models.user import User
from app.services.group_context import invalidate_group_cache


class RoomService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def create_room(self, owner_id: int, name: str | None, type_: str, scene_id: int | None = None, ai_enabled: bool = True, character_id: int | None = None, character_ids: list[int] | None = None) -> ChatRoom:
        room = ChatRoom(name=name, type=type_, owner_id=owner_id, scene_id=scene_id, ai_enabled=ai_enabled, character_id=character_id)
        self.db.add(room)
        await self.db.flush()
        member = GroupMember(room_id=room.id, user_id=owner_id, role="owner")
        self.db.add(member)
        # 群聊：一次拉入多个已创建的角色（只允许拉入属于房主自己的角色，
        # 防止把他人角色拉进自己房间——人设会进 Prompt、导演会让其发言、故事写进对方角色名下）
        if character_ids:
            owned = await self.db.execute(
                select(Character.id).where(Character.id.in_(character_ids), Character.owner_id == owner_id)
            )
            allowed = {cid for (cid,) in owned.all()}
            for cid in character_ids:
                if cid in allowed:
                    self.db.add(RoomCharacter(room_id=room.id, character_id=cid))
        await self.db.commit()
        await self.db.refresh(room)
        return room

    async def get_user_rooms(self, user_id: int) -> list[ChatRoom]:
        result = await self.db.execute(
            select(ChatRoom)
            .join(GroupMember, GroupMember.room_id == ChatRoom.id)
            .where(GroupMember.user_id == user_id)
            # 置顶在前（pinned_at DESC：MySQL 中 NULL 最小排最后），其余按创建时间倒序
            .order_by(ChatRoom.pinned_at.desc(), ChatRoom.created_at.desc())
        )
        return list(result.scalars().all())

    async def set_pinned(self, room_id: int, user_id: int, pinned: bool) -> ChatRoom | None:
        """置顶/取消置顶群聊（仅房主可操作）。"""
        room = await self.get_room(room_id)
        if not room or room.owner_id != user_id:
            return None
        room.pinned_at = datetime.now(timezone.utc).replace(tzinfo=None) if pinned else None
        await self.db.commit()
        await self.db.refresh(room)
        return room

    async def get_room(self, room_id: int) -> ChatRoom | None:
        result = await self.db.execute(select(ChatRoom).where(ChatRoom.id == room_id))
        return result.scalar_one_or_none()

    async def is_member(self, room_id: int, user_id: int) -> bool:
        result = await self.db.execute(
            select(GroupMember).where(GroupMember.room_id == room_id, GroupMember.user_id == user_id)
        )
        return result.scalar_one_or_none() is not None

    async def add_member(self, room_id: int, user_id: int, role: str = "member") -> GroupMember:
        # 幂等：已在群里直接返回。
        # 【修复 2026-10-03】group_members 有 (room_id,user_id) 唯一约束，原先无条件 INSERT，
        # 重复拉人（重复点击/并发）会抛 IntegrityError → 路由未捕获 → 500。
        existing = (await self.db.execute(
            select(GroupMember).where(GroupMember.room_id == room_id, GroupMember.user_id == user_id)
        )).scalar_one_or_none()
        if existing is not None:
            return existing
        member = GroupMember(room_id=room_id, user_id=user_id, role=role)
        self.db.add(member)
        await self.db.commit()
        await self.db.refresh(member)
        invalidate_group_cache(room_id)
        return member

    async def remove_member(self, room_id: int, user_id: int) -> bool:
        result = await self.db.execute(
            select(GroupMember).where(GroupMember.room_id == room_id, GroupMember.user_id == user_id)
        )
        member = result.scalar_one_or_none()
        if not member:
            return False
        await self.db.delete(member)
        await self.db.commit()
        invalidate_group_cache(room_id)
        return True

    # ---- 群聊角色（AI 成员）管理 ----
    async def get_room_characters(self, room_id: int) -> list[Character]:
        result = await self.db.execute(
            select(Character).join(RoomCharacter, RoomCharacter.character_id == Character.id)
            .where(
                RoomCharacter.room_id == room_id,
                # 软删角色（is_active=False）不应再作为群成员出现（与 director/group_context 口径一致）
                Character.is_active == True,  # noqa: E712
            )
            .order_by(RoomCharacter.id)
        )
        return list(result.scalars().all())

    async def add_characters(self, room_id: int, character_ids: list[int], owner_id: int | None = None) -> list[Character]:
        """把角色拉进群；已存在的自动跳过。返回群内当前角色列表。

        owner_id 非空时只允许拉入属于该用户的角色（防止把他人的角色拉进自己的房间）。
        """
        ids = list(character_ids or [])
        if owner_id is not None and ids:
            owned = await self.db.execute(
                select(Character.id).where(Character.id.in_(ids), Character.owner_id == owner_id)
            )
            allowed = {cid for (cid,) in owned.all()}
            ids = [cid for cid in ids if cid in allowed]
        for cid in ids:
            exists = await self.db.execute(
                select(RoomCharacter).where(RoomCharacter.room_id == room_id, RoomCharacter.character_id == cid)
            )
            if exists.scalar_one_or_none() is None:
                self.db.add(RoomCharacter(room_id=room_id, character_id=cid))
        await self.db.commit()
        invalidate_group_cache(room_id)
        return await self.get_room_characters(room_id)

    async def remove_character(self, room_id: int, character_id: int) -> bool:
        result = await self.db.execute(
            select(RoomCharacter).where(RoomCharacter.room_id == room_id, RoomCharacter.character_id == character_id)
        )
        rc = result.scalar_one_or_none()
        if not rc:
            return False
        await self.db.delete(rc)
        await self.db.commit()
        invalidate_group_cache(room_id)
        return True

    async def get_members(self, room_id: int) -> list[dict]:
        result = await self.db.execute(
            select(GroupMember, User)
            .join(User, User.id == GroupMember.user_id)
            .where(GroupMember.room_id == room_id)
        )
        members = []
        for gm, user in result.all():
            members.append({
                "user_id": user.id,
                "username": user.username,
                "nickname": user.nickname,
                "avatar_url": user.avatar_url,
                "role": gm.role,
            })
        return members

    async def update_scene(self, room_id: int, scene_id: int | None) -> ChatRoom | None:
        room = await self.get_room(room_id)
        if not room:
            return None
        room.scene_id = scene_id
        await self.db.commit()
        await self.db.refresh(room)
        return room

    async def update_room(self, room_id: int, name: str | None = None, avatar_url: str | None = None, background_image: str | None = None) -> ChatRoom | None:
        """群设置：只更新传入的字段（None 表示不修改，需显式传 '' 才能清空）。"""
        room = await self.get_room(room_id)
        if not room:
            return None
        if name is not None:
            room.name = name
        if avatar_url is not None:
            room.avatar_url = avatar_url
        if background_image is not None:
            room.background_image = background_image
        await self.db.commit()
        await self.db.refresh(room)
        invalidate_group_cache(room_id)
        return room

    async def delete_room(self, room_id: int) -> bool:
        room = await self.get_room(room_id)
        if not room:
            return False
        # 硬删除：物理删除房间及其消息、成员、记忆、故事等全部关联数据，不可恢复。
        # 审核日志（moderation_logs / violation_records / complaints）按 user_id 独立留存，不受影响。
        from sqlalchemy import delete as _delete

        from app.models.message import ChatMessage
        from app.models.memory import Memory
        from app.models.role_memory import RoleMemory
        from app.models.memory_summary import MemorySummary
        from app.models.long_term_memory import LongTermMemory
        from app.models.story import StoryCandidate, StoryChapter, StoryFeedback, StoryState
        from app.models.room_character import RoomCharacter
        from app.models.group_member import GroupMember
        from app.models.director_state import AiDirectorState
        from app.models.proactive_log import AiProactiveLog
        from app.models.delegation_task import DelegationTask

        await self.db.execute(_delete(ChatMessage).where(ChatMessage.room_id == room_id))
        await self.db.execute(_delete(Memory).where(Memory.room_id == room_id))
        await self.db.execute(_delete(RoleMemory).where(RoleMemory.room_id == room_id))
        await self.db.execute(_delete(MemorySummary).where(MemorySummary.room_id == room_id))
        await self.db.execute(_delete(LongTermMemory).where(LongTermMemory.room_id == room_id))
        await self.db.execute(_delete(StoryCandidate).where(StoryCandidate.room_id == room_id))
        await self.db.execute(_delete(StoryChapter).where(StoryChapter.room_id == room_id))
        await self.db.execute(_delete(StoryFeedback).where(StoryFeedback.room_id == room_id))
        await self.db.execute(_delete(StoryState).where(StoryState.room_id == room_id))
        await self.db.execute(_delete(RoomCharacter).where(RoomCharacter.room_id == room_id))
        await self.db.execute(_delete(GroupMember).where(GroupMember.room_id == room_id))
        await self.db.execute(_delete(AiDirectorState).where(AiDirectorState.room_id == room_id))
        await self.db.execute(_delete(AiProactiveLog).where(AiProactiveLog.room_id == room_id))
        await self.db.execute(_delete(DelegationTask).where(DelegationTask.group_room_id == room_id))
        await self.db.execute(_delete(DelegationTask).where(DelegationTask.private_room_id == room_id))

        await self.db.delete(room)
        await self.db.commit()
        invalidate_group_cache(room_id)
        return True
