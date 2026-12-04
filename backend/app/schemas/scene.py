from datetime import datetime

from pydantic import BaseModel


class CreateSceneRequest(BaseModel):
    name: str
    description: str | None = None
    system_prompt_override: str | None = None
    prompt_modifier: str | None = None
    mood: str | None = None
    location: str | None = None
    time_context: str | None = None


class UpdateSceneRequest(BaseModel):
    name: str | None = None
    description: str | None = None
    system_prompt_override: str | None = None
    prompt_modifier: str | None = None
    mood: str | None = None
    location: str | None = None
    time_context: str | None = None
    is_active: bool | None = None


class SceneResponse(BaseModel):
    id: int
    name: str
    description: str | None = None
    system_prompt_override: str | None = None
    prompt_modifier: str | None = None
    mood: str | None = None
    location: str | None = None
    time_context: str | None = None
    is_active: bool
    owner_id: int
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}
