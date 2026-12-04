"""离线提醒补发：App 进程不在 / WebSocket 断线期间错过的主动消息，客户端可轮询补拉。

背景（2026-10-06）：AI 主动消息的「通知」依赖 NotifyService 的 WebSocket 长连接
（/ws/notify，manager.push_to_user）。进程被杀 / 断网 / doze 期间 push_to_user 找不到连接，
**通知就丢了**——消息本身在聊天历史里，但用户不会收到任何提醒。
这里给客户端一个**幂等的补拉口**：按消息 id 游标返回「错过的主动消息」，
客户端拉到后逐条弹系统通知，并持久化 last_seen id（SharedPreferences）。
触发点（客户端侧）：WS 重连成功、KeepAliveJobService 巡检（最短 15 分钟）、服务自检。
"""
import json
from datetime import datetime, timedelta
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.dependencies import get_current_user
from app.utils.logger import get_logger

logger = get_logger("notify")
from app.models.chat_room import ChatRoom
from app.models.message import ChatMessage
from app.models.user import User
from app.utils.time import utc_iso

router = APIRouter(prefix="/api/notify", tags=["notify"])


@router.get("/pending")
async def pending_proactive(
    after_id: int = Query(0, ge=0, description="已提醒到的最大消息 id（游标）"),
    limit: int = Query(30, ge=1, le=50),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """返回当前用户各房间（private/group）里「主动消息」中 id > after_id 的部分。

    口径与 WS 推送一致：`is_proactive=1` 且 `role='assistant'`（私聊主动/委派答复/
    群导演/兑现约定都置 is_proactive，见 websocket/handler 的落库口径）。
    只查该用户**拥有**的房间（私聊房 owner=用户，群房 owner=用户）。
    """
    room_ids = (await db.execute(
        select(ChatRoom.id).where(ChatRoom.owner_id == user.id)
    )).scalars().all()
    if not room_ids:
        return {"items": [], "max_id": after_id, "has_more": False}

    pro_conds = [
        ChatMessage.room_id.in_(room_ids),
        ChatMessage.is_proactive == True,  # noqa: E712
        ChatMessage.role == "assistant",
    ]

    if after_id <= 0:
        # 首次运行（客户端还没有游标，如刚装/重装）：**不补发全部历史**（否则会被几十条旧提醒轰炸），
        # 但补发**最近 30 分钟**内的主动消息——刚装好 App 的用户确实需要知道"刚刚错过了什么"。
        # （2026-10-09 调整：原实现只返回基线、一条都不补，重装后即使用户刚被发过消息也毫无提醒，
        #   实测反复造成"装了却没通知"的误判。）
        cutoff = datetime.utcnow() - timedelta(minutes=30)
        recent = (await db.execute(
            select(
                ChatMessage.id, ChatMessage.room_id, ChatMessage.content,
                ChatMessage.sender_name, ChatMessage.created_at,
            )
            .where(*pro_conds, ChatMessage.created_at >= cutoff)
            .order_by(ChatMessage.id.asc())
            .limit(limit)
        )).all()
        base_row = (await db.execute(
            select(func.max(ChatMessage.id)).where(*pro_conds)
        )).scalar_one_or_none()
        room_names = {}
        if recent:
            rids = {r.room_id for r in recent}
            room_names = {
                rid: name for rid, name in (await db.execute(
                    select(ChatRoom.id, ChatRoom.name).where(ChatRoom.id.in_(rids))
                )).all()
            }
        now_utc = datetime.utcnow()
        items = [{
            "id": r.id,
            "room_id": r.room_id,
            "room_name": room_names.get(r.room_id, "") or "",
            "sender_name": r.sender_name or "",
            "content": (r.content or "")[:300],
            "created_at": utc_iso(r.created_at) if r.created_at else None,
            "age_s": int((now_utc - r.created_at).total_seconds()) if r.created_at else 9999,
        } for r in recent]
        return {"items": items, "max_id": int(base_row or 0), "has_more": False}

    rows = (await db.execute(
        select(
            ChatMessage.id, ChatMessage.room_id, ChatMessage.content,
            ChatMessage.sender_name, ChatMessage.created_at,
        )
        .where(*pro_conds, ChatMessage.id > after_id)
        .order_by(ChatMessage.id.asc())
        .limit(limit)
    )).all()

    room_names: dict[int, str] = {}
    if rows:
        rid_list = list({r.room_id for r in rows})
        name_rows = (await db.execute(
            select(ChatRoom.id, ChatRoom.name).where(ChatRoom.id.in_(rid_list))
        )).all()
        room_names = {rid: (name or "") for rid, name in name_rows}

    items = []
    max_id = after_id
    for mid, rid, content, sender_name, created_at in rows:
        max_id = max(max_id, mid)
        items.append({
            "id": mid,
            "room_id": rid,
            "room_name": room_names.get(rid, ""),
            "sender_name": sender_name or "",
            "content": (content or "")[:300],
            "created_at": utc_iso(created_at) if created_at else None,
            # 距现在多少秒。客户端据此判断「这条是不是刚发生、用户可能正看着」，
            # 从而决定要不要弹系统通知——免得客户端自己解析带微秒的 ISO8601。
            "age_s": int((datetime.utcnow() - created_at).total_seconds()) if created_at else 9999,
        })
    return {"items": items, "max_id": max_id, "has_more": len(items) >= limit}


@router.post("/diag")
async def notify_diag(body: dict, user: User = Depends(get_current_user)):
    """客户端通知链路自诊断上报。

    为什么需要：服务端把消息给了客户端、客户端却没弹通知，服务端日志是**看不到**的
    （权限被拒/渠道被静音/前台跳过都在客户端静默 return）。让客户端把关键状态回传，
    以后这类问题在服务端日志里就能一眼定位，不必依赖 adb logcat。
    """
    try:
        payload = json.dumps(body, ensure_ascii=False)[:400]
    except Exception:
        payload = str(body)[:400]
    logger.info("[notify-diag] user=%s %s", user.id, payload)
    return {"ok": True}
