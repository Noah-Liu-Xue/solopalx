from fastapi import APIRouter, Depends, UploadFile, File, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.dependencies import get_current_user
from app.models.user import User
from app.schemas.user import UserConfigResponse, UserConfigUpdate
from app.utils.file_upload import save_upload

router = APIRouter(prefix="/api/users", tags=["users"])


@router.get("/me/config", response_model=UserConfigResponse)
async def get_config(user: User = Depends(get_current_user)):
    return user


@router.put("/me/config")
async def update_config(
    body: UserConfigUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(user, field, value)
    await db.commit()
    await db.refresh(user)
    return {"code": 200, "msg": "更新成功"}


@router.post("/me/upload-background")
async def upload_background(
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    content = await file.read()
    try:
        filename = save_upload(content, file.filename or "bg.png", "backgrounds")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    user.background_image = filename
    await db.commit()
    return {"code": 200, "data": f"/uploads/backgrounds/{filename}", "msg": "上传成功"}


@router.post("/me/upload-avatar")
async def upload_avatar(
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    content = await file.read()
    try:
        filename = save_upload(content, file.filename or "avatar.png", "avatars")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    user.avatar_url = filename
    await db.commit()
    return {"code": 200, "data": f"/uploads/avatars/{filename}", "msg": "上传成功"}
