import os
import secrets

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings

from app.utils.logger import get_logger

logger = get_logger("config")


class Settings(BaseSettings):
    deepseek_api_key: str = ""
    deepseek_url: str = "https://api.deepseek.com/v1/chat/completions"
    # deepseek-flash 即 DeepSeek-V4.1-Flash（支持图片输入，1M 上下文）。
    # 注意：请用 API 的 id 名，用显示名 "DeepSeek-V4.1-Flash" 会返回 400。
    deepseek_model: str = "deepseek-flash"
    # 公司网络/代理工具会用自签名证书做 HTTPS 中间人，导致 SSL 校验失败。
    # 本地开发默认关闭校验；生产环境请在 .env 设 DEEPSEEK_VERIFY_SSL=true。
    # 默认开启 TLS 校验（安全优先）。若所在网络用自签名证书做 HTTPS 中间人导致
    # 校验失败，可在 .env 显式设 DEEPSEEK_VERIFY_SSL=false 关闭（会降低安全性）。
    deepseek_verify_ssl: bool = True

    # ---- 邮箱验证码（找回密码 / 验证码登录 / 绑定邮箱）----
    # 通道二选一，都走下面这套 SMTP 配置（在 .env 里配）：
    #  · QQ 邮箱：SMTP_HOST=smtp.qq.com  SMTP_PORT=465  SMTP_PASSWORD=授权码（免费，普通号约 100 封/天）
    #  · 腾讯云 SES（邮件推送）：免费额度 1000 封，之后约 0.002 元/封。
    #    前提：控制台开通 SES → 添加并验证「发信域名」（DNS 加 SPF/DKIM/MX 记录，不能用个人 QQ 邮箱做发件人）
    #    → 创建发件地址（如 noreply@你的域名）→ 在 SMTP 配置页拿 服务器/端口/用户名/密码 填到这里。
    # 端口 465 走 SSL，587 走 STARTTLS。未配置 SMTP_HOST 时验证码接口返回「邮件服务未配置」，
    # 不影响其它功能。发件人地址留空则用 smtp_user。
    smtp_host: str = ""
    smtp_port: int = 465
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_from_name: str = "SoloPalX"

    db_host: str = "localhost"
    db_port: int = 3306
    db_user: str = "root"
    # 密码请通过 .env 的 DB_PASSWORD 注入，代码里不再内置弱默认值。
    # 兼容旧变量名 DB_PASS：服务器与本地统一用 DB_PASSWORD，历史 .env 里写成 DB_PASS 的
    # 也仍能读到（命中旧名时启动日志会提示改名）。
    db_password: str = Field(
        default="",
        validation_alias=AliasChoices("DB_PASSWORD", "DB_PASS"),
    )
    db_name: str = "ai_gf"

    # 密钥请通过 .env 的 JWT_SECRET 注入，代码里不再内置弱默认值
    jwt_secret: str = ""
    jwt_algorithm: str = "HS256"
    # BYOK：用户自带 API Key 的 AES-256-GCM 加密密钥（32 字节，可用
    # `python -c "import secrets;print(secrets.token_urlsafe(32))"` 生成后 base64 解码）。
    # 生产环境务必设置，且不要和数据库密文存放在同一处。
    encryption_key: str = ""
    access_token_expire_minutes: int = 525600  # 365 天（登录态保持一年，避免频繁掉线重连）
    refresh_token_expire_days: int = 365  # 365 天（一年）

    # ---- 管理员账号（启动时自动创建，密码务必用强密码）----
    admin_username: str = "admin"
    admin_password: str = ""

    upload_dir: str = "./uploads"

    # ---- 天气 API（和风天气 QWeather）----
    # 免费套餐支持 3 天逐小时/逐日预报，中文返回。未配置 key 时优雅降级，不注入假天气。
    weather_api_key: str = ""
    # 专属 API Host（控制台-设置里查看，形如 h2a9cf3mhs.xy.qweatherapi.com）。
    # 和风天气 2025-04 起用 API Host 取代公共域名：devapi 于 2026-01-01、geoapi 于 2026-06-01
    # 停止服务，新凭据必须配置此项；留空时回退老公共域名（仅兼容老 key）。
    weather_api_host: str = ""
    # 默认位置：当用户未填城市（get_weather(None)）时使用。支持城市名（如"北京"）或 LocationID（如"101010100"）。
    weather_default_location: str = "北京"
    # 角色 prompt 里 get_weather(None) 用不到用户城市，统一走默认位置。

    # ---- CORS 白名单（逗号分隔的允许来源，* 表示全部）----
    # 生产环境建议明确列出前端域名，避免任意网站跨域调用你的 API。
    cors_origins: str = "*"

    # ---- 登录/注册限流（简单内存滑动窗口，防暴力破解）----
    # 每个来源 IP 在 auth_rate_limit_seconds 秒内最多 auth_rate_limit 次请求
    auth_rate_limit: int = 10
    auth_rate_limit_seconds: int = 60

    # ---- AI 自主聊天（MVP 调度器）----
    # 后台调度循环轮询间隔（秒）：轮询 delay_tasks + 周期性 world_tick
    scheduler_poll_seconds: int = 2
    # 周期性规划间隔（秒）：扫描私聊/群聊，决定何时该主动说话
    world_tick_seconds: int = 60
    # 群聊沉默多少秒后导演开新话题
    group_silence_seconds: int = 60
    # 话题结束后需静默多少秒才允许开新话题（防无限自聊）
    group_idle_restart_seconds: int = 1800

    # ---- 合规：内容审核 ----
    # 应用名称（用于 AI 生成内容隐式标识的 service_provider）
    app_name: str = "AI 角色陪伴"
    # 是否启用 AI 语义审核（在本地敏感词库之上叠加模型二次审核，可配置关闭以省 token）
    moderation_ai_enabled: bool = False
    # 违规累计阈值：达到后自动封禁（可通过 admin 解封）
    violation_ban_threshold: int = 10
    # 违规累计窗口（天）：超过该天数未违规则清零计数
    violation_window_days: int = 30
    # 是否强制实名认证后才能聊天（当前未接短信服务商，默认 False）
    require_verified_for_chat: bool = False

    @property
    def database_url(self) -> str:
        return (
            f"mysql+aiomysql://{self.db_user}:{self.db_password}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}"
            f"?charset=utf8mb4"
        )

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8"}


settings = Settings()


def _legacy_db_pass_used() -> bool:
    """判断当前数据库密码是否只由旧变量名 DB_PASS 提供（未配置 DB_PASSWORD）。

    只用于启动期提示，不参与取值逻辑（取值由 AliasChoices 完成）。
    """
    if os.environ.get("DB_PASSWORD"):
        return False
    if os.environ.get("DB_PASS"):
        return True
    try:
        from dotenv import dotenv_values

        vals = dotenv_values(".env")
    except Exception:  # dotenv 缺失 / .env 不可读时静默跳过提示
        return False
    if vals.get("DB_PASSWORD"):
        return False
    return bool(vals.get("DB_PASS"))

# 安全兜底：未配置 JWT_SECRET 时生成临时随机密钥，避免使用弱默认值。
# 注意：进程重启后密钥变化，已签发的 token 会失效，用户需重新登录。
if not settings.jwt_secret:
    settings.jwt_secret = secrets.token_urlsafe(48)
    logger.warning(
        "未在 .env 中配置 JWT_SECRET，已生成临时随机密钥；"
        "服务重启后密钥变化，已登录用户需重新登录。生产环境请务必设置 JWT_SECRET。"
    )

if not settings.db_password:
    logger.warning(
        "未在 .env 中配置数据库密码（DB_PASSWORD，兼容旧名 DB_PASS），"
        "将尝试用空密码连接数据库；请参考 .env.example 补充数据库凭据。"
    )
elif _legacy_db_pass_used():
    logger.warning(
        "检测到数据库密码来自旧变量名 DB_PASS（已兼容读取）。"
        "请把 .env 里的 DB_PASS 改名为 DB_PASSWORD，与 .env.example 及服务器保持一致。"
    )

if not settings.encryption_key:
    logger.warning(
        "未在 .env 中配置 ENCRYPTION_KEY，BYOK 用户 API Key 将无法加密/解密；"
        "请参考 .env.example 生成并配置加密密钥。"
    )
