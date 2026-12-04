from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.memory import Memory


class MemoryService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_by_room(self, room_id: int) -> list[Memory]:
        result = await self.db.execute(
            select(Memory)
            .where(Memory.room_id == room_id)
            .order_by(Memory.importance.desc(), Memory.created_at.desc())
        )
        return list(result.scalars().all())

    async def get_by_id(self, memory_id: int) -> Memory | None:
        result = await self.db.execute(select(Memory).where(Memory.id == memory_id))
        return result.scalar_one_or_none()

    async def add(self, room_id: int, content: str, type_: str = "fact", importance: int = 3, source_id: int | None = None, source_type: str | None = None, commit: bool = True) -> Memory:
        """写一条房间记忆。

        commit=False：只 flush，把提交交给调用方（用于「一轮提取出多条事实」时合并成一次提交）。
        ⚠️ 实测每次 COMMIT 约 7.4ms（`flush_log_at_trx_commit=1` + `sync_binlog=1`，每次 ≥2 次 fsync），
        因此 N 条事实 = N 次提交。批量化后只提交一次，且整批原子（要么都进去、要么都回滚）。
        默认 True 保持既有调用方行为不变。
        """
        mem = Memory(room_id=room_id, content=content, type=type_, importance=importance, source_id=source_id, source_type=source_type)
        self.db.add(mem)
        if commit:
            await self.db.commit()
        else:
            await self.db.flush()
        await self.db.refresh(mem)
        return mem

    async def update(
        self,
        memory_id: int,
        content: str | None = None,
        type_: str | None = None,
        importance: int | None = None,
    ) -> Memory | None:
        mem = await self.get_by_id(memory_id)
        if not mem:
            return None
        if content is not None:
            mem.content = content
        if type_ is not None:
            mem.type = type_
        if importance is not None:
            mem.importance = importance
        await self.db.commit()
        await self.db.refresh(mem)
        return mem

    async def delete(self, memory_id: int) -> bool:
        mem = await self.get_by_id(memory_id)
        if not mem:
            return False
        await self.db.delete(mem)
        await self.db.commit()
        return True

    async def delete_by_content(self, room_id: int, contents: list[str]) -> int:
        """按内容精确删除房间记忆（撤回/删除消息时清理已提取的事实）。返回删除条数。"""
        cleaned = [c.strip() for c in contents if c and c.strip()]
        if not cleaned:
            return 0
        result = await self.db.execute(
            select(Memory).where(Memory.room_id == room_id, Memory.content.in_(cleaned))
        )
        rows = list(result.scalars().all())
        for r in rows:
            await self.db.delete(r)
        if rows:
            await self.db.commit()
        return len(rows)
