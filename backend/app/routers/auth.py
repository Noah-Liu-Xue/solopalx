import re

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.dependencies import get_current_user
from app.models.user import User
from app.schemas.auth import (
    ChangePasswordRequest, CodeRequest, RegisterRequest, LoginRequest,
    RefreshRequest, ResetPasswordRequest, SendCodeRequest, TokenResponse,
)
from app.services import verify_code_service
from app.services.auth_service import AuthService
from app.utils.security import (
    create_access_token, create_refresh_token, decode_token,
    hash_password, verify_password,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")


def _client_ip(request: Request) -> str:
    """取来源 IP：nginx 反代场景取 X-Forwarded-For 首段。

    ⚠️ 该头可被客户端伪造，所以只用作验证码发码的限流维度（防刷），
    不能用于任何鉴权/审计判定。伪造绕过本层时，全站总量限制仍兜底。
    """
    xff = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    if xff:
        return xff
    return request.client.host if request.client else ""


@router.post("/register", response_model=TokenResponse)
async def register(req: RegisterRequest, db: AsyncSession = Depends(get_db)):
    try:
        svc = AuthService(db)
        user = await svc.register(req.username, req.password, req.nickname)
        return await svc.login(user.username, req.password)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/login", response_model=TokenResponse)
async def login(req: LoginRequest, db: AsyncSession = Depends(get_db)):
    try:
        svc = AuthService(db)
        return await svc.login(req.username, req.password)
    except ValueError as e:
        raise HTTPException(status_code=401, detail=str(e))


@router.post("/refresh", response_model=TokenResponse)
async def refresh(req: RefreshRequest, db: AsyncSession = Depends(get_db)):
    """用 refresh_token 换新的 access_token（及续期 refresh_token），实现无感续期。"""
    payload = decode_token(req.refresh_token)
    if payload is None or payload.get("type") != "refresh":
        raise HTTPException(status_code=401, detail="无效的刷新凭据")
    try:
        user_id = int(payload.get("sub", ""))
    except (TypeError, ValueError):
        raise HTTPException(status_code=401, detail="无效的刷新凭据")
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=401, detail="用户不存在")
    # 封禁在凭据层收口：不给封禁用户换发新 token（否则封禁可经 refresh 被绕过）
    if getattr(user, "is_banned", False):
        raise HTTPException(status_code=403, detail="账号已被封禁")
    svc = AuthService(db)
    return svc._issue_tokens(user.id, user.role)


# ---------------------------------------------------------------------------
# 邮箱验证码：找回密码 / 验证码登录 / 绑定邮箱 / 修改密码
# ---------------------------------------------------------------------------

def _check_email(email: str) -> str:
    norm = verify_code_service.normalize_email(email)
    if not verify_code_service.is_valid_email(norm):
        raise HTTPException(status_code=400, detail="邮箱格式不正确")
    return norm


async def _user_by_email(db: AsyncSession, norm_email: str) -> User | None:
    return (await db.execute(
        select(User).where(User.email == norm_email)
    )).scalar_one_or_none()


@router.post("/send-code")
async def send_code_public(req: SendCodeRequest, request: Request, db: AsyncSession = Depends(get_db)):
    """公开的发码口：找回密码（reset）/ 验证码登录（login）。

    【2026-10-06 用户定的规则】**未绑定的邮箱一律不发码**——避免任何人随便填一个邮箱
    就让系统对外发信（骚扰/消耗发信额度）。代价是放弃防枚举：接口会区分「该邮箱是否绑定」，
    对个人应用可接受（用户明确拍板）。
    防刷三层：每目的地（60s/10条每天）→ 每来源 IP（6条/小时、20条/天）→ 全站（30/小时、100/天）。
    """
    norm = _check_email(req.email)
    target = await _user_by_email(db, norm)
    if target is None:
        raise HTTPException(status_code=400, detail="该邮箱未绑定账号，请先登录后在设置里绑定邮箱")
    purpose = req.purpose if req.purpose in ("reset", "login") else "reset"
    ok, msg = await verify_code_service.send_code_async(norm, purpose, ip=_client_ip(request))
    if not ok:
        status = 429 if ("频繁" in msg or "次数" in msg) else 400
        raise HTTPException(status_code=status, detail=msg)
    return {"message": "验证码已发送（5 分钟内有效）"}


@router.post("/reset-password")
async def reset_password(req: ResetPasswordRequest, db: AsyncSession = Depends(get_db)):
    """用邮箱验证码重置密码。先验码（防账号枚举），再找账号。"""
    norm = _check_email(req.email)
    ok, msg = verify_code_service.verify_and_consume(norm, "reset", req.code)
    if not ok:
        raise HTTPException(status_code=400, detail=msg)
    user = await _user_by_email(db, norm)
    if user is None:
        raise HTTPException(status_code=400, detail="该邮箱未绑定账号，请先登录后在设置里绑定邮箱")
    user.password_hash = hash_password(req.new_password)
    await db.commit()
    return {"message": "密码已重置，请用新密码登录"}


@router.post("/send-bind-code")
async def send_bind_code(
    req: SendCodeRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """给要绑定的邮箱发码（需登录）。已绑定在别的账号上的邮箱直接拒绝。"""
    norm = _check_email(req.email)
    if user.email and user.email == norm:
        raise HTTPException(status_code=400, detail="该邮箱已绑定当前账号")
    other = await _user_by_email(db, norm)
    if other is not None and other.id != user.id:
        raise HTTPException(status_code=400, detail="该邮箱已被其他账号绑定")
    ok, msg = await verify_code_service.send_code_async(norm, "bind", ip=_client_ip(request))
    if not ok:
        status = 429 if ("频繁" in msg or "次数" in msg) else 400
        raise HTTPException(status_code=status, detail=msg)
    return {"message": "验证码已发送（5 分钟内有效）"}


@router.post("/bind-email")
async def bind_email(
    req: CodeRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """绑定邮箱（需登录 + 邮箱验证码）。老用户由此获得找回密码/验证码登录的能力。"""
    norm = _check_email(req.email)
    ok, msg = verify_code_service.verify_and_consume(norm, "bind", req.code)
    if not ok:
        raise HTTPException(status_code=400, detail=msg)
    other = await _user_by_email(db, norm)
    if other is not None and other.id != user.id:
        raise HTTPException(status_code=400, detail="该邮箱已被其他账号绑定")
    user.email = norm
    try:
        await db.commit()
    except IntegrityError:
        # 极小概率：两个账号并发绑定同一邮箱（查重后、提交前），唯一索引兜底
        await db.rollback()
        raise HTTPException(status_code=400, detail="该邮箱刚被其他账号绑定，请换一个")
    return {"message": "邮箱绑定成功，可用于找回密码与验证码登录"}


@router.post("/login-by-code", response_model=TokenResponse)
async def login_by_code(req: CodeRequest, db: AsyncSession = Depends(get_db)):
    """邮箱 + 验证码登录（无需密码）。先验码，再找账号。"""
    norm = _check_email(req.email)
    ok, msg = verify_code_service.verify_and_consume(norm, "login", req.code)
    if not ok:
        raise HTTPException(status_code=401, detail=msg)
    user = await _user_by_email(db, norm)
    if user is None:
        raise HTTPException(status_code=400, detail="该邮箱未绑定账号")
    if user.is_banned:
        raise HTTPException(status_code=403, detail="账号已被封禁")
    svc = AuthService(db)
    return svc._issue_tokens(user.id, user.role)


@router.post("/change-password")
async def change_password(
    req: ChangePasswordRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """已登录状态下改密码（需原密码）。"""
    if not verify_password(req.old_password, user.password_hash):
        raise HTTPException(status_code=400, detail="原密码不正确")
    if req.old_password == req.new_password:
        raise HTTPException(status_code=400, detail="新密码不能与原密码相同")
    user.password_hash = hash_password(req.new_password)
    await db.commit()
    return {"message": "密码已修改"}
