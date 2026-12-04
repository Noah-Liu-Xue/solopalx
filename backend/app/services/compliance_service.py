"""合规：投诉申诉 + 用户数据导出/删除服务。

- 投诉申诉：用户提交、管理员处理（7 个工作日内）。
- 数据导出：将用户所有数据导出为 JSON。
- 数据删除：一键删除用户所有聊天记录/故事/角色（不可恢复），符合《个人信息保护法》删除权。
"""
import json
from datetime import datetime, timezone

from sqlalchemy import select, func, or_
from sqlalchemy.ext.asyncio import AsyncSession

from app.utils.time import utc_iso as _iso

from app.models.moderation import Complaint
from app.models.character import Character
from app.models.chat_room import ChatRoom
from app.models.message import ChatMessage
from app.models.memory import Memory
from app.models.story import StoryCandidate, StoryChapter, StoryState, StoryFeedback
from app.models.role_memory import RoleMemory
from app.models.long_term_memory import LongTermMemory
from app.models.memory_summary import MemorySummary
from app.models.proactive_log import AiProactiveLog
from app.models.character_state import CharacterState
from app.models.director_state import AiDirectorState
from app.models.group_member import GroupMember
from app.models.room_character import RoomCharacter
from app.models.delegation_task import DelegationTask
from app.models.user_pref import UserPref
from app.models.user_api_key import UserApiKey
from app.models.scene import Scene
from app.models.delay_task import DelayTask
from app.utils.logger import get_logger

logger = get_logger("compliance")


def _now_utc() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class ComplaintService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def create(self, user_id: int, type_: str, description: str) -> Complaint:
        c = Complaint(user_id=user_id, type=type_, description=description.strip()[:2000])
        self.db.add(c)
        await self.db.commit()
        await self.db.refresh(c)
        return c

    async def list_mine(self, user_id: int) -> list[dict]:
        result = await self.db.execute(
            select(Complaint).where(Complaint.user_id == user_id).order_by(Complaint.created_at.desc())
        )
        return [self._to_dict(c) for c in result.scalars().all()]

    async def list_all(self, page: int, page_size: int, status: str | None) -> dict:
        q = select(Complaint)
        if status:
            q = q.where(Complaint.status == status)
        total = (await self.db.execute(select(func.count(Complaint.id)))).scalar() or 0
        rows = (
            await self.db.execute(
                q.order_by(Complaint.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
            )
        ).scalars().all()
        return {"total": total, "items": [self._to_dict(c) for c in rows]}

    async def resolve(self, complaint_id: int, status: str, reply: str | None) -> bool:
        c = (await self.db.execute(select(Complaint).where(Complaint.id == complaint_id))).scalar_one_or_none()
        if c is None:
            return False
        c.status = status
        if reply:
            c.admin_reply = reply.strip()
        if status in ("resolved", "rejected"):
            c.resolved_at = _now_utc()
        await self.db.commit()
        return True

    @staticmethod
    def _to_dict(c: Complaint) -> dict:
        return {
            "id": c.id,
            "user_id": c.user_id,
            "type": c.type,
            "description": c.description,
            "status": c.status,
            "admin_reply": c.admin_reply,
            "created_at": _iso(c.created_at),
            "resolved_at": _iso(c.resolved_at),
        }


class DataService:
    """用户数据导出 / 一键删除。"""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def export_user_data(self, user_id: int) -> dict:
        """导出用户全部数据（角色、房间、消息、记忆、故事）为 JSON 结构。"""
        chars = (await self.db.execute(
            select(Character).where(Character.owner_id == user_id)
        )).scalars().all()

        rooms = (await self.db.execute(
            select(ChatRoom).where(ChatRoom.owner_id == user_id)
        )).scalars().all()
        room_ids = [r.id for r in rooms]

        messages = []
        memories = []
        chapters = []
        if room_ids:
            messages = (await self.db.execute(
                select(ChatMessage).where(ChatMessage.room_id.in_(room_ids))
            )).scalars().all()
            memories = (await self.db.execute(
                select(Memory).where(Memory.room_id.in_(room_ids))
            )).scalars().all()
            chapters = (await self.db.execute(
                select(StoryChapter).where(StoryChapter.room_id.in_(room_ids))
            )).scalars().all()

        return {
            "exported_at": _iso(_now_utc()),
            "user_id": user_id,
            "characters": [
                {"id": c.id, "name": c.name, "created_at": _iso(c.created_at)}
                for c in chars
            ],
            "rooms": [
                {"id": r.id, "character_id": r.character_id, "type": r.type}
                for r in rooms
            ],
            "messages": [
                {"id": m.id, "room_id": m.room_id, "role": m.role, "content": m.content,
                 "created_at": _iso(m.created_at)}
                for m in messages
            ],
            "memories": [
                {"id": m.id, "room_id": m.room_id, "content": m.content}
                for m in memories
            ],
            "stories": [
                {"id": c.id, "room_id": c.room_id, "title": c.title, "content": c.content}
                for c in chapters
            ],
        }

    async def delete_user_data(self, user_id: int) -> int:
        """一键删除用户所有数据（角色/房间/消息/记忆/故事/派生摘要/调度任务），不可恢复。

        不依赖数据库级 ON DELETE CASCADE——旧库可能缺 FK 约束、或引擎非 InnoDB 导致外键不生效，
        故逐表显式清理所有含个人隐私的派生数据，确保符合《个人信息保护法》删除权。
        账号本身保留（否则无法继续使用）。返回删除的消息数（近似规模）。
        """
        chars = (await self.db.execute(
            select(Character).where(Character.owner_id == user_id)
        )).scalars().all()
        rooms = (await self.db.execute(
            select(ChatRoom).where(ChatRoom.owner_id == user_id)
        )).scalars().all()
        char_ids = [c.id for c in chars]
        room_ids = [r.id for r in rooms]

        async def _delete_by(model, col, values):
            """按列值 IN 批量显式删除，返回删除行数。values 为空时跳过。"""
            if not values:
                return 0
            rows = (await self.db.execute(select(model).where(col.in_(values)))).scalars().all()
            for r in rows:
                await self.db.delete(r)
            return len(rows)

        # 1) 委派任务（original_request 存用户私聊原文）：先取 id，用于清理其调度任务
        delegation_ids = [
            tid for tid in (await self.db.execute(
                select(DelegationTask.id).where(DelegationTask.user_id == user_id)
            )).scalars().all()
        ]

        # 2) 房间维度派生数据：消息/记忆/故事/中期摘要/导演状态/主动日志/群成员/角色挂载
        deleted_msg = 0
        if room_ids:
            for model in (ChatMessage, Memory, StoryCandidate, StoryChapter, StoryState,
                          StoryFeedback, MemorySummary, AiDirectorState,
                          AiProactiveLog, GroupMember, RoomCharacter):
                n = await _delete_by(model, model.room_id, room_ids)
                if model is ChatMessage:
                    deleted_msg = n

        # 3) 角色维度派生数据：角色状态 / 角色记忆 / 长期记忆
        if char_ids:
            for model in (CharacterState, RoleMemory, LongTermMemory):
                await _delete_by(model, model.character_id, char_ids)

        # 4) 用户维度派生数据：委派任务 / 偏好 / 自带 Key / 场景 / 群成员身份
        await _delete_by(DelegationTask, DelegationTask.user_id, [user_id])
        await _delete_by(UserPref, UserPref.user_id, [user_id])
        await _delete_by(UserApiKey, UserApiKey.user_id, [user_id])
        await _delete_by(Scene, Scene.owner_id, [user_id])
        await _delete_by(GroupMember, GroupMember.user_id, [user_id])

        # 5) 调度任务：scope_key 用字符串引用房间/委派任务，删房后成孤儿任务会被调度器反复捞起
        if room_ids or delegation_ids:
            conds = []
            for rid in room_ids:
                conds.append(DelayTask.scope_key == f"group:{rid}")
                conds.append(DelayTask.scope_key.like(f"private:{rid}:%"))
            for did in delegation_ids:
                conds.append(DelayTask.scope_key == f"delegation:{did}")
            tasks = (await self.db.execute(
                select(DelayTask).where(or_(*conds))
            )).scalars().all()
            for t in tasks:
                await self.db.delete(t)

        # 6) 房间
        for r in rooms:
            await self.db.delete(r)

        # 7) 角色
        for c in chars:
            await self.db.delete(c)

        await self.db.commit()
        return deleted_msg
