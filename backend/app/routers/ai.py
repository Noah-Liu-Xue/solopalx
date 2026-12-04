from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select, desc
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.dependencies import get_current_user
from app.models.chat_room import ChatRoom
from app.models.proactive_log import AiProactiveLog
from app.models.user import User
from app.models.user_pref import UserPref
from app.services.autonomy import get_or_create_user_pref
from app.utils.time import utc_iso

router = APIRouter(prefix="/api/ai", tags=["ai"])


class UserPrefUpdate(BaseModel):
    proactive_private: bool | None = None
    group_self_chat: bool | None = None
    dnd_start: str | None = Field(default=None, max_length=5)   # "HH:MM" 24 小时制；空串表示清除
    dnd_end: str | None = Field(default=None, max_length=5)
    # 【修复 2026-10-03】加范围约束：这两个值直接决定 LLM 调用量，原先是自由 int，
    # 填个天文数字就会把用户自己的 Key 额度烧光。
    max_proactive_daily: int | None = Field(default=None, ge=0, le=50)
    max_group_rounds: int | None = Field(default=None, ge=0, le=100)
    usage_reminder: bool | None = None


def _pref_dict(p: UserPref) -> dict:
    def t2s(t) -> str | None:
        return t.strftime("%H:%M") if t else None
    return {
        "proactive_private": p.proactive_private,
        "group_self_chat": p.group_self_chat,
        "dnd_start": t2s(p.dnd_start),
        "dnd_end": t2s(p.dnd_end),
        "max_proactive_daily": p.max_proactive_daily,
        "max_group_rounds": p.max_group_rounds,
        "usage_reminder": p.usage_reminder,
    }


@router.get("/prefs")
async def get_prefs(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    pref = await get_or_create_user_pref(db, user.id)
    await db.commit()
    return {"code": 200, "data": _pref_dict(pref)}


@router.put("/prefs")
async def update_prefs(
    body: UserPrefUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    pref = await get_or_create_user_pref(db, user.id)
    for field, value in body.model_dump(exclude_unset=True).items():
        if field in ("dnd_start", "dnd_end"):
            if value:
                try:
                    setattr(pref, field, datetime.strptime(value, "%H:%M").time())
                except ValueError:
                    raise HTTPException(status_code=400, detail="免打扰时间格式应为 HH:MM")
            else:
                setattr(pref, field, None)
        else:
            setattr(pref, field, value)
    await db.commit()
    return {"code": 200, "data": _pref_dict(pref)}


@router.get("/proactive-logs")
async def list_proactive_logs(
    room_id: int | None = Query(None),
    character_id: int | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """审计：只返回当前用户相关（自己房间/自己为接收方）的主动决策日志。"""
    q = (
        select(AiProactiveLog, ChatRoom.name, ChatRoom.type)
        .join(ChatRoom, ChatRoom.id == AiProactiveLog.room_id)
        .where(
            (ChatRoom.owner_id == user.id) | (AiProactiveLog.recipient_id == user.id)
        )
        .order_by(desc(AiProactiveLog.id))
    )
    if room_id is not None:
        q = q.where(AiProactiveLog.room_id == room_id)
    if character_id is not None:
        q = q.where(AiProactiveLog.character_id == character_id)
    q = q.limit(limit).offset(offset)
    res = await db.execute(q)
    items = []
    for log, room_name, room_type in res.all():
        items.append({
            "id": log.id,
            "character_id": log.character_id,
            "room_id": log.room_id,
            "room_name": room_name,
            "room_type": room_type,
            "recipient_id": log.recipient_id,
            "trigger_type": log.trigger_type,
            "trigger_reason": log.trigger_reason,
            "score": float(log.score) if log.score is not None else None,
            "decided_action": log.decided_action,
            "message_id": log.message_id,
            "model": log.model,
            "prompt_tokens": log.prompt_tokens,
            "completion_tokens": log.completion_tokens,
            "review_status": log.review_status,
            "review_reason": log.review_reason,
            "note": log.note,
            "created_at": utc_iso(log.created_at),
        })
    return {"code": 200, "data": items}
