from datetime import date, datetime

from pydantic import BaseModel


class UserConfigUpdate(BaseModel):
    nickname: str | None = None
    personality_desc: str | None = None
    background_story: str | None = None
    city: str | None = None
    birthday: date | None = None
    background_image: str | None = None


class UserConfigResponse(BaseModel):
    id: int
    username: str
    nickname: str | None = None
    birthday: date | None = None
    city: str | None = None
    personality: str | None = None
    personality_desc: str | None = None
    background_story: str | None = None
    background_image: str | None = None
    avatar_url: str | None = None
    role: str = "user"
    is_banned: bool = False
    # 邮箱：设置页/绑定邮箱页要展示「当前绑定」状态（绑定走 /api/auth/bind-email 验证码流程，
    # 不进 UserConfigUpdate——改邮箱必须走验证码，不能被普通资料更新顺带改掉）
    email: str | None = None
    created_at: datetime

    model_config = {"from_attributes": True}
