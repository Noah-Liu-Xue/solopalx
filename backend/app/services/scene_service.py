from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.scene import Scene


class SceneService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def list_by_owner(self, owner_id: int) -> list[Scene]:
        result = await self.db.execute(
            select(Scene).where(Scene.owner_id == owner_id).order_by(Scene.created_at.desc())
        )
        return list(result.scalars().all())

    async def get_by_id(self, scene_id: int) -> Scene | None:
        result = await self.db.execute(select(Scene).where(Scene.id == scene_id))
        return result.scalar_one_or_none()

    async def create(self, owner_id: int, **kwargs) -> Scene:
        scene = Scene(owner_id=owner_id, **kwargs)
        self.db.add(scene)
        await self.db.commit()
        await self.db.refresh(scene)
        return scene

    async def update(self, scene_id: int, **kwargs) -> Scene | None:
        scene = await self.get_by_id(scene_id)
        if not scene:
            return None
        for k, v in kwargs.items():
            if v is not None:
                setattr(scene, k, v)
        await self.db.commit()
        await self.db.refresh(scene)
        return scene

    async def delete(self, scene_id: int) -> bool:
        scene = await self.get_by_id(scene_id)
        if not scene:
            return False
        await self.db.delete(scene)
        await self.db.commit()
        return True
