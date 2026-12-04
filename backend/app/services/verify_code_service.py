"""邮箱验证码：找回密码 / 验证码登录 / 绑定邮箱 共用的发码与验码。

设计要点：
- 6 位数字，5 分钟有效，验证错误 5 次作废（防暴力枚举）；
- 限流：同一目的地 60 秒最多 1 条、每天最多 10 条（防止被人拿去刷邮件费）；
- 按 (目的地, 用途) 隔离：找回密码的码不能拿去当绑定邮箱的码；
- 存**进程内存**（单实例部署）：服务重启后未过期的码失效，用户重发即可，不值得引入 Redis；
- 日志只打「目的地打码 + 用途」，**绝不打印验证码本身**。

⚠️ 模块级字典不写类型注解：Cython 会把「模块级 + 数值值类型」的字典当类型化容器，
   `.get()` 未命中返回的 None 会被强转成 C double 抛 `must be real number, not NoneType`。
"""
import asyncio
import random
import re
import smtplib
import threading
import time
from email.header import Header
from email.mime.text import MIMEText
from email.utils import formataddr

from app.config import settings
from app.utils.logger import get_logger

logger = get_logger("verify_code")

CODE_TTL_S = 5 * 60          # 验证码有效期
CODE_RESEND_S = 60           # 同一目的地两条验证码的最小间隔
CODE_DAILY_LIMIT = 10        # 同一目的地每天最多发几条
CODE_MAX_ATTEMPTS = 5        # 验证失败几次后作废
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")

# 用途：reset=找回密码  bind=绑定邮箱  login=验证码登录
PURPOSES = ("reset", "bind", "login")

# {(dest, purpose): {"code": str, "expire": float, "attempts": int}}
_codes = {}
# {dest: (上次发送的 monotonic, 当天日期, 当天已发条数)}
_send_gate = {}

# ---- 全站总量限制（防恶意刷接口耗光发信额度）----
# 「每目的地」限流挡不住攻击者换无数个假邮箱来刷：每条成功的发信都会消耗
# 邮箱/SES 的发信额度（QQ 邮箱还有风控、SES 是要花钱的），所以必须有全站总量上限。
# 超限时所有发码接口统一拒绝，等下一个小时/自然日自动恢复。
GLOBAL_HOURLY_LIMIT = 30     # 全站每小时最多 30 条（正常用户量下绰绰有余）
GLOBAL_DAILY_LIMIT = 100     # 全站每天最多 100 条（QQ 邮箱普通号 ~100 封/天，正好对齐）
_gh_key = ""
_gh_n = 0
_gd_key = ""
_gd_n = 0

# ---- 按来源 IP 限流（第二道防线）----
# 「每目的地」挡不住换邮箱，「全站」挡得住但会让正常用户被挤占。
# 按 IP 限流让滥用者只影响自己。⚠️ IP 取 X-Forwarded-For 首段（nginx 反代），
# 该头可被伪造绕过本层——但全站总量限制仍兜底，所以伪造最多换来自由，换不来额度。
IP_HOURLY_LIMIT = 6          # 每 IP 每小时最多 6 条（正常用户一天也用不了几条）
IP_DAILY_LIMIT = 20          # 每 IP 每天最多 20 条
_ip_gate = {}

# 发码走 asyncio.to_thread 线程池：多线程并发时模块级计数器的 `+=` 非原子，加锁保证限流准确
_counter_lock = threading.Lock()


def _global_allow_and_count() -> bool:
    """检查并落账全站配额（加锁，检查+计数原子）。"""
    global _gh_key, _gh_n, _gd_key, _gd_n
    hk = time.strftime("%Y%m%d%H", time.gmtime())
    dk = time.strftime("%Y%m%d", time.gmtime())
    with _counter_lock:
        if _gh_key != hk:
            _gh_key, _gh_n = hk, 0
        if _gd_key != dk:
            _gd_key, _gd_n = dk, 0
        if _gh_n >= GLOBAL_HOURLY_LIMIT or _gd_n >= GLOBAL_DAILY_LIMIT:
            return False
        _gh_n += 1
        _gd_n += 1
        return True


def _ip_allow(ip: str) -> bool:
    """检查并落账按 IP 配额（与全站配额同一把锁）。ip 为空（取不到）时放行，交给全站兜底。"""
    global _ip_gate
    if not ip:
        return True
    hk = time.strftime("%Y%m%d%H", time.gmtime())
    dk = time.strftime("%Y%m%d", time.gmtime())
    with _counter_lock:
        item = _ip_gate.get(ip)
        if not item or item[0] != hk or item[2] != dk:
            _ip_gate[ip] = (hk, 1, dk, 1)
            # 字典防无界增长：超过 1 万个 IP 时清掉过期窗口
            if len(_ip_gate) > 10000:
                for k in [k for k, v in _ip_gate.items() if v[0] != hk]:
                    _ip_gate.pop(k, None)
            return True
        h_n, d_n = item[1], item[3]
        if h_n >= IP_HOURLY_LIMIT or d_n >= IP_DAILY_LIMIT:
            return False
        _ip_gate[ip] = (hk, h_n + 1, dk, d_n + 1)
        return True


def normalize_email(email: str | None) -> str:
    """统一成小写去空格，作为验证码与账号绑定的键。"""
    return (email or "").strip().lower()


def is_valid_email(email: str | None) -> bool:
    return bool(EMAIL_RE.match(normalize_email(email)))


def _mask(dest: str) -> str:
    """日志里给邮箱打码：ab***@domain，避免整箱地址进日志。"""
    if "@" not in dest:
        return "***"
    local, domain = dest.split("@", 1)
    return (local[:2] + "***@" + domain) if local else "***@" + domain


def send_code(dest: str, purpose: str, ip: str | None = None) -> tuple[bool, str]:
    """给 dest 发一条验证码。返回 (是否成功, 给用户看的提示)。不发任何验证码进日志。"""
    dest = normalize_email(dest)
    if purpose not in PURPOSES:
        return False, "无效的用途"
    if not is_valid_email(dest):
        return False, "邮箱格式不正确"
    if not settings.smtp_host or not settings.smtp_user:
        return False, "邮件服务未配置，请联系管理员"

    # 按来源 IP 限流：让滥用者只影响自己（伪造 XFF 可绕过本层，全站总量仍兜底）
    if not _ip_allow(ip):
        return False, "操作过于频繁，请稍后再试"
    # 全站总量限制（检查+预扣原子；SMTP 发送失败会在下面返还配额）
    if not _global_allow_and_count():
        return False, "验证码发送过于频繁，请稍后再试"

    now = time.monotonic()
    gate = _send_gate.get(dest)
    if gate:
        last_at, day, count = gate
        if now - last_at < CODE_RESEND_S:
            return False, "发送太频繁，请 1 分钟后再试"
        today = time.strftime("%Y-%m-%d")
        if day == today and count >= CODE_DAILY_LIMIT:
            return False, "今天的验证码次数已用完，请明天再试"

    code = "".join(random.choice("0123456789") for _ in range(6))
    ok, err = _smtp_send(dest, code, purpose)
    if not ok:
        # 发送失败：返还本条占用的全站配额（失败的发信不消耗发信额度）
        global _gh_n, _gd_n
        with _counter_lock:
            _gh_n = max(0, _gh_n - 1)
            _gd_n = max(0, _gd_n - 1)
        return False, err

    _codes[(dest, purpose)] = {"code": code, "expire": now + CODE_TTL_S, "attempts": 0}
    today = time.strftime("%Y-%m-%d")
    if gate and gate[1] == today:
        _send_gate[dest] = (now, today, gate[2] + 1)
    else:
        _send_gate[dest] = (now, today, 1)
    logger.info("[verify_code] 已发送 purpose=%s dest=%s", purpose, _mask(dest))
    return True, "验证码已发送，请查收邮件（5 分钟内有效）"


def verify_and_consume(dest: str, purpose: str, code: str) -> tuple[bool, str]:
    """校验并消费验证码。成功后立即作废（一次性）。"""
    dest = normalize_email(dest)
    key = (dest, purpose)
    item = _codes.get(key)
    if not item:
        return False, "请先获取验证码"
    if time.monotonic() >= item["expire"]:
        _codes.pop(key, None)
        return False, "验证码已过期，请重新获取"
    if item["attempts"] >= CODE_MAX_ATTEMPTS:
        _codes.pop(key, None)
        return False, "错误次数过多，请重新获取验证码"
    if (code or "").strip() != item["code"]:
        item["attempts"] += 1
        left = CODE_MAX_ATTEMPTS - item["attempts"]
        return False, f"验证码不正确（还可尝试 {max(left, 0)} 次）"
    _codes.pop(key, None)
    return True, "ok"


def _smtp_send(dest: str, code: str, purpose: str) -> tuple[bool, str]:
    """同步发信（耗时 IO），调用方必须放在线程池里。"""
    purpose_text = {"reset": "找回密码", "bind": "绑定邮箱", "login": "登录"}.get(purpose, "验证")
    body = (
        f"<div style=\"font-family:-apple-system,'PingFang SC','Microsoft YaHei',sans-serif;"
        f"max-width:520px;margin:0 auto;padding:24px;color:#333\">"
        f"<h2 style=\"margin:0 0 12px;font-size:18px\">SoloPalX · {purpose_text}验证码</h2>"
        f"<p style=\"margin:0 0 16px\">你的验证码是：</p>"
        f"<p style=\"font-size:30px;letter-spacing:8px;font-weight:600;margin:0 0 16px\">{code}</p>"
        f"<p style=\"margin:0;color:#888;font-size:13px\">{CODE_TTL_S // 60} 分钟内有效。"
        f"若非本人操作，请忽略本邮件。</p></div>"
    )
    msg = MIMEText(body, "html", "utf-8")
    from_addr = settings.smtp_from or settings.smtp_user
    msg["Subject"] = Header(f"SoloPalX · {purpose_text}验证码 {code}", "utf-8")
    msg["From"] = formataddr((str(Header(settings.smtp_from_name, "utf-8")), from_addr))
    msg["To"] = dest

    try:
        if settings.smtp_port == 465:
            smtp = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=15)
        else:
            smtp = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15)
            smtp.starttls()
        try:
            smtp.login(settings.smtp_user, settings.smtp_password)
            smtp.sendmail(from_addr, [dest], msg.as_string())
        finally:
            smtp.quit()
        return True, "ok"
    except Exception as e:  # noqa: BLE001
        # 不把 SMTP_PASSWORD / 完整异常打进日志（可能含凭据）
        logger.warning("[verify_code] SMTP 发送失败 dest=%s: %s: %s",
                       _mask(dest), type(e).__name__, str(e)[:120])
        return False, "邮件发送失败，请稍后再试"


async def send_code_async(dest: str, purpose: str, ip: str | None = None) -> tuple[bool, str]:
    """把同步 SMTP 调用丢进线程池，避免阻塞事件循环。"""
    return await asyncio.to_thread(send_code, dest, purpose, ip)
