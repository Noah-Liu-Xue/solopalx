from pydantic import BaseModel, Field


class ApiKeySaveRequest(BaseModel):
    provider: str = Field(default="deepseek", description="服务商：deepseek / glm")
    apiKey: str = Field(..., description="用户粘贴的完整 API Key")


class ApiKeyStatusResponse(BaseModel):
    provider: str | None = None
    keyHint: str | None = None
    isActive: bool = False
