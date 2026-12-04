"""私聊主动消息（MVP）：

触发器 → 评分 → 生成（带由头）→ 审核 → 落库 + WebSocket 推送 → 审计日志 + 退避推进。

score = intimacy*0.3 + topic*0.2 + silent*0.2 + motive*0.2 + rand*0.1 - 打扰成本 - 冷却 - 未回复惩罚
阈值 0.5；未回复退避 1h → 6h → 24h → 停止；用户回复后重置。
"""
import random
from datetime import timedelta, timezone

from sqlalchemy import select, func

from app.config import settings
from app.database import async_session
from app.models.character import Character
from app.models.chat_room import ChatRoom
from app.models.character_state import CharacterState
from app.models.message import ChatMessage
from app.models.proactive_log import AiProactiveLog
from app.services import review
from app.services.autonomy import get_or_create_character_state, get_or_create_user_pref
from app.services.deepseek_client import DeepSeekClient
from app.services.task_queue import utc_now
from app.utils.time import CHINA_TZ, utc_iso
from app.utils.notify_payload import avatar_path

# 未回复退避档位（小时）：第 1/2/3 次主动之间隔 1h / 6h / 24h
BACKOFF_STEPS_H = (1, 6, 24)
# 离线主动档位（小时）：用户不在线时 5h→24h→72h 各主动一次，走完 3 档后停摆
OFFLINE_BACKOFF_STEPS_H = (5, 24, 72)
# 连续未回复次数达到该值后停止主动
MAX_UNANSWERED = 4
# 首次主动前的最低沉默时长
FIRST_SILENCE_H = 24
# 评分阈值：超过才发
SCORE_THRESHOLD = 0.5
# 内容生成参数：短输出。但推理模型会先输出 reasoning_content 计入预算，
# 预算太小会 finish_reason=length + 空正文，触发 deepseek_client 的 4 倍重试（双倍消费）。
# max_tokens 是上限非计费额，调大只给 reasoning 留空间，不会让正文变长（prompt 已限定一句话）。
MAX_TOKENS = 1024


async def _recent_context(db, room_id: int, character: Character, limit: int = 6) -> list[str]:
    """最近几轮对话，格式化为「说话者: 内容」。"""
    res = await db.execute(
        select(ChatMessage)
        .where(ChatMessage.room_id == room_id, ChatMessage.role.in_(["user", "assistant"]), ChatMessage.deleted_at.is_(None))
        .order_by(ChatMessage.id.desc())
        .limit(limit)
    )
    lines = []
    for m in reversed(list(res.scalars().all())):
        if m.role == "user":
            who = "你"
        else:
            who = character.name if not m.sender_name else m.sender_name
        lines.append(f"{who}: {m.content}")
    return lines


async def _count_proactive_today(db, owner_id: int) -> int:
    """该用户今天（中国时区日期）收到的主动消息总数（跨所有私聊）。"""
    import datetime as _dt
    china_midnight = _dt.datetime.now(CHINA_TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    utc_start = china_midnight.astimezone(_dt.timezone.utc).replace(tzinfo=None)
    res = await db.execute(
        select(func.count(ChatMessage.id))
        .join(ChatRoom, ChatRoom.id == ChatMessage.room_id)
        .where(
            ChatRoom.owner_id == owner_id,
            # 【BUG 修复 2026-10-03】docstring 写的是「跨所有私聊」，但原查询没有限定房间类型，
            # 把群聊导演的发言（group_director）也算进了私聊每日配额：一个活跃的群聊能瞬间
            # 吃掉全部 3 条配额，导致私聊主动消息被 daily_cap 永久压制。
            ChatRoom.type == "private",
            ChatMessage.is_proactive == True,  # noqa: E712
            ChatMessage.proactive_type == "proactive_private",
            ChatMessage.created_at >= utc_start,
        )
    )
    return res.scalar_one() or 0


def _in_dnd(china_now, dnd_start, dnd_end) -> bool:
    if dnd_start is None or dnd_end is None:
        return False
    t = china_now.time()
    if dnd_start <= dnd_end:
        return dnd_start <= t < dnd_end
    return t >= dnd_start or t < dnd_end  # 跨午夜


def _score(now_china, st: CharacterState, last_interaction, in_dnd: bool) -> float:
    last_china = last_interaction.replace(tzinfo=timezone.utc).astimezone(CHINA_TZ)
    silence_h = max(0.0, (now_china - last_china).total_seconds() / 3600.0)
    intimacy = 0.6
    topic = 0.5
    silent = min(1.0, silence_h / FIRST_SILENCE_H)
    motive = 0.5
    rand = random.random()
    bother = 0.25 if in_dnd else 0.0
    # 冷却惩罚：仅当冷却「尚未到期」时才扣分。
    # 【重要 BUG 修复 2026-10-03】此前写成 `if st.private_cooldown_until`（只看非空），
    # 而用户每发一句话 on_user_message 就会把该字段设为 now+24h，且此后永不清空——
    # 导致每次评分都恒定 -0.3，最高分 0.38 < 阈值 0.5，私聊主动消息一条都发不出去。
    now_utc = now_china.astimezone(timezone.utc).replace(tzinfo=None)
    cooldown_active = st.private_cooldown_until is not None and st.private_cooldown_until > now_utc
    cooldown_penalty = 0.3 if cooldown_active else 0.0
    unreplied = min(0.5, st.unanswered_strikes * 0.2)
    return (
        intimacy * 0.3 + topic * 0.2 + silent * 0.2 + motive * 0.2 + rand * 0.1
        - bother - cooldown_penalty - unreplied
    )


async def _log(db, *, character_id, room_id, recipient_id, trigger_type, trigger_reason,
               score, decided_action, message_id=None, model=None, usage=None,
               review_status="pending", review_reason=None, note=None) -> None:
    db.add(AiProactiveLog(
        character_id=character_id,
        room_id=room_id,
        recipient_id=recipient_id,
        trigger_type=trigger_type,
        trigger_reason=trigger_reason,
        score=score,
        decided_action=decided_action,
        is_proactive=True,
        message_id=message_id,
        model=model,
        prompt_tokens=(usage or {}).get("prompt_tokens", 0),
        completion_tokens=(usage or {}).get("completion_tokens", 0),
        review_status=review_status,
        review_reason=review_reason,
        note=note,
    ))


async def handle_proactive_private(task) -> None:
    """由调度器 dispatch 调用：执行一轮私聊主动决策。"""
    payload = task.payload or {}
    room_id = payload.get("room_id")
    character_id = payload.get("character_id")
    if not room_id or not character_id:
        return

    async with async_session() as db:
        room = (await db.execute(select(ChatRoom).where(ChatRoom.id == room_id))).scalar_one_or_none()
        if room is None or room.type != "private":
            return
        character = (await db.execute(select(Character).where(Character.id == character_id))).scalar_one_or_none()
        if character is None:
            return
        pref = await get_or_create_user_pref(db, room.owner_id)
        if not pref.proactive_private:
            await _log(db, character_id=character_id, room_id=room_id, recipient_id=room.owner_id,
                       trigger_type="time_elapsed", trigger_reason="用户已关闭主动私聊",
                       score=None, decided_action="pass", review_status="pending")
            await db.commit()
            return
        # 用户离线：仅当离线档位已用尽（>=3 档）才停摆；否则仍按离线档位执行
        from app.websocket.manager import manager
        user_online = manager.is_user_online(room.owner_id)
        st = await get_or_create_character_state(db, character_id)
        if not user_online and st.offline_strikes >= len(OFFLINE_BACKOFF_STEPS_H):
            await _log(db, character_id=character_id, room_id=room_id, recipient_id=room.owner_id,
                       trigger_type="time_elapsed", trigger_reason="离线档位已用尽(5h/24h/72h)，停摆不再主动",
                       score=None, decided_action="pass", review_status="pending")
            await db.commit()
            return

        now = utc_now()
        # 数据库 naive UTC → 显式附时区 → 转中国墙钟（供 DND 时段与「已沉默几小时」展示）
        now_china = now.replace(tzinfo=timezone.utc).astimezone(CHINA_TZ)

        # 1) 从未聊过 → 不主动打扰
        last_user_msg = (await db.execute(
            select(func.max(ChatMessage.created_at)).where(
                ChatMessage.room_id == room_id, ChatMessage.role == "user"
            )
        )).scalar_one_or_none()
        if last_user_msg is None:
            await _log(db, character_id=character_id, room_id=room_id, recipient_id=room.owner_id,
                       trigger_type="time_elapsed", trigger_reason="尚未聊过，不主动打扰",
                       score=None, decided_action="pass")
            await db.commit()
            return

        # 2) 用户是否已回复上次主动消息 → 重置退避
        # 只统计「主动关怀」消息：委派答复（proactive_type='delegation'）同样 is_proactive=True，
        # 若不过滤会被误判为「刚发过主动消息」，导致退避基准错乱。
        last_proactive = (await db.execute(
            select(func.max(ChatMessage.created_at)).where(
                ChatMessage.room_id == room_id,
                ChatMessage.is_proactive == True,  # noqa: E712
                ChatMessage.proactive_type == "proactive_private",
            )
        )).scalar_one_or_none()
        if last_proactive is not None and last_user_msg > last_proactive:
            st.unanswered_strikes = 0
            st.private_cooldown_until = last_user_msg + timedelta(hours=FIRST_SILENCE_H)
            await _log(db, character_id=character_id, room_id=room_id, recipient_id=room.owner_id,
                       trigger_type="user_replied_reset",
                       trigger_reason="用户已回复上次主动消息，冷却重置",
                       score=None, decided_action="pass")
            await db.commit()
            return

        # 3) 已连续未回复达到上限 → 停止主动
        if st.unanswered_strikes >= MAX_UNANSWERED:
            st.private_cooldown_until = None
            await _log(db, character_id=character_id, room_id=room_id, recipient_id=room.owner_id,
                       trigger_type="time_elapsed", trigger_reason="连续未回复，已停止主动",
                       score=None, decided_action="pass")
            await db.commit()
            return

        # 4) 每日上限
        if await _count_proactive_today(db, room.owner_id) >= pref.max_proactive_daily:
            await _log(db, character_id=character_id, room_id=room_id, recipient_id=room.owner_id,
                       trigger_type="daily_cap", trigger_reason="已达每日主动上限",
                       score=None, decided_action="pass")
            await db.commit()
            return

        # 5) 免打扰时段
        in_dnd = _in_dnd(now_china, pref.dnd_start, pref.dnd_end)
        if in_dnd:
            st.private_cooldown_until = now + timedelta(minutes=30)
            await _log(db, character_id=character_id, room_id=room_id, recipient_id=room.owner_id,
                       trigger_type="dnd", trigger_reason="处于免打扰时段",
                       score=None, decided_action="muted")
            await db.commit()
            return

        # 6) 评分
        last_interaction = last_user_msg
        score = _score(now_china, st, last_interaction, in_dnd)
        if score < SCORE_THRESHOLD:
            await _escalate(db, st, now, score, character_id, room_id, room.owner_id,
                            reason=f"评分不足({score:.2f})，按退避推进", user_online=user_online)
            await db.commit()
            return

        # 7) 生成内容（必须有由头）+ 审核
        # 每个用户 Key 独立：未配 Key 直接跳过本轮主动关怀（不兜底平台 Key）
        from app.services.api_key_service import resolve_client
        client = await resolve_client(db, room.owner_id)
        if client is None:
            await db.commit()
            return
        history = await _recent_context(db, room_id, character)
        content, usage = await _generate(character, history, last_user_msg, now_china, client)
        if review.has_empty_opener(content) or review.has_narration(content):
            await _escalate(db, st, now, score, character_id, room_id, room.owner_id,
                            reason="生成内容无由头或带旁白，按退避推进", rejected=True, usage=usage,
                            user_online=user_online)
            await db.commit()
            return
        passed, reason = review.review_content(content)
        if not passed:
            await _escalate(db, st, now, score, character_id, room_id, room.owner_id,
                            reason=f"审核拦截({reason})，按退避推进", rejected=True, usage=usage,
                            user_online=user_online)
            await db.commit()
            return

        # 8) 落库 + 推送 + 日志
        msg = ChatMessage(
            room_id=room_id,
            sender_id=room.owner_id,
            role="assistant",
            content=content,
            sender_name=character.name,
            character_id=character.id,
            is_proactive=True,
            proactive_type="proactive_private",
            task_id=task.id,
            meta={
                "trigger_type": "time_elapsed",
                "trigger_reason": f"沉默 {FIRST_SILENCE_H}h 未互动触发",
                "score": round(score, 3),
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
            "proactive_type": "proactive_private",
            "created_at": utc_iso(msg.created_at),
            "room_id": room_id,
        })
        # 跨房间全局提醒：不管用户当前在哪个页面/房间，都推一条通知
        # proactive_type/avatar_url/room_name 供客户端做「按会话分组 + 头像」的微信式通知
        await manager.push_to_user(room.owner_id, {
            "type": "ai_message_notify",
            "room_id": room_id,
            "content": msg.content,
            "sender_name": msg.sender_name,
            "proactive_type": "proactive_private",
            "avatar_url": avatar_path(room, character),
            "room_name": room.name or "",
            "created_at": utc_iso(msg.created_at),
        })

        await _log(db, character_id=character_id, room_id=room_id, recipient_id=room.owner_id,
                   trigger_type="time_elapsed",
                   trigger_reason=f"沉默 {FIRST_SILENCE_H}h 未互动触发，评分 {score:.2f}",
                   score=score, decided_action="send", message_id=msg.id,
                   model=settings.deepseek_model, usage=usage, review_status="passed", note=content)

        # 9) 推进退避：离线时推进离线档位，在线时推进未回复档位
        if not user_online:
            st.offline_strikes += 1
        else:
            st.unanswered_strikes += 1
            n = st.unanswered_strikes
            if n >= MAX_UNANSWERED:
                st.private_cooldown_until = None  # 再没回复就停止
            else:
                st.private_cooldown_until = now + timedelta(hours=BACKOFF_STEPS_H[n - 1])
        await db.commit()


async def _escalate(db, st: CharacterState, now, score, character_id, room_id, owner_id,
                    reason: str, rejected: bool = False, usage: dict | None = None,
                    user_online: bool = True) -> None:
    """评分不足/内容不合格时：不发消息，但按退避推进（避免每小时重复重试刷日志）。"""
    if not user_online:
        # 离线场景：推进离线档位（5h→24h→72h），走完 3 档后停摆
        st.offline_strikes += 1
        await _log(db, character_id=character_id, room_id=room_id, recipient_id=owner_id,
                   trigger_type="score_low" if not rejected else "review",
                   trigger_reason=reason, score=score, decided_action="pass",
                   model=settings.deepseek_model, usage=usage,
                   review_status="rejected" if rejected else "pending",
                   review_reason=reason if rejected else None)
        return
    st.unanswered_strikes += 1
    n = st.unanswered_strikes
    if n >= MAX_UNANSWERED:
        st.private_cooldown_until = None
    else:
        st.private_cooldown_until = now + timedelta(hours=BACKOFF_STEPS_H[n - 1])
    await _log(db, character_id=character_id, room_id=room_id, recipient_id=owner_id,
               trigger_type="score_low" if not rejected else "review",
               trigger_reason=reason, score=score, decided_action="pass",
               model=settings.deepseek_model, usage=usage,
               review_status="rejected" if rejected else "pending",
               review_reason=reason if rejected else None)


async def _generate(character: Character, history: list[str], last_user_msg, now_china,
                    deepseek: DeepSeekClient) -> tuple[str, dict]:
    """生成一条「有由头」的主动消息。"""
    personality = f"，性格：{character.personality}" if character.personality else ""
    style = f"，口癖：{character.speaking_style}（偶尔自然带一次即可，不要每句话都加）" if character.speaking_style else ""
    hist_text = "\n".join(history) if history else "（还没有聊天记录，但你们认识）"
    system = (
        f"你是{character.name}（{character.identity}）{personality}{style}。"
        f"你和用户是{character.relationship or '亲密的朋友'}。"
    )
    user = (
        f"现在时间是{now_china.strftime('%Y-%m-%d %H:%M')}。"
        + "你和用户已经{}小时没联系了，".format(
            int((now_china - last_user_msg.replace(tzinfo=timezone.utc).astimezone(CHINA_TZ)).total_seconds() // 3600)
        )
        + f"最近聊天记录：\n{hist_text}\n\n"
        "现在你决定主动给 ta 发一条消息。\n"
        "规则：\n"
        "1. 只输出一句话，不超过 40 字；\n"
        "2. 必须有具体的由头（比如 ta 上次说的事、当前时间、节日、你在做的事），"
        "禁止发「在吗」「干嘛呢」这类空洞的话；\n"
        "3. 符合你的人设，直接说话，不要旁白或动作描写。"
    )
    content, usage = await deepseek.call_meta(
        [{"role": "system", "content": system}, {"role": "user", "content": user}],
        max_tokens=MAX_TOKENS,
        temperature=1.0,
    )
    return (content or "").strip(), usage
