from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.dependencies import get_current_user
from app.models.user import User
from app.schemas.api_key import ApiKeySaveRequest, ApiKeyStatusResponse
from app.services.api_key_service import ApiKeyService, PROVIDERS

router = APIRouter(prefix="/api/user", tags=["api-key"])


@router.post("/api-key")
async def save_api_key(
    body: ApiKeySaveRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """验证并保存用户的 API Key（验证通过后 AES-256-GCM 加密存储）。"""
    provider = (body.provider or "deepseek").lower()
    if provider not in PROVIDERS:
        raise HTTPException(status_code=400, detail="不支持的服务商，可选：deepseek / glm")
    svc = ApiKeyService(db)
    try:
        result = await svc.save(user.id, body.apiKey, provider)
    except ValueError as e:
        # 验证失败：返回 400 + 明确原因（含错误码，如 [KEY_INVALID] ...）
        raise HTTPException(status_code=400, detail=str(e))
    return {"code": 200, "data": result, "msg": "Key 有效，已激活"}


@router.get("/api-key", response_model=ApiKeyStatusResponse)
async def get_api_key_status(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """查询 Key 状态（仅后四位，绝不返回完整 Key）。"""
    svc = ApiKeyService(db)
    return await svc.status(user.id)


@router.delete("/api-key")
async def delete_api_key(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """删除用户的 API Key。"""
    svc = ApiKeyService(db)
    deleted = await svc.delete(user.id)
    if not deleted:
        raise HTTPException(status_code=404, detail="尚未设置 API Key")
    return {"code": 200, "msg": "已删除"}


@router.post("/api-key/test")
async def test_api_key(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """测试当前已保存 Key 的连接（重新发一次最小请求）。"""
    svc = ApiKeyService(db)
    row = await svc.get(user.id)
    if not row or not row.is_active:
        raise HTTPException(status_code=400, detail="尚未设置 API Key")
    plain = await svc.get_plain_key(user.id)
    if not plain:
        raise HTTPException(status_code=400, detail="Key 解密失败，请重新设置")
    from app.services.api_key_service import verify_key
    try:
        await verify_key(plain, row.provider)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"code": 200, "msg": "连接正常"}
