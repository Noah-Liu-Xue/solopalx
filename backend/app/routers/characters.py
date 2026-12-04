from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.dependencies import get_current_user
from app.models.user import User
from app.schemas.character import (
    CharacterCreate,
    CharacterUpdate,
    CharacterResponse,
    CharacterTemplate,
    CharacterPinRequest,
)
from app.services.character_service import CharacterService
from app.utils.file_upload import save_upload

router = APIRouter(prefix="/api/characters", tags=["characters"])


@router.get("/templates", response_model=list[CharacterTemplate])
async def get_templates(user: User = Depends(get_current_user)):
    return CharacterService.templates()


@router.get("/identity-tags")
async def get_identity_tags(user: User = Depends(get_current_user)):
    return {"tags": CharacterService.identity_tags()}


@router.get("")
async def list_characters(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    svc = CharacterService(db)
    entries = await svc.list_by_owner(user.id)
    items = []
    for entry in entries:
        resp = CharacterResponse.model_validate(entry["character"])
        resp.room_id = entry["room_id"]
        items.append(resp)
    return items


@router.post("", response_model=CharacterResponse)
async def create_character(
    req: CharacterCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    svc = CharacterService(db)
    char, room_id = await svc.create(user.id, req.model_dump())
    resp = CharacterResponse.model_validate(char)
    resp.room_id = room_id
    return resp


@router.get("/{character_id}", response_model=CharacterResponse)
async def get_character(
    character_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    svc = CharacterService(db)
    char = await svc.get_by_id(character_id, user.id)
    if not char:
        raise HTTPException(status_code=404, detail="角色不存在")
    resp = CharacterResponse.model_validate(char)
    # 回填私聊房 id：编辑角色页需要它来「清空聊天记录」
    resp.room_id = await svc.get_private_room_id(character_id)
    return resp


@router.put("/{character_id}", response_model=CharacterResponse)
async def update_character(
    character_id: int,
    req: CharacterUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    svc = CharacterService(db)
    char = await svc.update(character_id, user.id, req.model_dump(exclude_unset=True))
    if not char:
        raise HTTPException(status_code=404, detail="角色不存在")
    return char


@router.put("/{character_id}/pin")
async def pin_character(
    character_id: int,
    req: CharacterPinRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """置顶/取消置顶角色卡片。"""
    svc = CharacterService(db)
    char = await svc.set_pinned(character_id, user.id, req.pinned)
    if not char:
        raise HTTPException(status_code=404, detail="角色不存在")
    return {"code": 200, "pinned": req.pinned, "msg": "已置顶" if req.pinned else "已取消置顶"}


@router.delete("/{character_id}")
async def delete_character(
    character_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    svc = CharacterService(db)
    if not await svc.delete(character_id, user.id):
        raise HTTPException(status_code=404, detail="角色不存在")
    return {"code": 200, "msg": "删除成功"}


@router.post("/{character_id}/upload-avatar")
async def upload_character_avatar(
    character_id: int,
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    svc = CharacterService(db)
    char = await svc.get_by_id(character_id, user.id)
    if not char:
        raise HTTPException(status_code=404, detail="角色不存在")
    content = await file.read()
    try:
        filename = save_upload(content, file.filename or "avatar.png", "avatars")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    char.avatar_url = filename
    await db.commit()
    return {"code": 200, "data": f"/uploads/avatars/{filename}", "msg": "上传成功"}


@router.post("/{character_id}/upload-background")
async def upload_character_background(
    character_id: int,
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    svc = CharacterService(db)
    char = await svc.get_by_id(character_id, user.id)
    if not char:
        raise HTTPException(status_code=404, detail="角色不存在")
    content = await file.read()
    try:
        filename = save_upload(content, file.filename or "bg.png", "backgrounds")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    char.background_image = filename
    await db.commit()
    return {"code": 200, "data": f"/uploads/backgrounds/{filename}", "msg": "上传成功"}
