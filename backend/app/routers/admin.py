from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.dependencies import require_admin
from app.models.user import User
from app.services.admin_service import AdminService

router = APIRouter(prefix="/api/admin", tags=["admin"])


class BanRequest(BaseModel):
    banned: bool


class RoleRequest(BaseModel):
    role: Literal["user", "admin"]


def _client_ip(request: Request) -> str:
    """取真实来源 IP。nginx 用 proxy_add_x_forwarded_for，XFF 最右一段才是可信来源
    （最左可被客户端伪造，取第一段会让审计日志记下伪造 IP）。"""
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[-1].strip()
    return request.client.host if request.client else "unknown"


@router.get("/stats")
async def get_stats(
    request: Request,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    svc = AdminService(db)
    await svc.audit(admin, "view_stats", ip=_client_ip(request))
    return await svc.stats()


@router.get("/users")
async def list_users(
    request: Request,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    keyword: str | None = Query(None),
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    svc = AdminService(db)
    await svc.audit(admin, "view_users", detail={"keyword": keyword}, ip=_client_ip(request))
    return await svc.list_users(page, page_size, keyword)


@router.get("/users/{user_id}")
async def get_user_detail(
    user_id: int,
    request: Request,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    svc = AdminService(db)
    detail = await svc.get_user_detail(user_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    await svc.audit(admin, "view_user", target_type="user", target_id=user_id, ip=_client_ip(request))
    return detail


@router.post("/users/{user_id}/ban")
async def ban_user(
    user_id: int,
    body: BanRequest,
    request: Request,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    svc = AdminService(db)
    if not await svc.set_ban(user_id, body.banned):
        raise HTTPException(status_code=400, detail="操作失败（用户不存在或为管理员）")
    action = "ban" if body.banned else "unban"
    await svc.audit(admin, action, target_type="user", target_id=user_id, ip=_client_ip(request))
    return {"code": 200, "msg": "封禁成功" if body.banned else "解封成功"}


@router.put("/users/{user_id}/role")
async def change_role(
    user_id: int,
    body: RoleRequest,
    request: Request,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    svc = AdminService(db)
    # 【修复 2026-10-03】禁止修改自己的角色：唯一管理员把自己降级成 user 后
    # 将再没有任何人能进入管理后台（不可逆的自锁）。
    if user_id == admin.id:
        raise HTTPException(status_code=400, detail="不能修改自己的角色")
    if not await svc.set_role(user_id, body.role):
        raise HTTPException(status_code=400, detail="操作失败（用户不存在或角色非法）")
    await svc.audit(
        admin, "change_role", target_type="user", target_id=user_id,
        detail={"role": body.role}, ip=_client_ip(request),
    )
    return {"code": 200, "msg": "角色已更新"}


@router.delete("/users/{user_id}")
async def delete_user(
    user_id: int,
    request: Request,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    svc = AdminService(db)
    if not await svc.delete_user(user_id):
        raise HTTPException(status_code=400, detail="操作失败（用户不存在或为管理员）")
    await svc.audit(admin, "delete_user", target_type="user", target_id=user_id, ip=_client_ip(request))
    return {"code": 200, "msg": "用户已软删除"}


@router.get("/audit-logs")
async def list_audit_logs(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    svc = AdminService(db)
    return await svc.list_audit_logs(page, page_size)


# ------------------------------------------------------------------ 合规：内容审核管理
@router.get("/moderation/logs")
async def list_moderation_logs(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    direction: str | None = Query(None),
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    svc = AdminService(db)
    return await svc.list_moderation_logs(page, page_size, direction)


@router.get("/moderation/violations")
async def list_violations(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    svc = AdminService(db)
    return await svc.list_violation_records(page, page_size)


@router.post("/moderation/violations/{user_id}/unban")
async def unban_violation(
    user_id: int,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    svc = AdminService(db)
    if not await svc.unban_violation(user_id):
        raise HTTPException(status_code=404, detail="无该用户的违规记录")
    await svc.audit(admin, "unban_violation", target_type="user", target_id=user_id)
    return {"code": 200, "msg": "已解封并清零违规计数"}


# ------------------------------------------------------------------ 合规：投诉管理
@router.get("/complaints")
async def list_complaints(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    status: str | None = Query(None),
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    svc = AdminService(db)
    return await svc.list_complaints(page, page_size, status)


class ResolveComplaintRequest(BaseModel):
    status: str  # processing / resolved / rejected
    reply: str | None = None


@router.post("/complaints/{complaint_id}/resolve")
async def resolve_complaint(
    complaint_id: int,
    body: ResolveComplaintRequest,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    if body.status not in ("processing", "resolved", "rejected"):
        raise HTTPException(status_code=400, detail="状态无效")
    svc = AdminService(db)
    if not await svc.resolve_complaint(complaint_id, body.status, body.reply):
        raise HTTPException(status_code=404, detail="投诉不存在")
    await svc.audit(admin, "resolve_complaint", target_type="complaint", target_id=complaint_id)
    return {"code": 200, "msg": "已处理"}


# ------------------------------------------------------------------ 合规信息
@router.get("/compliance")
async def get_compliance_info(
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    svc = AdminService(db)
    return await svc.compliance_info()
