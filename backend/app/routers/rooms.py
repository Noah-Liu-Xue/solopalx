from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.dependencies import get_current_user
from app.models.character import Character
from app.models.message import ChatMessage
from app.models.room_character import RoomCharacter
from app.models.user import User
from app.schemas.room import CreateRoomRequest, RoomResponse, AddMemberRequest, AddCharactersRequest, UpdateRoomRequest
from app.services.room_service import RoomService
from app.utils.file_upload import save_upload
from app.utils.time import utc_iso

router = APIRouter(prefix="/api/rooms", tags=["rooms"])


@router.get("")
async def list_rooms(
    type: str | None = Query(None, description="按房间类型过滤：private / group"),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    svc = RoomService(db)
    rooms = await svc.get_user_rooms(user.id)
    if type:
        rooms = [r for r in rooms if r.type == type]

    # 群聊列表需要：绑定角色信息 + 每个房间的最新一条消息
    room_ids = [r.id for r in rooms]
    last_by_room: dict[int, ChatMessage] = {}
    if room_ids:
        # 只取每个房间最新一条消息（id 自增单调递增，MAX(id) 即最新），避免全量拉取消息导致慢
        latest_ids = (
            select(func.max(ChatMessage.id))
            .where(ChatMessage.room_id.in_(room_ids), ChatMessage.deleted_at.is_(None))
            .group_by(ChatMessage.room_id)
        ).scalar_subquery()
        stmt = select(ChatMessage).where(ChatMessage.id.in_(latest_ids))
        for m in (await db.execute(stmt)).scalars().all():
            last_by_room[m.room_id] = m
    char_ids = {r.character_id for r in rooms if r.character_id}
    chars: dict[int, Character] = {}
    if char_ids:
        stmt = select(Character).where(Character.id.in_(char_ids))
        for c in (await db.execute(stmt)).scalars().all():
            chars[c.id] = c
    # 群聊多角色：一次性查所有房间的角色关联
    char_by_room: dict[int, list[Character]] = {}
    if room_ids:
        stmt = (
            select(RoomCharacter.room_id, Character)
            .join(Character, Character.id == RoomCharacter.character_id)
            .where(RoomCharacter.room_id.in_(room_ids))
            .order_by(RoomCharacter.id)
        )
        for room_id, c in (await db.execute(stmt)).all():
            char_by_room.setdefault(room_id, []).append(c)

    # 批量查所有房间的成员，避免对每个房间循环 get_members 造成 N+1 打库
    members_by_room: dict[int, list[dict]] = {}
    if room_ids:
        from app.models.group_member import GroupMember
        mstmt = (
            select(GroupMember, User)
            .join(User, User.id == GroupMember.user_id)
            .where(GroupMember.room_id.in_(room_ids))
            .order_by(GroupMember.id)
        )
        for gm, u in (await db.execute(mstmt)).all():
            members_by_room.setdefault(gm.room_id, []).append({
                "user_id": u.id,
                "username": u.username,
                "nickname": u.nickname,
                "avatar_url": u.avatar_url,
                "role": gm.role,
            })

    result = []
    for room in rooms:
        members = members_by_room.get(room.id, [])
        char = chars.get(room.character_id) if room.character_id else None
        lm = last_by_room.get(room.id)
        result.append({
            "id": room.id,
            "name": room.name,
            "type": room.type,
            "scene_id": room.scene_id,
            "owner_id": room.owner_id,
            "character_id": room.character_id,
            "ai_enabled": room.ai_enabled,
            "avatar_url": room.avatar_url,
            "background_image": room.background_image,
            "pinned_at": utc_iso(room.pinned_at) if room.pinned_at else None,
            "created_at": utc_iso(room.created_at),
            "members": members,
            "member_count": len(members),
            "character": {
                "id": char.id,
                "name": char.name,
                "avatar_url": char.avatar_url,
            } if char else None,
            "characters": [
                {"id": c.id, "name": c.name, "avatar_url": c.avatar_url, "identity": c.identity}
                for c in char_by_room.get(room.id, [])
            ],
            "last_message": {
                "content": lm.content,
                "created_at": utc_iso(lm.created_at),
                "role": lm.role,
                "image_url": lm.image_url,
            } if lm else None,
        })
    return result


@router.post("")
async def create_room(
    req: CreateRoomRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    svc = RoomService(db)
    room = await svc.create_room(user.id, req.name, req.type, req.scene_id, req.ai_enabled, req.character_id, req.character_ids)
    return {"code": 200, "data": {"id": room.id, "name": room.name, "type": room.type}}


@router.get("/{room_id}")
async def get_room(
    room_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    svc = RoomService(db)
    if not await svc.is_member(room_id, user.id):
        raise HTTPException(status_code=403, detail="无权访问")
    room = await svc.get_room(room_id)
    if not room:
        raise HTTPException(status_code=404, detail="房间不存在")
    members = await svc.get_members(room_id)
    chars = await svc.get_room_characters(room_id)
    return {
        "id": room.id,
        "name": room.name,
        "type": room.type,
        "scene_id": room.scene_id,
        "owner_id": room.owner_id,
        "character_id": room.character_id,
        "ai_enabled": room.ai_enabled,
        "avatar_url": room.avatar_url,
        "background_image": room.background_image,
        "members": members,
        "characters": [
            {"id": c.id, "name": c.name, "avatar_url": c.avatar_url, "identity": c.identity}
            for c in chars
        ],
    }


# ---- 群聊角色（AI 成员）管理 ----
@router.get("/{room_id}/characters")
async def list_characters(
    room_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    svc = RoomService(db)
    if not await svc.is_member(room_id, user.id):
        raise HTTPException(status_code=403, detail="无权访问")
    chars = await svc.get_room_characters(room_id)
    return [
        {"id": c.id, "name": c.name, "avatar_url": c.avatar_url, "identity": c.identity}
        for c in chars
    ]


@router.post("/{room_id}/characters")
async def add_characters(
    room_id: int,
    req: AddCharactersRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    svc = RoomService(db)
    room = await svc.get_room(room_id)
    if not room or room.owner_id != user.id:
        raise HTTPException(status_code=403, detail="只有房主可以拉角色进群")
    chars = await svc.add_characters(room_id, req.character_ids, user.id)
    return {"code": 200, "characters": [
        {"id": c.id, "name": c.name, "avatar_url": c.avatar_url, "identity": c.identity}
        for c in chars
    ]}


@router.delete("/{room_id}/characters/{character_id}")
async def remove_character(
    room_id: int,
    character_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    svc = RoomService(db)
    room = await svc.get_room(room_id)
    if not room or room.owner_id != user.id:
        raise HTTPException(status_code=403, detail="只有房主可以移除角色")
    await svc.remove_character(room_id, character_id)
    return {"code": 200, "msg": "移除成功"}


@router.post("/{room_id}/members")
async def add_member(
    room_id: int,
    req: AddMemberRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    svc = RoomService(db)
    room = await svc.get_room(room_id)
    if not room or room.owner_id != user.id:
        raise HTTPException(status_code=403, detail="只有房主可以添加成员")
    await svc.add_member(room_id, req.user_id, req.role)
    return {"code": 200, "msg": "添加成功"}


@router.delete("/{room_id}/members/{member_id}")
async def remove_member(
    room_id: int,
    member_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    svc = RoomService(db)
    room = await svc.get_room(room_id)
    if not room or room.owner_id != user.id:
        raise HTTPException(status_code=403, detail="只有房主可以移除成员")
    await svc.remove_member(room_id, member_id)
    return {"code": 200, "msg": "移除成功"}


@router.put("/{room_id}/scene")
async def update_scene(
    room_id: int,
    scene_id: int | None = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    svc = RoomService(db)
    room = await svc.get_room(room_id)
    if not room or room.owner_id != user.id:
        raise HTTPException(status_code=403, detail="只有房主可以切换场景")
    await svc.update_scene(room_id, scene_id)
    return {"code": 200, "msg": "场景已切换"}


# ---- 群设置：改名 / 头像 / 背景 ----
@router.put("/{room_id}/profile")
async def update_room_profile(
    room_id: int,
    req: UpdateRoomRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    svc = RoomService(db)
    room = await svc.get_room(room_id)
    if not room or room.owner_id != user.id:
        raise HTTPException(status_code=403, detail="只有房主可以修改群设置")
    room = await svc.update_room(
        room_id,
        name=req.name if req.name is not None else room.name,
        avatar_url=req.avatar_url,
        background_image=req.background_image,
    )
    return {"code": 200, "data": {"id": room.id, "name": room.name, "avatar_url": room.avatar_url, "background_image": room.background_image}, "msg": "已保存"}


@router.put("/{room_id}/pin")
async def pin_room(
    room_id: int,
    req: dict,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """置顶/取消置顶群聊（群聊列表长按菜单用）。"""
    pinned = bool(req.get("pinned"))
    svc = RoomService(db)
    room = await svc.set_pinned(room_id, user.id, pinned)
    if not room:
        raise HTTPException(status_code=403, detail="只有房主可以置顶群聊")
    return {"code": 200, "pinned": pinned, "msg": "已置顶" if pinned else "已取消置顶"}


@router.post("/{room_id}/upload-avatar")
async def upload_room_avatar(
    room_id: int,
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    svc = RoomService(db)
    room = await svc.get_room(room_id)
    if not room or room.owner_id != user.id:
        raise HTTPException(status_code=403, detail="只有房主可以修改群设置")
    content = await file.read()
    try:
        filename = save_upload(content, file.filename or "avatar.png", "avatars")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    room.avatar_url = filename
    await db.commit()
    return {"code": 200, "data": f"/uploads/avatars/{filename}", "msg": "上传成功"}


@router.post("/{room_id}/upload-background")
async def upload_room_background(
    room_id: int,
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    svc = RoomService(db)
    room = await svc.get_room(room_id)
    if not room or room.owner_id != user.id:
        raise HTTPException(status_code=403, detail="只有房主可以修改群设置")
    content = await file.read()
    try:
        filename = save_upload(content, file.filename or "bg.png", "backgrounds")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    room.background_image = filename
    await db.commit()
    return {"code": 200, "data": f"/uploads/backgrounds/{filename}", "msg": "上传成功"}


@router.delete("/{room_id}")
async def delete_room(
    room_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    svc = RoomService(db)
    room = await svc.get_room(room_id)
    if not room or room.owner_id != user.id:
        raise HTTPException(status_code=403, detail="只有房主可以删除房间")
    await svc.delete_room(room_id)
    return {"code": 200, "msg": "删除成功"}
