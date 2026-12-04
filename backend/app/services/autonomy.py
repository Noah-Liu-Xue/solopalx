"""自主聊天的共享状态与钩子：

- get_or_create 系列：character_state / director_state / user_prefs 懒建行；
- on_user_message：用户一发言 → 私聊重置冷却、群聊暂停导演并取消排队任务（用户优先）；
- on_ai_reply_done：AI 回复完成后恢复群导演（重置话题，让下一轮从「沉默 60s」重新计时）；
- world_tick：周期性规划——私聊该何时主动、群聊沉默该由谁开话题。
"""
from datetime import datetime, timedelta

from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import async_session
from app.models.chat_room import ChatRoom
from app.models.character import Character
from app.models.character_state import CharacterState
from app.models.director_state import AiDirectorState
from app.models.message import ChatMessage
from app.models.room_character import RoomCharacter
from app.models.user_pref import UserPref
from app.services.task_queue import active_task_run_at, cancel_by_scope, has_active_task, schedule_task, utc_now
from app.utils.logger import get_logger

logger = get_logger("autonomy")

# 私聊主动的退避档位（用户未回复时逐级退避，超过 3 档停止主动）
_BACKOFF_STEPS_H = (1, 6, 24)
# 首次主动前的沉默门槛：24 小时未互动
_FIRST_SILENCE_H = 24
# 离线主动档位：用户不在线时 5h→24h→72h 各主动一次，走完 3 档后停摆（不再调用模型）
_OFFLINE_BACKOFF_STEPS_H = (5, 24, 72)
# 连续未回复上限：达到后停止主动私聊（与 proactive_service.MAX_UNANSWERED 保持一致）
_MAX_UNANSWERED = 4
# 规划视界：只排未来 24 小时内的任务（避免任务表无限膨胀）
_PLAN_HORIZON_H = 24


async def get_or_create_character_state(db: AsyncSession, character_id: int) -> CharacterState:
    res = await db.execute(select(CharacterState).where(CharacterState.character_id == character_id))
    st = res.scalar_one_or_none()
    if st is None:
        st = CharacterState(character_id=character_id)
        db.add(st)
        await db.flush()
    return st


async def get_or_create_director_state(db: AsyncSession, room_id: int) -> AiDirectorState:
    res = await db.execute(select(AiDirectorState).where(AiDirectorState.room_id == room_id))
    st = res.scalar_one_or_none()
    if st is None:
        st = AiDirectorState(room_id=room_id, paused=False)
        db.add(st)
        await db.flush()
    return st


async def get_or_create_user_pref(db: AsyncSession, user_id: int) -> UserPref:
    res = await db.execute(select(UserPref).where(UserPref.user_id == user_id))
    pref = res.scalar_one_or_none()
    if pref is None:
        pref = UserPref(
            user_id=user_id,
            proactive_private=True,
            group_self_chat=True,
            max_proactive_daily=2,  # 原 3：下调每日主动私聊上限，降低后台 token 消耗
            max_group_rounds=5,     # 原 8：下调群自聊单话题轮次上限，降低后台 token 消耗
        )
        db.add(pref)
        await db.flush()
    return pref


# ---------------------------------------------------------------------------
# 用户发言钩子（websocket handler 里在收到 user_message 后后台调用）
# ---------------------------------------------------------------------------
async def on_user_message(room_id: int, user_id: int, text: str | None = None) -> None:
    """用户一发言：立即暂停该会话的自主聊天，优先回复用户；私聊时识别「去群里问」委派。"""
    try:
        async with async_session() as db:
            room = (await db.execute(select(ChatRoom).where(ChatRoom.id == room_id))).scalar_one_or_none()
            if room is None:
                return
            now = utc_now()
            if room.type == "private" and room.character_id:
                st = await get_or_create_character_state(db, room.character_id)
                st.last_user_replied_at = now
                st.unanswered_strikes = 0
                st.offline_strikes = 0  # 用户回来了，离线档位清零
                st.private_cooldown_until = now + timedelta(hours=_FIRST_SILENCE_H)
                await cancel_by_scope(db, "proactive_private", f"private:{room.id}:{room.character_id}")
            elif room.type == "group":
                director = await get_or_create_director_state(db, room.id)
                director.paused = True
                director.offline_strikes = 0  # 用户回来了，离线档位清零
                await cancel_by_scope(db, "group_director", f"group:{room.id}")
            # 私聊「去群里问」委派：意图识别 + 角色自主决策（后台异步，不拖慢回复）
            if text and room.type == "private":
                from app.services.delegation_service import maybe_create_delegation
                await maybe_create_delegation(db, room_id, user_id, text)
            await db.commit()
    except Exception as e:
        logger.warning("[autonomy] on_user_message 失败：%s: %s", type(e).__name__, e)


async def on_ai_reply_done(room_id: int) -> None:
    """AI 回复完成：恢复群导演，重置话题状态（新话题从「沉默 60s」重新触发）。"""
    try:
        async with async_session() as db:
            room = (await db.execute(select(ChatRoom).where(ChatRoom.id == room_id))).scalar_one_or_none()
            if room is None or room.type != "group":
                return
            # 群聊发言落库后：后台回流群会话摘要（增量生成，控成本）。
            # 这里刻意传 (room.id, 0, "") = **只刷摘要、不写 RoleMemory**：
            # 本轮「用户↔AI」的群事件记忆由 websocket.handler 的 _extract_group_event 负责写入
            # （那里输入含用户发言 + AI 发言，更完整）；此处若再写一遍会造成同一条事实双写、
            # 并多花一次去重/embedding。而 director 的**自聊**不经过 handler，其记忆写入
            # 由 director_service 自己调 spawn_group_backflow(speaker.id, content) 补齐。
            from app.services.cross_session import spawn_group_backflow
            spawn_group_backflow(room.id, 0, "")
            director = await get_or_create_director_state(db, room.id)
            director.paused = False
            director.topic = None
            director.turn_count = 0
            director.last_speaker_id = None
            director.round_started_at = None
            director.topic_ended_at = None
            await db.commit()
    except Exception as e:
        logger.warning("[autonomy] on_ai_reply_done 失败：%s: %s", type(e).__name__, e)


# ---------------------------------------------------------------------------
# world_tick：周期性规划下一次「该谁主动说话」
# ---------------------------------------------------------------------------
async def world_tick(db: AsyncSession) -> None:
    await _plan_private_proactive(db)
    await _plan_group_director(db)
    # 委派兜底：扫描积压的 pending 评估任务（异步评估失败没跟上时补跑）
    from app.services.delegation_service import scan_pending_delegations
    await scan_pending_delegations(db)
    # 清理历史已完成/已取消的任务行（内部限流：最多每小时一次），防 delay_tasks 无界增长
    from app.services.task_queue import (
        prune_finished_tasks, prune_proactive_logs, reclaim_stale_running,
    )
    try:
        # 先回收「卡在 running」的僵尸任务，否则它们会永久挡住同 scope 的后续排期
        reclaimed = await reclaim_stale_running(db)
        if reclaimed:
            logger.warning("[autonomy] 回收卡在 running 的任务 %s 条", reclaimed)
        pruned = await prune_finished_tasks(db)
        if pruned:
            logger.info("[autonomy] 清理历史延迟任务 %s 条", pruned)
        # 主动消息审计日志同样只增不减（线上已 2.9 万行/7MB），保留 90 天
        logs_pruned = await prune_proactive_logs(db)
        if logs_pruned:
            logger.info("[autonomy] 清理过期主动消息审计日志 %s 条", logs_pruned)
    except Exception as e:
        logger.warning("[autonomy] 清理/回收任务失败：%s: %s", type(e).__name__, e)


async def _latest_message_at(db: AsyncSession, room_id: int) -> datetime | None:
    res = await db.execute(
        select(func.max(ChatMessage.created_at)).where(ChatMessage.room_id == room_id, ChatMessage.deleted_at.is_(None))
    )
    return res.scalar_one_or_none()


async def _latest_user_message_at(db: AsyncSession, room_id: int) -> datetime | None:
    res = await db.execute(
        select(func.max(ChatMessage.created_at)).where(
            ChatMessage.room_id == room_id, ChatMessage.role == "user", ChatMessage.deleted_at.is_(None)
        )
    )
    return res.scalar_one_or_none()


async def _latest_proactive_at(db: AsyncSession, room_id: int) -> datetime | None:
    res = await db.execute(
        select(func.max(ChatMessage.created_at)).where(
            ChatMessage.room_id == room_id,
            ChatMessage.is_proactive == True,  # noqa: E712
            # 【BUG 修复 2026-10-03】只看「主动关怀」消息本身。委派答复（_reply_private）
            # 也带 is_proactive=True / proactive_type='delegation'，若不过滤会被当成
            # 「刚发过一条主动消息」，把离线/在线退避基准重置到当前时刻 → 后续主动被整体推迟。
            ChatMessage.proactive_type == "proactive_private",
            ChatMessage.deleted_at.is_(None),
        )
    )
    return res.scalar_one_or_none()


async def _plan_private_proactive(db: AsyncSession) -> None:
    """私聊主动：按「最后互动时刻 + 退避档位」推算 next_think_at 并排任务。"""
    now = utc_now()
    horizon = now + timedelta(hours=_PLAN_HORIZON_H)
    rooms = (
        await db.execute(
            select(ChatRoom).where(
                ChatRoom.type == "private",
                ChatRoom.character_id.isnot(None),
                # 软删角色时其房间 ai_enabled 已置 False：这里必须消费该开关，
                # 否则已删角色会继续主动私聊（烧用户 Key）。
                ChatRoom.ai_enabled == True,  # noqa: E712
            )
        )
    ).scalars().all()
    for room in rooms:
        pref = await get_or_create_user_pref(db, room.owner_id)
        if not pref.proactive_private:
            continue
        from app.websocket.manager import manager
        user_online = manager.is_user_online(room.owner_id)
        character = (await db.execute(select(Character).where(Character.id == room.character_id))).scalar_one_or_none()
        if character is None or not character.is_active:
            # 角色被软删（is_active=False）后不再主动打扰
            continue
        st = await get_or_create_character_state(db, character.id)
        last_user_msg = await _latest_user_message_at(db, room.id)
        if last_user_msg is None:
            # 从未聊过：不主动打扰
            continue

        # 已连续未回复达到上限 → 停止主动（在线/离线一致判断）。
        # 【BUG 修复 2026-10-03】离线分支此前不看 unanswered_strikes，于是被卡在上限的房间
        # 每个 tick 都会重新排一条 run_at 已过期（last_user_msg+5h）的任务 → 执行器每分钟跑一次
        # → 日志表被刷爆（3 天 1.2 万条「连续未回复」）。这里统一拦截。
        if st.unanswered_strikes >= _MAX_UNANSWERED:
            continue

        if not user_online:
            # 离线：按 5h→24h→72h 档位递进，走完 3 档后停摆（不再调用模型）
            if st.offline_strikes >= len(_OFFLINE_BACKOFF_STEPS_H):
                continue
            last_proactive = await _latest_proactive_at(db, room.id)
            if st.offline_strikes == 0:
                # 第一档：从「最后互动（用户发言 / 上次主动）中较晚者」起算 5h。
                # 【BUG 修复 2026-10-03】原写作 `last_proactive or last_user_msg`：只要历史上发过
                # 主动消息，就永远用那个更早的 last_proactive 作基准 → next_think 落在过去 →
                # 用户刚回完消息转身离线就被立刻打扰。
                base = max(last_user_msg, last_proactive) if last_proactive else last_user_msg
                step_h = _OFFLINE_BACKOFF_STEPS_H[0]
            else:
                # 已进入第 2/3 档：以「上次主动」为基准。
                # 兜底：若历史上从未真正发过主动消息（offline_strikes 是被旧 bug 空推上去的），
                # last_proactive 为 None 会让 base=None → 本房间永久不排任务而卡死。
                # 这里退回 last_user_msg，保证规划始终能推进。
                base = last_proactive or last_user_msg
                step_h = _OFFLINE_BACKOFF_STEPS_H[st.offline_strikes]
            if base is None:
                continue
            next_think = base + timedelta(hours=step_h)
            if next_think > horizon:
                continue
            # 已有「不晚于本次预期时刻」的任务在排队 → 跳过（否则每个 tick 都取消旧任务再新建，
            # 把 delay_tasks 刷爆）；若已排队任务更晚，则重排（schedule_task 会先取消旧的）。
            queued_at = await active_task_run_at(db, "proactive_private", f"private:{room.id}:{character.id}")
            if queued_at is not None and queued_at <= next_think:
                continue
            await schedule_task(
                db,
                kind="proactive_private",
                scope_key=f"private:{room.id}:{character.id}",
                run_at=next_think,
                payload={"room_id": room.id, "character_id": character.id},
            )
            continue

        # 用户在线：重置离线档位，走在线规划逻辑
        st.offline_strikes = 0
        last_proactive = await _latest_proactive_at(db, room.id)

        cooldown = st.private_cooldown_until
        if cooldown is not None and cooldown > now:
            next_think = cooldown
        elif last_proactive is None:
            next_think = last_user_msg + timedelta(hours=_FIRST_SILENCE_H)
        elif last_user_msg > last_proactive:
            # 用户已回复过上次主动消息：重置，从回复后 24h 再想
            st.unanswered_strikes = 0
            next_think = last_user_msg + timedelta(hours=_FIRST_SILENCE_H)
        else:
            # 上次主动消息未获回复：1h→6h→24h 逐级退避，超过 3 档停止
            if st.unanswered_strikes >= len(_BACKOFF_STEPS_H):
                continue
            step_h = _BACKOFF_STEPS_H[st.unanswered_strikes]
            next_think = last_proactive + timedelta(hours=step_h)

        if next_think is None or next_think > horizon:
            continue
        # 已有「不晚于本次预期时刻」的任务在排队 → 跳过（否则每个 tick 都「取消旧任务 + 新建」，
        # delay_tasks 表随 tick 无界增长、run_at 被反复改写）；已排队任务更晚则重排。
        queued_at = await active_task_run_at(db, "proactive_private", f"private:{room.id}:{character.id}")
        if queued_at is not None and queued_at <= next_think:
            continue
        await schedule_task(
            db,
            kind="proactive_private",
            scope_key=f"private:{room.id}:{character.id}",
            run_at=next_think,
            payload={"room_id": room.id, "character_id": character.id},
        )


async def _plan_group_director(db: AsyncSession) -> None:
    """群聊：群沉默超过阈值 + 导演未被暂停 + 无活跃话题 → 排一轮 group_director。"""
    now = utc_now()
    horizon = now + timedelta(hours=_PLAN_HORIZON_H)
    groups = (
        await db.execute(
            select(ChatRoom).where(ChatRoom.type == "group", ChatRoom.ai_enabled == True)  # noqa: E712
        )
    ).scalars().all()
    for room in groups:
        pref = await get_or_create_user_pref(db, room.owner_id)
        if not pref.group_self_chat:
            continue
        from app.websocket.manager import manager
        user_online = manager.is_user_online(room.owner_id)
        # 群内 AI 角色必须 >= 2 才能自己聊起来
        cnt = (
            await db.execute(
                select(func.count(RoomCharacter.id)).where(RoomCharacter.room_id == room.id)
            )
        ).scalar_one()
        if cnt < 2:
            continue
        director = await get_or_create_director_state(db, room.id)

        # paused 兜底（在线/离线共用）：paused 由「用户发言」置 True，正常由 AI 回复完成后的
        # on_ai_reply_done 复位；若那次回复失败/中断，paused 会永久为 True → 群永久不再自聊（P1）。
        # 群内长时间没有任何消息时视为已冷场，自动恢复。
        if director.paused:
            last_msg_at = await _latest_message_at(db, room.id)
            if last_msg_at is not None and (
                now - last_msg_at
            ).total_seconds() > max(settings.group_idle_restart_seconds * 5, 1800):
                logger.warning("[autonomy] 群 %s 导演 paused 残留超阈值，自动恢复", room.id)
                director.paused = False

        if not user_online:
            # 离线：按 5h→24h→72h 档位递进开话题，走完 3 档后停摆（不再调用模型）
            if director.offline_strikes >= len(_OFFLINE_BACKOFF_STEPS_H):
                continue
            if director.paused:
                continue
            if director.topic is not None:
                # 离线同样兜底：topic 残留且无活跃任务时清理，避免永久卡死
                active = await has_active_task(db, "group_director", f"group:{room.id}")
                if not active:
                    started = director.round_started_at
                    if started is not None and (now - started).total_seconds() > settings.world_tick_seconds * 2:
                        from app.services.director_service import _end_topic
                        _end_topic(director, offline=True)
                        continue  # 刚兜底结束，本轮不排新话题
                continue  # 话题进行中，导演自己排下一轮
            last_msg_at = await _latest_message_at(db, room.id) or room.created_at
            if director.offline_strikes == 0:
                step_h = _OFFLINE_BACKOFF_STEPS_H[0]
            else:
                step_h = _OFFLINE_BACKOFF_STEPS_H[director.offline_strikes]
            next_think = last_msg_at + timedelta(hours=step_h)
            if next_think > horizon:
                continue
            if await has_active_task(db, "group_director", f"group:{room.id}"):
                continue
            await schedule_task(
                db,
                kind="group_director",
                scope_key=f"group:{room.id}",
                run_at=next_think,
                payload={"room_id": room.id},
            )
            continue

        # 用户在线：重置离线档位，走在线规划逻辑
        director.offline_strikes = 0
        if director.paused:
            continue
        if director.topic is not None:
            # 话题进行中：正常由导演自己排下一轮（3~8s 后）。
            # 兜底清理：若 topic 非空但没有任何活跃任务（pending/running），
            # 说明导演任务「执行完却没排下一轮」或「进程崩溃恢复后 topic 残留」——
            # 此时群会永久卡死不再自聊。判断「话题已停滞超 2 个 world_tick 周期」后强制结束话题。
            active = await has_active_task(db, "group_director", f"group:{room.id}")
            if not active:
                started = director.round_started_at
                stale = (
                    started is not None
                    and (now - started).total_seconds() > settings.world_tick_seconds * 2
                )
                if stale:
                    logger.warning(
                        "[autonomy] 检测到群 %s 导演 topic 卡死（无活跃任务且停滞超阈值），已兜底清理",
                        room.id,
                    )
                    from app.services.director_service import _end_topic
                    _end_topic(director, offline=False)
            continue  # 话题进行中（或刚兜底清理），本轮不排新话题
        if director.topic_ended_at is not None and (
            now - director.topic_ended_at
        ).total_seconds() < settings.group_idle_restart_seconds:
            continue
        last_msg_at = await _latest_message_at(db, room.id) or room.created_at
        if (now - last_msg_at).total_seconds() <= settings.group_silence_seconds:
            continue
        if await has_active_task(db, "group_director", f"group:{room.id}"):
            continue
        await schedule_task(
            db,
            kind="group_director",
            scope_key=f"group:{room.id}",
            run_at=now,
            payload={"room_id": room.id},
        )
