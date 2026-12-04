from datetime import datetime, timedelta, timezone

# 中国时区（UTC+8）：仅用于"给 AI/用户看的墙上时间"。数据库与排序仍统一用 UTC，
# 避免改动系统时区导致存量数据与新增数据时间轴错位
CHINA_TZ = timezone(timedelta(hours=8))

# 星期中文名（0=周一 ... 6=周日），与 datetime.weekday() 一致
_WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


def utc_iso(dt: datetime | None) -> str | None:
    """数据库 naive 时间（服务器时区为 UTC）→ 显式 GMT+8（北京时间）ISO 字符串。

    前端 Date.parse 遇到无时区字符串会按浏览器本地时区解析（手机为 UTC+8），
    与服务器广播的 UTC epoch 时间戳错位 8 小时导致聊天记录乱序。
    统一附加 GMT+8 时区后，所有端解析出的都是同一绝对时间戳，
    且原始字符串本身就直接是北京时间墙钟，可直接与 server_ts 排序比较。
    """
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(CHINA_TZ).isoformat()


def _as_china(dt: datetime) -> datetime:
    """把 naive UTC datetime 转为北京时区的 aware datetime（供比较与格式化）。"""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(CHINA_TZ)


def china_now_str(fmt: str = "%Y年%m月%d日 %H:%M") -> str:
    """当前中国时间（墙上时间），用于拼入 AI 提示词的「现在时间」。"""
    return datetime.now(CHINA_TZ).strftime(fmt)


def format_china_context_time(now: datetime | None = None) -> str:
    """统一「当前时间」声明，用于注入系统提示。

    返回形如：2026-09-27 18:58 北京时间（UTC+8，周日）
    """
    now = _as_china(now) if now is not None else datetime.now(CHINA_TZ)
    return f"{now.strftime('%Y-%m-%d %H:%M')} 北京时间（UTC+8，{_WEEKDAYS[now.weekday()]}）"


def build_time_note(now: datetime | None = None) -> str:
    """系统提示里统一的「时间显示规则说明」片段。

    说明：聊天记录里的时间分隔符只作时间参照，模型不要复述或讨论分隔符本身。
    """
    return (
        f"当前时间：{format_china_context_time(now)}。"
        "下文所有时间均为北京时间（UTC+8）。\n"
        "聊天记录中独立成行的「—— HH:mm ——」「—— 昨天 HH:mm ——」「—— 星期X HH:mm ——」"
        "「—— YYYY年M月D日 HH:mm ——」是时间分隔符，表示后续消息发生在该时刻附近，"
        "仅作时间参照，不要复述、引用或讨论这些分隔符本身。"
    )


def format_time_separator(
    prev_dt: datetime | None,
    cur_dt: datetime,
    now: datetime | None = None,
    *,
    threshold_minutes: int = 5,
) -> str | None:
    """按微信聊天记录的时间显示规则，返回应插入的时间分隔符（或 None 表示不插）。

    规则（全部北京时间）：
    - prev_dt 为空（第一条可见消息）：不插分隔符。
    - 间隔 < threshold_minutes 分钟：不插分隔符（返回 None）。
    - 间隔 ≥ threshold_minutes 且与上一条同一天：HH:mm
    - 上一条是昨天：昨天 HH:mm
    - 上一条在「本周内」（本周一至今，且不是今天/昨天，自然周周一~周日）：星期X HH:mm
    - 更早：YYYY年M月D日 HH:mm

    参数 prev_dt / cur_dt / now 均为 naive UTC datetime（与落库口径一致）。
    分隔符只显示时间本身，绝不写「距上一条 X 分钟/小时/天」等间隔描述。
    """
    if prev_dt is None:
        return None

    cur = _as_china(cur_dt)
    prev = _as_china(prev_dt)
    now_cn = _as_china(now) if now is not None else datetime.now(CHINA_TZ)

    # 间隔不足阈值：不插分隔符，直接连续显示
    if (cur - prev) < timedelta(minutes=threshold_minutes):
        return None

    cur_day = cur.date()
    prev_day = prev.date()
    today = now_cn.date()

    # 同一天：只显示时刻
    if prev_day == cur_day:
        return cur.strftime("%H:%M")

    # 昨天：昨天 HH:mm
    if prev_day == cur_day - timedelta(days=1):
        return f"昨天 {cur.strftime('%H:%M')}"

    # 本周内（自然周，周一~周日）：判断上一条是否落在「本周一至今」区间内
    # （上一条不是今天、不是昨天，但仍在同一自然周内）
    this_monday = today - timedelta(days=today.weekday())
    if this_monday <= prev_day < today:
        return f"{_WEEKDAYS[cur.weekday()]} {cur.strftime('%H:%M')}"

    # 更早：完整日期 + 时刻
    return f"{cur.year}年{cur.month}月{cur.day}日 {cur.strftime('%H:%M')}"
