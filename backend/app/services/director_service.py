"""群导演（集中式，MVP）：

群沉默 > 60s（world_tick 排任务）→ 导演选 1 人发言 → 生成 → 审核 → 落库 + 推送。
- 每轮只选 1 个角色；每条之间随机延迟 3~8 秒（模拟打字，由导演自己排下一轮）；
- 单话题最多 max_group_rounds 轮；角色 5 分钟最多 3 条；
- 角色可输出 [PASS] 表示不想说 → 换人；全部 [PASS] 或到轮次上限 → 结束话题；
- 用户一发言（on_user_message）立即暂停，排队的群导演任务被取消。
"""
import random
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, func

from app.config import settings
from app.database import async_session
from app.models.character import Character
from app.models.chat_room import ChatRoom
from app.models.director_state import AiDirectorState
from app.models.message import ChatMessage
from app.models.proactive_log import AiProactiveLog
from app.models.room_character import RoomCharacter
from app.services import review
from app.services.autonomy import get_or_create_character_state, get_or_create_director_state, get_or_create_user_pref
from app.services.deepseek_client import DeepSeekClient
from app.services.task_queue import schedule_task, utc_now
from app.utils.logger import get_logger
from app.utils.time import CHINA_TZ, utc_iso
from app.utils.notify_payload import avatar_path

logger = get_logger("director")

RATE_WINDOW_S = 300       # 频控窗口：5 分钟
RATE_MAX_PER_WINDOW = 3   # 每个角色 5 分钟最多 3 条
MIN_GROUP_CHARS = 2       # 群里至少 2 个 AI 角色才自聊
MIN_MSG_DELAY_S = 3       # 每条之间的最小间隔
MAX_MSG_DELAY_S = 8       # 每条之间的最大间隔
# 群发言输出上限。推理模型（deepseek-flash）会先输出 reasoning_content 且计入 token 预算，
# 预算太小会 finish_reason=length + 空正文，触发 deepseek_client 的 4 倍重试 → 一次调用花两次钱。
# max_tokens 只是上限、不按上限计费，调大到能容纳 reasoning 不会多花钱，反而避免重试。
MAX_TOKENS = 1024
# 离线主动档位（小时）：用户不在线时 5h→24h→72h 各开一轮话题，走完 3 档后停摆
OFFLINE_BACKOFF_STEPS_H = (5, 24, 72)
_PASS_RE = re.compile(r"^(\[?\s*PASS\s*\]?|不想说|不说话)[！。]?$", re.IGNORECASE)
_NAME_PREFIX_RE = re.compile(r"^(\[\s*[^\]]{1,12}\s*\]|[\u4e00-\u9fa5A-Za-z0-9_]{1,8}\s*[:：.。])\s*")


async def _context(db, room_id: int, limit: int = 8) -> tuple[list[str], datetime | None, str | None]:
    """返回 (格式化最近对话, 最新消息时间, 最近一条用户消息内容)。"""
    res = await db.execute(
        select(ChatMessage)
        .where(ChatMessage.room_id == room_id, ChatMessage.role.in_(["user", "assistant"]), ChatMessage.deleted_at.is_(None))
        .order_by(ChatMessage.id.desc())
        .limit(limit)
    )
    rows = list(res.scalars().all())
    lines = []
    last_at = None
    last_user_text = None
    for m in reversed(rows):
        last_at = m.created_at
        if m.role == "user":
            who = m.sender_name or "你"
            last_user_text = m.content  # 覆盖到最新一条，最终取「最近一条」用户消息（而非最旧一条）
        else:
            who = m.sender_name or "AI"
        lines.append(f"{who}: {m.content}")
    return lines, last_at, last_user_text


async def _count_recent_speech(db, room_id: int, character_id: int, now) -> int:
    res = await db.execute(
        select(func.count(ChatMessage.id)).where(
            ChatMessage.room_id == room_id,
            ChatMessage.role == "assistant",
            ChatMessage.character_id == character_id,
            ChatMessage.created_at >= now - timedelta(seconds=RATE_WINDOW_S),
            ChatMessage.deleted_at.is_(None),
        )
    )
    return res.scalar_one() or 0


async def _log(db, *, character_id, room_id, trigger_type, trigger_reason, score,
               decided_action, message_id=None, usage=None, review_status="pending",
               review_reason=None, note=None) -> None:
    db.add(AiProactiveLog(
        character_id=character_id, room_id=room_id, recipient_id=None,
        trigger_type=trigger_type, trigger_reason=trigger_reason, score=score,
        decided_action=decided_action, is_proactive=True, message_id=message_id,
        model=settings.deepseek_model,
        prompt_tokens=(usage or {}).get("prompt_tokens", 0),
        completion_tokens=(usage or {}).get("completion_tokens", 0),
        review_status=review_status, review_reason=review_reason, note=note,
    ))


def _end_topic(director: AiDirectorState, offline: bool = False) -> None:
    """结束当前话题：防无限自聊，等待 idle 静默或用户再发言。"""
    director.topic_ended_at = utc_now()
    director.topic = None
    director.turn_count = 0
    director.last_speaker_id = None
    director.round_started_at = None
    # 离线场景：一轮话题结束 = 一次离线主动档位（5h→24h→72h 后停摆）
    if offline:
        director.offline_strikes += 1


async def handle_group_director(task) -> None:
    payload = task.payload or {}
    room_id = payload.get("room_id")
    if not room_id:
        return

    async with async_session() as db:
        room = (await db.execute(select(ChatRoom).where(ChatRoom.id == room_id))).scalar_one_or_none()
        if room is None or room.type != "group":
            return
        pref = await get_or_create_user_pref(db, room.owner_id)
        if not pref.group_self_chat:
            return
        director = await get_or_create_director_state(db, room.id)
        # 用户离线：仅当离线档位已用尽（>=3 档）才停摆；否则仍按离线档位执行
        from app.websocket.manager import manager
        user_online = manager.is_user_online(room.owner_id)
        if not user_online and director.offline_strikes >= len(OFFLINE_BACKOFF_STEPS_H):
            return
        if director.paused:
            # 用户已插入：本次任务不发言
            return

        chars = (
            await db.execute(
                select(Character).join(RoomCharacter, RoomCharacter.character_id == Character.id)
                .where(
                    RoomCharacter.room_id == room_id,
                    # 【修复 2026-10-03】软删角色（is_active=False）不应再在群里发言/被选中
                    Character.is_active == True,  # noqa: E712
                ).order_by(RoomCharacter.id)
            )
        ).scalars().all()
        if len(chars) < MIN_GROUP_CHARS:
            return

        # 数据库时间戳（round_started_at / run_at / 频控窗口）统一用 naive UTC，
        # 与 autonomy / scheduler 的口径一致。若误用「北京时间墙钟」会和 naive UTC
        # 错位 8 小时：run_at 排到 8 小时后（连续自聊卡死）、round_started_at 让 stale 兜底失效。
        now_utc = utc_now()
        # 注入 AI 的「现在时间」用北京时间（墙上时间），仅用于拼 prompt，避免 AI 提到的时间比用户差 8 小时。
        now_china = now_utc.replace(tzinfo=timezone.utc).astimezone(CHINA_TZ)
        context, last_at, last_user_text = await _context(db, room_id)

        # AI 客户端：严格用群主（room owner）自带 Key，未配置则群自聊跳过。
        # 每个用户 Key 独立，不兜底平台 Key（未配 Key 时主聊天由 WS 4002 提示）。
        # 必须在设置 topic 之前解析：否则未配 Key 时会把 topic 污染成「进行中」导致卡话题。
        from app.services.api_key_service import ApiKeyService
        client, _ = await ApiKeyService(db).get_client_for(room.owner_id)
        if client is None:
            await db.commit()
            return
        deepseek = client

        # 轮次上限：话题已满 → 结束
        if director.turn_count >= pref.max_group_rounds:
            _end_topic(director, offline=not user_online)
            await db.commit()
            return

        # 频控：过滤 5 分钟已满的角色
        candidates: list[Character] = []
        for c in chars:
            cnt = await _count_recent_speech(db, room_id, c.id, now_utc)
            if cnt < RATE_MAX_PER_WINDOW:
                candidates.append(c)
        if not candidates:
            _end_topic(director, offline=not user_online)
            await db.commit()
            return

        # 加权选人：活跃度 + 话题相关(被点名) + 随机 - 最近发言惩罚 - 频控惩罚
        mention_text = " ".join(context[-3:])
        last_speaker_id = director.last_speaker_id
        weighted = []
        for c in candidates:
            w = 0.15
            if c.id == last_speaker_id:
                w -= 0.5
            if c.name in mention_text:
                w += 0.35
            cnt = await _count_recent_speech(db, room_id, c.id, now_utc)
            w -= (cnt / RATE_MAX_PER_WINDOW) * 0.4
            w += random.uniform(0, 0.4)
            weighted.append((w, c))
        weighted.sort(key=lambda x: x[0], reverse=True)

        # 当前话题（首次开话题时取最近一条用户消息）
        topic = director.topic
        if not topic:
            topic = (last_user_text or "大家随便聊聊")[:50]
            director.topic = topic
            director.round_started_at = now_utc

        # 逐位候选尝试发言：遇到 [PASS]/空内容换下一位。
        # 只尝试加权最高的前 2 名，避免最坏一轮对 N 个角色各调一次 LLM（成本失控）。
        # 权重已把频控/最近发言惩罚/话题相关都算进去了，头名大概率愿意开口；
        # 若前 2 名都 [PASS]，视为本轮无人想聊，直接结束话题。
        content = None
        used_usage = {}
        speaker = None
        reason = f"话题进行中第{director.turn_count + 1}轮"
        trigger_type = "group_round"
        for w, c in weighted[:2]:
            content, used_usage = await _generate(room, c, topic, context, now_china, deepseek)
            if not content or _PASS_RE.match(content.strip()):
                await _log(db, character_id=c.id, room_id=room_id, trigger_type=trigger_type,
                           trigger_reason="角色输出 [PASS] 不想说话", score=None,
                           decided_action="pass", note="[PASS]")
                continue
            # 去掉模型可能自己加的「名字:」前缀
            if c.name in content[:len(c.name) + 3]:
                content = _NAME_PREFIX_RE.sub("", content).strip() or content
            speaker = c
            break

        if speaker is None:
            # 全部 [PASS] 或生成失败：结束话题
            _end_topic(director, offline=not user_online)
            await db.commit()
            return

        # 审核
        if review.has_narration(content):
            content = content.lstrip("（【〔【(（")
        passed, r_reason = review.review_content(content)
        if not passed:
            await _log(db, character_id=speaker.id, room_id=room_id, trigger_type=trigger_type,
                       trigger_reason=f"审核拦截({r_reason})", score=None, decided_action="pass",
                       usage=used_usage, review_status="rejected", review_reason=r_reason)
            _end_topic(director, offline=not user_online)
            await db.commit()
            return

        # 落库 + 推送
        msg = ChatMessage(
            room_id=room_id,
            sender_id=room.owner_id,
            role="assistant",
            content=content,
            sender_name=speaker.name,
            character_id=speaker.id,
            is_proactive=True,
            proactive_type="group_director",
            task_id=task.id,
            meta={
                "trigger_type": trigger_type,
                "topic": topic[:100],
                "model": settings.deepseek_model,
                "usage": used_usage,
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
            "proactive_type": "group_director",
            "created_at": utc_iso(msg.created_at),
            "room_id": room_id,
        })
        # 跨房间全局提醒
        await manager.push_to_user(room.owner_id, {
            "type": "ai_message_notify",
            "room_id": room_id,
            "content": msg.content,
            "sender_name": msg.sender_name,
            "proactive_type": "group_director",
            "avatar_url": avatar_path(room, speaker),
            "room_name": room.name or "",
            "created_at": utc_iso(msg.created_at),
        })

        await _log(db, character_id=speaker.id, room_id=room_id, trigger_type=trigger_type,
                   trigger_reason=reason, score=None, decided_action="send",
                   message_id=msg.id, usage=used_usage, review_status="passed", note=content)

        # 角色发言时间窗（供审计；频控以 chat_messages 计数为准）
        st = await get_or_create_character_state(db, speaker.id)
        window = list(st.group_speech_window or [])[-10:]
        window.append(utc_iso(now_utc))
        st.group_speech_window = window

        # 推进轮次：未达上限则排下一轮（延迟 3~8s 模拟打字），已达上限则结束话题
        director.last_speaker_id = speaker.id
        director.turn_count += 1
        if director.turn_count >= pref.max_group_rounds:
            _end_topic(director, offline=not user_online)
        else:
            delay_s = random.uniform(MIN_MSG_DELAY_S, MAX_MSG_DELAY_S)
            await schedule_task(
                db,
                kind="group_director",
                scope_key=f"group:{room_id}",
                run_at=now_utc + timedelta(seconds=delay_s),
                payload={"room_id": room_id},
            )
        await db.commit()

        # 群自聊也要进记忆链路：本轮发言落库后触发**群会话摘要 + 角色记忆**回流。
        # 【2026-10-05】原来传 (room_id, 0, "") → 只刷摘要、完全不写 RoleMemory，
        # 于是「角色在群里自聊时说过的话」在跨会话/私聊里永远想不起来（自聊内容成了记忆盲区）。
        # 现在传入发言者与其内容：spawn_group_backflow 会写一条 source_type='group' 的 public 记忆，
        # 该角色之后在任何群/私聊场合都能回忆起"我在群里说过这句"。
        # 成本可控：add_role_memory 有 content_hash/近似/语义四级去重，重复内容不会新增；
        # maybe_summarize 按 SUMMARY_STEP 节流，未达阈值不调模型。
        from app.services.cross_session import spawn_group_backflow
        spawn_group_backflow(room_id, speaker.id, content)


async def _generate(room: ChatRoom, speaker: Character, topic: str, context: list[str], now, deepseek: DeepSeekClient) -> tuple[str, dict]:
    """生成群里的一句话发言。deepseek 由调用方按「群主 BYOK」解析后传入（未配 Key 已在上层跳过）。"""
    from app.services.group_context import build_group_context
    async with async_session() as db:
        group_ctx = await build_group_context(db, room.id, speaker_character_id=speaker.id)
    system = (
        f"你是{speaker.name}（{speaker.identity}）。"
        + (f"性格：{speaker.personality}。" if speaker.personality else "")
        + (f"口癖：{speaker.speaking_style}（偶尔自然带一次即可，不要每句话都加）。" if speaker.speaking_style else "")
        + "\n"
        + group_ctx
    )
    user = (
        f"当前话题：{topic}\n最近对话：\n"
        + ("\n".join(context) if context else "（还没有对话）")
        + f"\n\n现在时间{now.strftime('%Y-%m-%d %H:%M')}，轮到你发言。\n"
        "规则：\n"
        "1. 只输出一句话，不超过 30 字；\n"
        "2. 直接说话，不要旁白、心理描写或动作描写；\n"
        "3. 不要开场白和客套话（如\"大家好\"\"你们好呀\"\"我来啦\"\"那我们来聊吧\"），直接接着话题说内容；\n"
        "4. 顺着当前话题或自然回应上一位发言者，带一点角色个性；\n"
        "5. 如果实在不想说，只输出 [PASS]。"
    )
    content, usage = await deepseek.call_meta(
        [{"role": "system", "content": system}, {"role": "user", "content": user}],
        max_tokens=MAX_TOKENS,
        temperature=1.0,
    )
    return (content or "").strip(), usage
