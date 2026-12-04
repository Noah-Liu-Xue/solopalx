from pydantic import BaseModel, Field


class RegisterRequest(BaseModel):
    # 密码上限 72 字节：bcrypt 只取前 72 字节，超长会被静默截断（语义错误 + 单请求资源放大）
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=72)
    nickname: str | None = None


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=72)


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    role: str = "user"


class SendCodeRequest(BaseModel):
    email: str = Field(min_length=5, max_length=255)
    # reset=找回密码  bind=绑定邮箱  login=验证码登录
    purpose: str = Field(default="reset", pattern="^(reset|bind|login)$")


class CodeRequest(BaseModel):
    email: str = Field(min_length=5, max_length=255)
    code: str = Field(min_length=6, max_length=6)


class ResetPasswordRequest(CodeRequest):
    new_password: str = Field(min_length=6, max_length=72)


class ChangePasswordRequest(BaseModel):
    old_password: str = Field(min_length=1, max_length=72)
    new_password: str = Field(min_length=6, max_length=72)


class RefreshRequest(BaseModel):
    refresh_token: str
