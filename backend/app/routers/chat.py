from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.dependencies import get_current_user
from app.models.user import User
from app.services.chat_service import ChatService
from app.services.room_service import RoomService
from app.utils.file_upload import save_upload, save_audio
from app.websocket.manager import manager

router = APIRouter(prefix="/api/rooms", tags=["chat"])


class BatchMessageRequest(BaseModel):
    message_ids: list[int]


class ClearMessagesRequest(BaseModel):
    # 是否同时清理由聊天记录派生的记忆/摘要/故事候选（默认清，否则「清空」后 AI 仍会提起旧内容）
    also_memory: bool = True


class ForwardRequest(BaseModel):
    # 上限 100：合并转发会把多条内容拼成一条消息，无上限时可构造超长正文（撑爆列/拖慢广播）
    message_ids: list[int] = Field(default_factory=list, max_length=100)
    target_room_id: int


@router.post("/upload-image")
async def upload_chat_image(
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
):
    content = await file.read()
    try:
        filename = save_upload(content, file.filename or "chat.png", "chat")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    path = f"chat/{filename}"
    return {"code": 200, "data": f"/uploads/{path}", "image_url": path, "msg": "上传成功"}


@router.post("/upload-audio")
async def upload_chat_audio(
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
):
    """语音消息：上传录音音频，返回相对路径（audio_url）。时长由前端随 WS 消息一并上报。"""
    content = await file.read()
    try:
        filename = save_audio(content, file.filename or "voice.webm")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    path = f"voice/{filename}"
    return {"code": 200, "data": f"/uploads/{path}", "audio_url": path, "msg": "上传成功"}


@router.get("/{room_id}/messages")
async def get_history(
    room_id: int,
    limit: int = Query(25, ge=1, le=100),
    before_id: int | None = Query(None),
    before_ts: str | None = Query(None),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    room_svc = RoomService(db)
    if not await room_svc.is_member(room_id, user.id):
        raise HTTPException(status_code=403, detail="无权访问")
    chat_svc = ChatService(db)
    return await chat_svc.get_history(room_id, limit, before_id, before_ts)


@router.delete("/{room_id}/messages/{msg_id}")
async def delete_message(
    room_id: int,
    msg_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    room_svc = RoomService(db)
    if not await room_svc.is_member(room_id, user.id):
        raise HTTPException(status_code=403, detail="无权访问")
    chat_svc = ChatService(db)
    ids = await chat_svc.delete_message(room_id, msg_id, user.id)
    if not ids:
        raise HTTPException(status_code=403, detail="无权删除")
    # 实时同步：广播给房间所有在线端，各端本地列表同步移除
    await manager.broadcast_to_room(room_id, {"type": "message_removed", "message_ids": ids})
    return {"code": 200, "msg": "删除成功", "message_ids": ids}


@router.post("/{room_id}/messages/recall")
async def recall_message(
    room_id: int,
    req: BatchMessageRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    room_svc = RoomService(db)
    if not await room_svc.is_member(room_id, user.id):
        raise HTTPException(status_code=403, detail="无权访问")
    chat_svc = ChatService(db)
    ids, content, image_url, err = await chat_svc.recall_messages(room_id, req.message_ids, user.id)
    # 超时/无权等错误：返回明确提示，前端据此引导「只能删除」
    if err and not ids:
        return {"code": 400, "msg": err, "count": 0, "message_ids": [], "content": None, "image_url": None}
    # 实时同步：撤回（含连带删除的 AI 回复）广播给房间所有在线端
    if ids:
        await manager.broadcast_to_room(room_id, {"type": "message_removed", "message_ids": ids})
    return {"code": 200, "msg": f"已撤回 {len(ids)} 条消息", "count": len(ids), "message_ids": ids, "content": content, "image_url": image_url, "error": err}


@router.post("/{room_id}/messages/batch-delete")
async def batch_delete_message(
    room_id: int,
    req: BatchMessageRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    room_svc = RoomService(db)
    if not await room_svc.is_member(room_id, user.id):
        raise HTTPException(status_code=403, detail="无权访问")
    chat_svc = ChatService(db)
    ids = await chat_svc.delete_messages(room_id, req.message_ids, user.id)
    if ids:
        await manager.broadcast_to_room(room_id, {"type": "message_removed", "message_ids": ids})
    return {"code": 200, "msg": f"已删除 {len(ids)} 条消息", "count": len(ids), "message_ids": ids}


@router.post("/{room_id}/messages/clear")
async def clear_messages(
    room_id: int,
    req: ClearMessagesRequest | None = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """清空该会话的聊天记录（**硬删除**，不可恢复；仅房主）。

    also_memory 默认 true：同时清理由这些记录派生的记忆/摘要/故事候选，
    否则「已清空」的内容仍会被注入 prompt。已生成的故事篇章会保留。
    """
    room_svc = RoomService(db)
    if not await room_svc.is_member(room_id, user.id):
        raise HTTPException(status_code=403, detail="无权访问")
    chat_svc = ChatService(db)
    res = await chat_svc.clear_room(
        room_id, user.id, clean_memory=(req.also_memory if req is not None else True)
    )
    if not res.get("allowed"):
        raise HTTPException(status_code=403, detail="只有房主可以清空聊天记录")
    # 通知房间内所有端刷新（其他端把本地消息清掉）
    await manager.broadcast_to_room(room_id, {"type": "room_cleared"})
    return {"code": 200, "msg": f"已清空 {res['deleted']} 条聊天记录", "count": res["deleted"]}


@router.post("/{room_id}/messages/forward")
async def forward_message(
    room_id: int,
    req: ForwardRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    room_svc = RoomService(db)
    if not await room_svc.is_member(room_id, user.id):
        raise HTTPException(status_code=403, detail="无权访问")
    if not await room_svc.is_member(req.target_room_id, user.id):
        raise HTTPException(status_code=403, detail="无权访问目标房间")
    chat_svc = ChatService(db)
    n = await chat_svc.forward_messages(room_id, req.message_ids, req.target_room_id, user.id)
    return {"code": 200, "msg": f"已转发 {n} 条消息", "count": n}
