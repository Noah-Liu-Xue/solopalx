from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class CreateRoomRequest(BaseModel):
    name: str | None = None
    # 白名单：只允许 private / group（原先自由字符串，非法值会写进库、或触发建群逻辑异常）
    type: Literal["private", "group"] = "private"
    scene_id: int | None = None
    ai_enabled: bool = True
    character_id: int | None = None
    # 群聊：一次拉入多个已创建的角色
    character_ids: list[int] = []


class AddMemberRequest(BaseModel):
    user_id: int
    # 路由层会读取 req.role 传给 add_member；此前模型缺该字段导致加成员必然 500。
    # 白名单不含 owner：群主由 create_room 内部写入，不允许通过接口把别人提成 owner。
    role: Literal["member", "admin"] = "member"


class AddCharactersRequest(BaseModel):
    character_ids: list[int]


class UpdateRoomRequest(BaseModel):
    """群设置：改名 / 换头像 / 换背景（只提交要改的字段）"""
    # 长度上限对齐数据库列宽（name/avatar_url/background_image 均为 200），
    # 否则超长值会在 commit 时抛 DataError → 500，且路由未捕获。
    name: str | None = Field(default=None, max_length=200)
    avatar_url: str | None = Field(default=None, max_length=200)
    background_image: str | None = Field(default=None, max_length=200)


class RoomMemberResponse(BaseModel):
    user_id: int
    username: str
    nickname: str | None = None
    avatar_url: str | None = None
    role: str

    model_config = {"from_attributes": True}


class RoomResponse(BaseModel):
    id: int
    name: str | None = None
    type: str
    scene_id: int | None = None
    owner_id: int
    character_id: int | None = None
    ai_enabled: bool
    created_at: datetime
    members: list[RoomMemberResponse] = []

    model_config = {"from_attributes": True}
