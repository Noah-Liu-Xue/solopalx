from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.dependencies import get_current_user
from app.models.user import User
from app.schemas.scene import CreateSceneRequest, UpdateSceneRequest, SceneResponse
from app.services.scene_service import SceneService

router = APIRouter(prefix="/api/scenes", tags=["scenes"])


@router.get("")
async def list_scenes(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    svc = SceneService(db)
    scenes = await svc.list_by_owner(user.id)
    return [SceneResponse.model_validate(s) for s in scenes]


@router.post("")
async def create_scene(
    req: CreateSceneRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    svc = SceneService(db)
    scene = await svc.create(user.id, **req.model_dump())
    return SceneResponse.model_validate(scene)


@router.get("/{scene_id}")
async def get_scene(
    scene_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    svc = SceneService(db)
    scene = await svc.get_by_id(scene_id)
    if not scene or scene.owner_id != user.id:
        raise HTTPException(status_code=404, detail="场景不存在")
    return SceneResponse.model_validate(scene)


@router.put("/{scene_id}")
async def update_scene(
    scene_id: int,
    req: UpdateSceneRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    svc = SceneService(db)
    scene = await svc.get_by_id(scene_id)
    if not scene or scene.owner_id != user.id:
        raise HTTPException(status_code=404, detail="场景不存在")
    updated = await svc.update(scene_id, **req.model_dump(exclude_unset=True))
    return SceneResponse.model_validate(updated)


@router.delete("/{scene_id}")
async def delete_scene(
    scene_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    svc = SceneService(db)
    scene = await svc.get_by_id(scene_id)
    if not scene or scene.owner_id != user.id:
        raise HTTPException(status_code=404, detail="场景不存在")
    await svc.delete(scene_id)
    return {"code": 200, "msg": "删除成功"}
