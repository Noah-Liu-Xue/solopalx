from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.dependencies import get_current_user
from app.models.user import User
from app.services.room_service import RoomService
from app.services.story_service import StoryService

router = APIRouter(prefix="/api", tags=["stories"])


class RememberRequest(BaseModel):
    text: str


class FeedbackRequest(BaseModel):
    # 白名单：原先 action 是自由字符串，任意值都会写进 story_feedback 表并参与「主编阈值」调整。
    action: Literal["favorite", "unfavorite", "edit", "reread", "share", "delete", "skip"]


class EditTitleRequest(BaseModel):
    title: str


class GroupTitleRequest(BaseModel):
    title: str


async def _check_member(db: AsyncSession, room_id: int, user: User) -> None:
    room_svc = RoomService(db)
    if not await room_svc.is_member(room_id, user.id):
        raise HTTPException(status_code=403, detail="无权访问")


@router.get("/rooms/{room_id}/stories")
async def list_stories(
    room_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _check_member(db, room_id, user)
    svc = StoryService(db)
    return await svc.list_chapters(room_id)


@router.post("/rooms/{room_id}/stories/remember")
async def remember_story(
    room_id: int,
    req: RememberRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _check_member(db, room_id, user)
    if not req.text.strip():
        raise HTTPException(status_code=400, detail="内容不能为空")
    # 每个用户 Key 独立：手动「记住这段」生成故事用用户自己的 Key，未配置则提示
    from app.services.api_key_service import ApiKeyService
    client, _ = await ApiKeyService(db).get_client_for(user.id)
    if client is None:
        raise HTTPException(status_code=400, detail="请先设置你的 API Key")
    svc = StoryService(db, api_client=client)
    chapter = await svc.remember_now(room_id, req.text.strip())
    if not chapter:
        raise HTTPException(status_code=502, detail="生成失败，请稍后重试")
    return {
        "id": chapter.id,
        "chapter_no": chapter.chapter_no,
        "title": chapter.title,
        "summary": chapter.summary,
        "content": chapter.content,
    }


@router.post("/rooms/{room_id}/stories/{chapter_id}/feedback")
async def story_feedback(
    room_id: int,
    chapter_id: int,
    req: FeedbackRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _check_member(db, room_id, user)
    svc = StoryService(db)
    await svc.apply_feedback(room_id, chapter_id, req.action)
    return {"code": 200, "msg": "已记录"}


@router.patch("/rooms/{room_id}/stories/{chapter_id}")
async def edit_story_title(
    room_id: int,
    chapter_id: int,
    req: EditTitleRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _check_member(db, room_id, user)
    svc = StoryService(db)
    if not await svc.edit_chapter_title(chapter_id, room_id, req.title):
        raise HTTPException(status_code=404, detail="故事不存在")
    return {"code": 200, "msg": "已更新"}


@router.delete("/rooms/{room_id}/stories/{chapter_id}")
async def delete_story(
    room_id: int,
    chapter_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _check_member(db, room_id, user)
    svc = StoryService(db)
    if not await svc.delete_chapter(chapter_id, room_id):
        raise HTTPException(status_code=404, detail="故事不存在")
    return {"code": 200, "msg": "已删除"}


@router.delete("/rooms/{room_id}/stories")
async def clear_stories(
    room_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _check_member(db, room_id, user)
    svc = StoryService(db)
    n = await svc.clear_all(room_id)
    return {"code": 200, "msg": f"已清空 {n} 篇故事"}


# --------------------------------------------------------------------------- 三层结构：角色分组 -> 章节时间线 -> 章节详情

@router.get("/story-groups")
async def list_story_groups(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """故事首页：按角色分组返回卡片列表（有故事的在前，按最近更新倒序）。"""
    svc = StoryService(db)
    return await svc.list_story_groups(user.id)


@router.patch("/story-groups/{character_id}")
async def update_group_title(
    character_id: int,
    req: GroupTitleRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """自定义分组标题，如「我和小美的秘密基地」。"""
    svc = StoryService(db)
    title = req.title.strip()
    if not title:
        raise HTTPException(status_code=400, detail="标题不能为空")
    if not await svc.update_group_title(character_id, user.id, title):
        raise HTTPException(status_code=404, detail="角色不存在")
    return {"code": 200, "msg": "已更新"}


@router.delete("/story-groups/{character_id}")
async def delete_character_stories(
    character_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """删除某角色的所有故事（篇章、候选事件与关联反馈）。"""
    svc = StoryService(db)
    n = await svc.delete_character_stories(character_id, user.id)
    if n is None:
        raise HTTPException(status_code=404, detail="角色不存在")
    return {"code": 200, "msg": f"已删除 {n} 篇故事", "count": n}


@router.get("/story-groups/{character_id}/chapters")
async def list_character_chapters(
    character_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """角色故事页：返回角色信息 + 该角色的章节时间线（懒加载）。"""
    svc = StoryService(db)
    group = await svc.get_group(character_id, user.id)
    if not group:
        raise HTTPException(status_code=404, detail="角色不存在")
    chapters = await svc.list_chapters_by_character(character_id, user.id)
    return {"character": group, "chapters": chapters or []}


@router.get("/story-groups/{character_id}/chapters/{chapter_id}")
async def get_chapter_detail(
    character_id: int,
    chapter_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """章节详情页：返回完整正文。"""
    svc = StoryService(db)
    ch = await svc.get_owned_chapter(character_id, chapter_id, user.id)
    if not ch:
        raise HTTPException(status_code=404, detail="故事不存在")
    d = svc._chapter_to_dict(ch, include_content=True)
    d["favorited"] = await svc.is_favorited(chapter_id)
    return d


@router.post("/story-groups/{character_id}/chapters/{chapter_id}/feedback")
async def chapter_feedback(
    character_id: int,
    chapter_id: int,
    req: FeedbackRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """收藏/分享等正向反馈，用于调整主编阈值。"""
    svc = StoryService(db)
    ch = await svc.get_owned_chapter(character_id, chapter_id, user.id)
    if not ch:
        raise HTTPException(status_code=404, detail="故事不存在")
    await svc.apply_feedback(ch.room_id, chapter_id, req.action)
    return {"code": 200, "msg": "已记录"}


@router.patch("/story-groups/{character_id}/chapters/{chapter_id}")
async def edit_chapter_title(
    character_id: int,
    chapter_id: int,
    req: EditTitleRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    svc = StoryService(db)
    ch = await svc.get_owned_chapter(character_id, chapter_id, user.id)
    if not ch:
        raise HTTPException(status_code=404, detail="故事不存在")
    if not await svc.edit_chapter_title(chapter_id, ch.room_id, req.title):
        raise HTTPException(status_code=404, detail="故事不存在")
    return {"code": 200, "msg": "已更新"}


@router.delete("/story-groups/{character_id}/chapters/{chapter_id}")
async def delete_chapter(
    character_id: int,
    chapter_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    svc = StoryService(db)
    # 归属校验与详情/编辑接口同源（get_owned_chapter：章节属于该角色 + 角色属于该用户），
    # 不再先取章节、再把 room_id 传进按房间校验的 delete_chapter。
    if not await svc.delete_owned_chapter(character_id, chapter_id, user.id):
        raise HTTPException(status_code=404, detail="故事不存在")
    return {"code": 200, "msg": "已删除"}
