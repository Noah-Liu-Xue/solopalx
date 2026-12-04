from datetime import datetime
from typing import Optional

from pydantic import BaseModel


class CharacterCreate(BaseModel):
    name: str
    identity: str = "朋友"
    relationship: str | None = None
    personality: str | None = None
    background_story: str | None = None
    speaking_style: str | None = None
    greeting: str | None = None
    avatar_url: str | None = None
    background_image: str | None = None
    story_group_title: str | None = None
    voice: str | None = None


class CharacterUpdate(BaseModel):
    name: str | None = None
    identity: str | None = None
    relationship: str | None = None
    personality: str | None = None
    background_story: str | None = None
    speaking_style: str | None = None
    greeting: str | None = None
    avatar_url: str | None = None
    background_image: str | None = None
    is_active: bool | None = None
    voice: str | None = None


class CharacterPinRequest(BaseModel):
    pinned: bool


class CharacterResponse(BaseModel):
    id: int
    owner_id: int
    name: str
    identity: str
    relationship: str | None = None
    personality: str | None = None
    background_story: str | None = None
    speaking_style: str | None = None
    greeting: str | None = None
    avatar_url: str | None = None
    background_image: str | None = None
    is_active: bool
    room_id: int | None = None
    pinned_at: datetime | None = None
    created_at: datetime
    voice: str | None = None

    model_config = {"from_attributes": True}


class CharacterTemplate(BaseModel):
    name: str
    identity: str
    relationship: str | None = None
    personality: str | None = None
    background_story: str | None = None
    speaking_style: str | None = None
    greeting: str | None = None
