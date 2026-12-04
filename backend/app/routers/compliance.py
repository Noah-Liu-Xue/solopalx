"""合规：投诉申诉 + 用户数据导出/删除接口。"""
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.dependencies import get_current_user
from app.models.user import User
from app.services.compliance_service import ComplaintService, DataService

router = APIRouter(prefix="/api/user", tags=["compliance"])


class ComplaintRequest(BaseModel):
    type: str  # ai_content / account / privacy / other
    description: str


# ------------------------------------------------------------------ 投诉与申诉
@router.post("/complaints")
async def create_complaint(
    req: ComplaintRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if req.type not in ("ai_content", "account", "privacy", "other"):
        raise HTTPException(status_code=400, detail="投诉类型无效")
    if not req.description.strip():
        raise HTTPException(status_code=400, detail="描述不能为空")
    svc = ComplaintService(db)
    c = await svc.create(user.id, req.type, req.description)
    return {"code": 200, "msg": "已提交，我们将在 7 个工作日内处理", "id": c.id}


@router.get("/complaints")
async def list_my_complaints(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    svc = ComplaintService(db)
    return {"items": await svc.list_mine(user.id)}


# ------------------------------------------------------------------ 数据导出
@router.get("/data/export")
async def export_my_data(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    svc = DataService(db)
    data = await svc.export_user_data(user.id)
    return JSONResponse(content=data)


# ------------------------------------------------------------------ 数据删除（不可恢复）
@router.delete("/data")
async def delete_my_data(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    svc = DataService(db)
    n = await svc.delete_user_data(user.id)
    return {"code": 200, "msg": f"已删除您的全部数据（{n} 条消息及关联角色/故事/记忆），此操作不可恢复"}
