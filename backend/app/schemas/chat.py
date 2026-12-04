from datetime import datetime

from pydantic import BaseModel


class MessageResponse(BaseModel):
    id: int
    room_id: int
    sender_id: int
    sender_name: str | None = None
    role: str
    content: str
    image_url: str | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class ChatHistoryQuery(BaseModel):
    limit: int = 25
    before_id: int | None = None
