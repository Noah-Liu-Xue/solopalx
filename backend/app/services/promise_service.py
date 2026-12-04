"""时间约定主动消息（time_promise）：

AI 在聊天里和用户约定了未来某个具体时间（如「明天七点我叫你」「周六晚八点聊」），
到点由调度器主动兑现这条约定。

链路：
1. AI 回复落库后 maybe_extract_promise（正则预筛 + LLM 抽取时间约定）→ 写 delay_tasks(kind="time_promise")；
2. scheduler 到点 dispatch → handle_time_promise（生成兑现消息 → 审核 → 落库 + WS 推送 + 审计日志）。

设计要点：
- 独立于 proactive_private 的评分/退避/每日上限——这是用户与 AI 的明确约定，到点即发（仍走审核 + BYOK）；
  例外（2026-10-08 拟真防线）：排期之后用户若已有互动、且距触发 ≤3 小时，跳过兑现——
  「约了九点叫起床，七点就爬起来聊天，九点还机械叫早」非常出戏（用户实测踩过）。
- 私聊 + 群聊都支持：私聊归属房间绑定角色，群聊归属「本轮发言的角色」（speaker_character_id），
  绝不猜、不兜底成「群内第一个成员」，否则会张冠李戴地把别人的约定记到某个角色头上；
- DB 时间一律 naive UTC（铁律），中国墙钟只用于提示词与展示；
- 全程异常静默：提取/兑现失败绝不阻断正常聊天主链路。
"""
import json
import logging
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, func

from app.config import settings
from app.database import async_session
from app.models.character import Character
from app.models.chat_room import ChatRoom
from app.models.delay_task import DelayTask
from app.models.message import ChatMessage
from app.models.room_character import RoomCharacter
from app.services import review
from app.services.deepseek_client import DeepSeekClient
from app.services.proactive_service import _log
from app.services.task_queue import utc_now
from app.utils.time import CHINA_TZ, utc_iso
from app.utils.notify_payload import avatar_path

logger = logging.getLogger(__name__)

MAX_TOKENS = 1024
# 提取预算：推理模型 reasoning 计入 max_tokens，太小会空正文（提取类 ≥1200，踩过坑）
EXTRACT_MAX_TOKENS = 1200
# 约定有效窗口：至少 5 分钟后、至多 7 天内（太近来不及、太远无意义）
MIN_LEAD = timedelta(minutes=5)
MAX_LEAD = timedelta(days=7)
# 全局每天最多排的约定数（防 LLM 幻觉连环排期刷爆调度器）
MAX_PROMISES_PER_DAY = 6

# 正则预筛：回复里出现「时间约定」线索才值得调 LLM（省 token）
_HINT_RE = re.compile(
    r"(明天|后天|大后天|明早|明晚|今晚|今早|周末|周[一二三四五六日天]|星期[一二三四五六日天]"
    r"|\d{1,2}[号日]|\d{1,2}[点：:]\d{0,2}分?|叫你|叫醒|提醒你|等你|不见不散|准时)"
)
_JSON_RE = re.compile(r"\{.*\}", re.S)


def _now_china() -> datetime:
    """当前中国墙钟（naive，仅用于提示词与校验展示）。"""
    return utc_now().replace(tzinfo=timezone.utc).astimezone(CHINA_TZ).replace(tzinfo=None)


def _china_naive_to_utc(naive_china: datetime) -> datetime:
    """北京墙钟(naive) → UTC naive（DB 存储口径，铁律）。"""
    return naive_china.replace(tzinfo=CHINA_TZ).astimezone(timezone.utc).replace(tzinfo=None)


# 取消意图（打在**用户消息**上，不是 AI 回复）：
# 「别叫我了 / 不用叫 / 不提醒了 / 取消闹钟 / 算了别喊了」——明确撤销已排期的时间约定。
# 注意别把「别忘了叫我」当成取消（动词必须紧跟否定词），也别把疑问句
# 「要不要叫你起床」误判（下面 _not_cancel 排除）。
# 「用户自主行为」正则：what/回复里出现这些，说明不是 AI 的承诺，而是用户的安排
_SELF_ACTION_RE = re.compile(r"(用户|你)(自己|记得|别忘了|要)(起床|起|吃|做|去|睡|上班|记得)")

_CANCEL_RE = re.compile(
    r"(别|不要|不用|不需要|无需|取消|撤销|算了)(?:再|那么|今晚|明天|明早|早上)?"
    r"(叫|喊|提醒|闹钟|叫我|喊我)"
)
_CANCEL_RE2 = re.compile(r"不(?:叫|喊|提醒)(?:了|我|你)?")


def _is_cancel_intent(user_input: str) -> bool:
    text = (user_input or "").strip()
    if not text or "要不要" in text or "要叫" in text and "不要" not in text:
        return False
    return bool(_CANCEL_RE.search(text) or _CANCEL_RE2.search(text))


async def maybe_cancel_promise(db, *, room_id: int, user_input: str) -> int:
    """用户明确取消约定时，撤销该房间待兑现的 time_promise 任务，返回撤销条数。

    为什么必须有这条路（2026-10-09 用户实测）：time_promise 一旦排期就独立于评分体系
    「到点即发」，用户当晚说「九点别叫了」只是聊天内容，排期任务不会消失 → 第二天照样叫。
    取消是聊天的自然语言行为，必须显式落到任务状态上。
    """
    try:
        if not _is_cancel_intent(user_input):
            return 0
        tasks = (await db.execute(
            select(DelayTask).where(
                DelayTask.kind == "time_promise",
                DelayTask.scope_key.like(f"promise:{room_id}:%"),
                DelayTask.status.in_(("pending", "running")),
            )
        )).scalars().all()
        n = 0
        for t in tasks:
            t.status = "cancelled"
            n += 1
            logger.info("[promise] 用户取消约定 → 任务 %s 置 cancelled（what=%s）",
                        t.id, str((t.payload or {}).get("what"))[:24])
        if n:
            await db.commit()
            logger.info("[promise] room=%s 共撤销 %d 条待兑现约定", room_id, n)
        return n
    except Exception as e:  # 静默：绝不阻断主链路
        logger.warning("[promise] 取消约定失败：%s: %s", type(e).__name__, e)
        return 0


async def maybe_extract_promise(db, *, room_id: int, user_id: int, ai_reply: str,
                                source_id: int | None, deepseek: DeepSeekClient,
                                character_id: int | None = None) -> None:
    """AI 回复落库后的流水线钩子：从回复里提取时间约定并排期。异常静默，绝不阻断主链路。

    character_id：本轮发言的角色。群聊房没有绑定角色，必须由调用方传入
    （handler 的 speaker_character_id），否则无法判断「是谁许下的约定」——这种
    情况直接放弃，不去猜群内第一个成员（猜错会把约定记到别人头上）。
    私聊可省略，回退到 room.character_id。
    """
    try:
        if not ai_reply or len(ai_reply) < 4:
            return
        if not _HINT_RE.search(ai_reply):
            return
        room = (await db.execute(select(ChatRoom).where(ChatRoom.id == room_id))).scalar_one_or_none()
        if room is None:
            return
        cid = character_id if character_id is not None else room.character_id
        if cid is None:
            return
        # 防串味：群聊/多角色房里，只有真正的群成员才配拥有这条约定
        if room.type == "group":
            if character_id is None:
                return
            member = (await db.execute(
                select(RoomCharacter.id).where(
                    RoomCharacter.room_id == room_id, RoomCharacter.character_id == cid
                )
            )).scalar_one_or_none()
            if member is None:
                return
        character = (await db.execute(
            select(Character).where(Character.id == cid)
        )).scalar_one_or_none()
        if character is None:
            return

        # 幂等：同一轮回复只排一次（scope_key 含 source_id）
        dup = (await db.execute(
            select(DelayTask.id).where(
                DelayTask.kind == "time_promise",
                DelayTask.scope_key == f"promise:{room_id}:{source_id}",
                DelayTask.status.in_(("pending", "running")),
            )
        )).scalar_one_or_none()
        if dup:
            return
        # 防刷：全局今天已排的约定数（中国日界）
        day_start_china = _now_china().replace(hour=0, minute=0, second=0, microsecond=0)
        day_start_utc = _china_naive_to_utc(day_start_china)
        count = (await db.execute(
            select(func.count(DelayTask.id)).where(
                DelayTask.kind == "time_promise",
                DelayTask.status.in_(("pending", "running")),
                DelayTask.created_at >= day_start_utc,
            )
        )).scalar() or 0
        if count >= MAX_PROMISES_PER_DAY:
            logger.info("[promise] 今日排期已满（%s），跳过", count)
            return

        info = await _extract_with_llm(deepseek, ai_reply)
        if not info:
            return
        when_raw = str(info.get("when") or "").strip()
        what = str(info.get("what") or "").strip()[:60]
        if not when_raw:
            return
        try:
            target_china = datetime.fromisoformat(when_raw)
            if target_china.tzinfo is not None:
                target_china = target_china.astimezone(CHINA_TZ).replace(tzinfo=None)
        except ValueError:
            return
        now_china = _now_china()
        if target_china <= now_china + MIN_LEAD or target_china > now_china + MAX_LEAD:
            logger.info("[promise] 约定时间不在有效窗口，跳过：%s", when_raw)
            return

        # 兜底防线（2026-10-09）：模型偶有误判，用规则再拦一次「用户自己的事/叫她别叫」——
        # 这些被排期就会出现「说了不叫第二天照样叫」（线上实测 4 条 pending 都是这类）。
        if _SELF_ACTION_RE.search(what) or _SELF_ACTION_RE.search(ai_reply[:200]):
            logger.info("[promise] what 属于用户自主行为，不排期：%s", what)
            return
        run_at = _china_naive_to_utc(target_china)

        # 去重防线（2026-10-09）：同一房间、目标时间相近的 pending 约定只保留一条。
        # 线上实测同一件「明早九点」被排了 4 次 → 到点连叫 4 次（scope_key 含 source_id，
        # 每轮对话都算"新约定"，原有幂等挡不住这种重复）。
        near = (await db.execute(
            select(DelayTask.id).where(
                DelayTask.kind == "time_promise",
                DelayTask.scope_key.like(f"promise:{room_id}:%"),
                DelayTask.status.in_(("pending", "running")),
                DelayTask.run_at >= run_at - timedelta(minutes=30),
                DelayTask.run_at <= run_at + timedelta(minutes=30),
            )
        )).scalar_one_or_none()
        if near:
            logger.info("[promise] 该时段已有待兑现约定（task=%s），跳过重复排期", near)
            return

        db.add(DelayTask(
            kind="time_promise",
            scope_key=f"promise:{room_id}:{source_id}",
            payload={
                "room_id": room_id,
                "character_id": character.id,
                "owner_id": room.owner_id,
                "what": what,
                "when_china": target_china.strftime("%Y-%m-%d %H:%M"),
            },
            run_at=run_at,
        ))
        await db.commit()
        await _log(db, character_id=character.id, room_id=room_id, recipient_id=room.owner_id,
                   trigger_type="time_promise_extract",
                   trigger_reason=f"约定排期：{target_china.strftime('%m-%d %H:%M')} {what}",
                   score=None, decided_action="scheduled",
                   model=settings.deepseek_model, note=ai_reply[:200])
        await db.commit()
        logger.info("[promise] 已排期约定 room=%s at=%s what=%s", room_id, target_china, what)
    except Exception as e:  # noqa: BLE001
        logger.warning("[promise] 时间约定提取失败：%s: %s", type(e).__name__, e)


async def _extract_with_llm(deepseek: DeepSeekClient, ai_reply: str) -> dict | None:
    """LLM 判断回复里是否约定了未来具体时间。返回 {"when": "...", "what": "..."} 或 None。"""
    now_china = _now_china()
    weekday = "周" + "一二三四五六日"[now_china.weekday() % 7]
    system = "你是时间信息抽取器。只输出一个 JSON 对象，不要输出任何其他文字。"
    user = (
        f"当前时间：{now_china.strftime('%Y-%m-%d %H:%M')}（{weekday}）。\n"
        "下面是 AI 角色发给用户的一段话，判断她是否**自己承诺**在「未来某个具体时间」为用户做某事"
        "（例：「明天七点我叫你」→ 明天 07:00；「周六晚上八点我找你聊」→ 周六 20:00；「3号我给你打电话」→ 3 号 09:00）。\n"
        "规则：\n"
        "0. **必须是 AI 自己答应要做的事**。「你自己起床」「你记得吃药」「九点别叫我」这类"
        "**用户自己的事、或 AI 明确表示不做的事，一律 has=false**——那是用户的安排，不是她的承诺。\n"
        "1. 只认明确到日期+时刻的约定；「改天」「以后」「回头」「下次」这类模糊说法一律 has=false；\n"
        "2. 只说了日期没说时刻的（如「3号叫你」），按该日 09:00 估计；\n"
        "3. when 必须是完整的本地时间，格式 YYYY-MM-DDTHH:mm，且必须是未来；\n"
        "4. 拿不准就 has=false。\n"
        '输出示例：{"has": true, "when": "2026-10-04T07:00", "what": "七点叫用户起床"}\n\n'
        f"角色的话：\n{ai_reply[:600]}"
    )
    content, usage = await deepseek.call_meta(
        [{"role": "system", "content": system}, {"role": "user", "content": user}],
        max_tokens=EXTRACT_MAX_TOKENS,
        temperature=0.2,
        effort="low",  # effort=low：时间信息抽取是简单判定任务
    )
    if not content:
        return None
    m = _JSON_RE.search(content)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict) or not data.get("has"):
        return None
    when = str(data.get("when") or "").strip()
    what = str(data.get("what") or "").strip()
    if not when or not what:
        return None
    return {"when": when, "what": what}


async def handle_time_promise(task) -> None:
    """调度器到点执行：兑现时间约定，主动发一条消息（绕过评分/退避/每日上限，仍走审核 + BYOK）。"""
    payload = task.payload or {}
    room_id = payload.get("room_id")
    character_id = payload.get("character_id")
    owner_id = payload.get("owner_id")
    what = payload.get("what") or ""
    when_china = payload.get("when_china") or ""
    if not room_id or not character_id or not owner_id:
        return

    async with async_session() as db:
        room = (await db.execute(select(ChatRoom).where(ChatRoom.id == room_id))).scalar_one_or_none()
        # 私聊与群聊都可兑现（角色在群里许下的约定同样算数）
        if room is None or room.type not in ("private", "group"):
            return
        character = (await db.execute(
            select(Character).where(Character.id == character_id)
        )).scalar_one_or_none()
        if character is None:
            return
        # 群聊：排期后角色可能已被移出群/删号（角色删除会清 delay_tasks，但改成员关系不会），
        # 这里再校验一次成员身份，避免"已经不在群里"的角色忽然冒泡。
        if room.type == "group":
            member = (await db.execute(
                select(RoomCharacter.id).where(
                    RoomCharacter.room_id == room_id, RoomCharacter.character_id == character_id
                )
            )).scalar_one_or_none()
            if member is None:
                return

        # 拟真防线（2026-10-08）：排期之后、触发之前，用户若已在该房间发过消息
        # （约了"明早九点叫起床"，七点就爬起来聊天了），到点再机械兑现非常出戏 → 跳过。
        # 判定：最后一条用户消息晚于排期时间，且距现在 ≤12 小时（超过 3h 的远期提醒
        # 如"周五提醒我交报告"，中间的日常聊天不应作废它）。
        from datetime import timedelta as _td
        last_user_at = (await db.execute(
            select(ChatMessage.created_at).where(
                ChatMessage.room_id == room_id,
                ChatMessage.role == "user",
            ).order_by(ChatMessage.id.desc()).limit(1)
        )).scalar_one_or_none()
        if (last_user_at is not None and task.created_at is not None
                and last_user_at > task.created_at
                and (datetime.utcnow() - last_user_at) <= _td(hours=3)):
            await _log(db, character_id=character_id, room_id=room_id, recipient_id=owner_id,
                       trigger_type="time_promise", trigger_reason="排期后用户已互动，跳过兑现",
                       score=None, decided_action="pass", review_status="pending")
            await db.commit()
            return

        # BYOK：用户未配 Key 直接放弃（不兜底平台 Key）
        from app.services.api_key_service import resolve_client
        client = await resolve_client(db, room.owner_id)
        if client is None:
            await _log(db, character_id=character_id, room_id=room_id, recipient_id=owner_id,
                       trigger_type="time_promise", trigger_reason="未配置 API Key，放弃兑现",
                       score=None, decided_action="pass", review_status="pending")
            await db.commit()
            return

        now_china = _now_china()
        content, usage = await _generate(character, what, when_china, now_china, client)
        if not content:
            await _log(db, character_id=character_id, room_id=room_id, recipient_id=owner_id,
                       trigger_type="time_promise", trigger_reason="生成内容为空，放弃兑现",
                       score=None, decided_action="pass", model=settings.deepseek_model, usage=usage)
            await db.commit()
            return
        if review.has_empty_opener(content) or review.has_narration(content):
            await _log(db, character_id=character_id, room_id=room_id, recipient_id=owner_id,
                       trigger_type="time_promise", trigger_reason="生成内容无由头或带旁白，放弃兑现",
                       score=None, decided_action="pass", model=settings.deepseek_model,
                       usage=usage, review_status="rejected",
                       review_reason="empty_opener_or_narration", note=content)
            await db.commit()
            return
        passed, reason = review.review_content(content)
        if not passed:
            await _log(db, character_id=character_id, room_id=room_id, recipient_id=owner_id,
                       trigger_type="time_promise", trigger_reason=f"审核拦截({reason})，放弃兑现",
                       score=None, decided_action="pass", model=settings.deepseek_model,
                       usage=usage, review_status="rejected", review_reason=reason, note=content)
            await db.commit()
            return

        msg = ChatMessage(
            room_id=room_id,
            sender_id=owner_id,
            role="assistant",
            content=content,
            sender_name=character.name,
            character_id=character.id,
            is_proactive=True,
            proactive_type="time_promise",
            task_id=task.id,
            meta={
                "trigger_type": "time_promise",
                "promise_what": what,
                "promise_when": when_china,
                "model": settings.deepseek_model,
                "usage": usage,
                "review_status": "passed",
            },
        )
        db.add(msg)
        await db.commit()
        await db.refresh(msg)

        from app.websocket.manager import manager
        await manager.broadcast_to_room(room_id, {
            "type": "ai_message",
            "role": "assistant",
            "id": msg.id,
            "content": msg.content,
            "sender_name": msg.sender_name,
            "is_proactive": True,
            "proactive_type": "time_promise",
            "created_at": utc_iso(msg.created_at),
            "room_id": room_id,
        })
        # 跨房间全局提醒：用户在任何页面都能收到（离线走 NotifyService 系统通知）
        await manager.push_to_user(owner_id, {
            "type": "ai_message_notify",
            "room_id": room_id,
            "content": msg.content,
            "sender_name": msg.sender_name,
            "proactive_type": "time_promise",
            "avatar_url": avatar_path(room, character),
            "room_name": room.name or "",
            "created_at": utc_iso(msg.created_at),
        })

        await _log(db, character_id=character_id, room_id=room_id, recipient_id=owner_id,
                   trigger_type="time_promise",
                   trigger_reason=f"兑现约定（{when_china} {what}）",
                   score=None, decided_action="send", message_id=msg.id,
                   model=settings.deepseek_model, usage=usage, review_status="passed", note=content)
        await db.commit()


async def _generate(character: Character, what: str, when_china: str, now_china: datetime,
                    deepseek: DeepSeekClient) -> tuple[str, dict]:
    """生成一条「兑现约定」的主动消息（一句话、扣住约定的事）。"""
    personality = f"，性格：{character.personality}" if character.personality else ""
    style = f"，口癖：{character.speaking_style}（偶尔自然带一次即可）" if character.speaking_style else ""
    system = (
        f"你是{character.name}（{character.identity}）{personality}{style}。"
        f"你和用户是{character.relationship or '亲密的朋友'}。"
    )
    user = (
        f"现在时间是{now_china.strftime('%Y-%m-%d %H:%M')}。"
        f"你之前和用户约定了：{when_china} {what}。现在到了约定时间，"
        "你要主动发一条消息兑现这个约定。\n"
        "规则：\n"
        "1. 只输出一句话，不超过 40 字；\n"
        "2. 必须扣住你们约定的事（叫 ta 起床、提醒 ta、等 ta 之类）；\n"
        "3. 符合你的人设，直接说话，不要旁白或动作描写，禁止「在吗」这类空洞的话。"
    )
    content, usage = await deepseek.call_meta(
        [{"role": "system", "content": system}, {"role": "user", "content": user}],
        max_tokens=MAX_TOKENS,
        temperature=1.0,
    )
    return (content or "").strip(), usage
