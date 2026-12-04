import asyncio
import json
import re
from datetime import datetime, timezone
from itertools import count

from fastapi import WebSocket, WebSocketDisconnect, Query

from app.database import async_session
from app.models.message import ChatMessage
from app.services.chat_service import (
    ChatService,
    _persist_lock,
    _spawn_background,
    _worth_extracting_memory,
)
from app.services.deepseek_client import DeepSeekClient
from app.services.room_service import RoomService
from app.utils.logger import get_logger
from app.utils.security import decode_token
from app.utils.time import utc_iso
from app.websocket.manager import manager

logger = get_logger("chat_ws")


def _sort_ts(server_ts: int) -> datetime:
    """epoch 毫秒 → naive UTC datetime，与落库口径（naive UTC）完全一致。"""
    return datetime.utcfromtimestamp(server_ts / 1000.0)


async def _persist_user_now(
    room_id: int,
    user_id: int,
    text: str,
    image_url: str | None,
    sender_name: str | None,
    turn_id: str | None,
    server_ts: int,
    msg_type: str = "text",
    audio_url: str | None = None,
    duration: float | None = None,
) -> int | None:
    """收到用户消息立即落库并广播正式回执（带数据库 id）。

    修复「刚发的消息不能撤回」：此前 user 消息要等 AI 回复完成后才随轮次一起落库，
    期间所有端的本地消息都没有 id，撤回/删除/多选/转发全部不可用（刷新后从历史接口
    拿到 id 才恢复）。现在收到消息即落库，id 毫秒级到位。

    语音消息：msg_type="voice"，audio_url 为音频相对路径，content 存转录文字，
    使 prompt 组装 / 记忆提取 / 历史展示直接读 content，零改动。

    返回落库的消息 id（供后续流水线记录来源血缘）。"""
    if text:
        content = text
    elif image_url:
        content = "（图片）"
    elif audio_url:
        content = "（语音）"
    else:
        content = ""
    try:
        async with _persist_lock:
            async with async_session() as db:
                msg = ChatMessage(
                    room_id=room_id, sender_id=user_id, role="user",
                    content=content, image_url=image_url, sender_name=sender_name,
                    msg_type=msg_type, audio_url=audio_url, duration=duration,
                    created_at=_sort_ts(server_ts),
                )
                db.add(msg)
                await db.commit()
                await db.refresh(msg)
                msg_id, created = msg.id, utc_iso(msg.created_at)
        await manager.broadcast_to_room(room_id, {
            "type": "message_created",
            "role": "user",
            "room_id": room_id,
            "id": msg_id,
            "content": content,
            "image_url": image_url,
            "msg_type": msg_type,
            "audio_url": audio_url,
            "duration": duration,
            "sender_id": user_id,
            "sender_name": sender_name,
            "turn_id": turn_id,
            "created_at": created,
        })
        return msg_id
    except Exception as e:
        logger.warning("用户消息即时落库失败：%s: %s", type(e).__name__, e)
        return None


async def _persist_assistant_reply(
    room_id: int,
    user_id: int,
    full_reply: str,
    turn_id: str | None,
    server_ts: int,
    speaker_name: str | None,
    user_input: str,
    speaker_character_id: int | None = None,
    user_msg_id: int | None = None,
    sender_name: str | None = None,
    usage: dict | None = None,
) -> int | None:
    """AI 回复完成后落库 assistant 消息并广播回执，随后触发故事/记忆流水线。

    created_at 与同轮 user 消息保持一致（同 server_ts），撤回接口按
    「同 created_at + id 更大 + 非主动」配对本轮回复的逻辑不受影响。

    speaker_character_id：群聊发言角色 id，落库记录到 character_id（替代冗余存名字），
    改名后历史消息按此反查新名。user_msg_id：同轮 user 消息 id，供流水线记录来源血缘。

    返回落库的 assistant 消息 id（语音轮次据此做 TTS 回填）；失败返回 None。

    关键：广播回执（message_created）必须在落库 commit 成功后立即、无条件发出，
    绝不能因后续故事/记忆流水线的 spawn 或异常被跳过——否则前端永远拿不到 id，
    导致 AI 消息无法删除/撤回。落库只用一个独立 session，不与任何全局锁嵌套。"""
    msg_id = None
    created = None
    # token 记账：把本轮流式回复的 usage 写入消息 meta（键名 usage，与 ai_proactive_logs 口径一致）。
    # 若 meta 已有其它键则合并，不覆盖。usage 为空时不写 meta，保持与旧行为一致。
    meta = {"usage": usage} if usage else None
    try:
        async with async_session() as db:
            msg = ChatMessage(
                room_id=room_id, sender_id=user_id, role="assistant",
                content=full_reply, sender_name=speaker_name,
                character_id=speaker_character_id,
                created_at=_sort_ts(server_ts),
                meta=meta,
            )
            db.add(msg)
            await db.commit()
            await db.refresh(msg)
            msg_id, created = msg.id, utc_iso(msg.created_at)
    except Exception as e:
        logger.warning("AI 回复落库失败：%s: %s", type(e).__name__, e)

    # 落库成功才广播正式回执（带 id）。这是前端拿 id 的唯一途径，必须保证发出。
    if msg_id is not None:
        await manager.broadcast_to_room(room_id, {
            "type": "message_created",
            "role": "assistant",
            "room_id": room_id,
            "id": msg_id,
            "content": full_reply,
            "image_url": None,
            "msg_type": "text",
            "audio_url": None,
            "duration": None,
            "sender_id": None,
            "sender_name": speaker_name,
            "character_id": speaker_character_id,
            "turn_id": turn_id,
            "created_at": created,
        })

    # 故事/记忆流水线：落库成功后再后台触发。
    # 关键：这些后台任务要用「自己生命周期内的独立 session」，绝不能用这里临时打开的
    # session 去 spawn（否则 async with 退出后 session 已关闭，后台任务再访问 self.db 会
    # 触发 ResourceClosedError / 连接泄漏 / readexactly 冲突）。用自建 session 的闭包调度。
    # 落库失败时不触发（避免基于未落库内容生成派生数据）。
    if msg_id is not None:
        async def _spawn_pipeline() -> None:
            try:
                async with async_session() as _db:
                    _svc = ChatService(_db)
                    # 一次解析用户 Key，四个下游（记忆/故事/摘要/长期记忆）共享，
                    # 避免各自 resolve_client 做重复的 DB 查询 + AES 解密。
                    client = await _svc._client_for_room(room_id)
                    room_row = await _svc._get_room(room_id)
                    # 私聊：提取「用户亲口说的事实」。
                    # 【修复 2026-10-03】群聊**不再**走这一支：群聊下方已有更强的
                    # _extract_group_event（输入含用户发言+AI 发言，且不受信号词预筛限制）。
                    # 原先两者都会跑 → 同一轮花两次 LLM、产出两套措辞不同的事实写进同一批
                    # RoleMemory（近似去重阈值 0.72 未必命中，于是同一件事存两份）。
                    if _worth_extracting_memory(user_input) and not (room_row and room_row.type == "group"):
                        await _svc._extract_memory(room_id, user_input, full_reply, source_id=user_msg_id, deepseek=client)
                    # 群聊：把「本轮整段对话」（用户发言 + AI 发言）提取成群内事件，写入群内角色 RoleMemory。
                    # 关键：这一支**不再受 _worth_extracting_memory 预筛限制**——旧实现里
                    # 用户只是寒暄/不满足信号词时，整轮群聊事件都不落库，这正是"私聊只记得一部分"的主因。
                    if room_row and room_row.type == "group" and full_reply:
                        await _svc._extract_group_event(
                            room_id, speaker_name, full_reply,
                            source_id=user_msg_id, deepseek=client,
                            user_input=user_input, user_name=sender_name,
                            speaker_character_id=speaker_character_id,
                        )
                    await _svc._story_pipeline(room_id, user_input, source_message_id=user_msg_id, client=client)
                    # 用户明确取消约定（「九点别叫了」）→ 先撤销该房间待兑现的 time_promise，
                    # 否则已排期的约定独立于所有评分/退避体系照发，第二天照样叫（2026-10-09 实测踩过）。
                    from app.services.promise_service import maybe_cancel_promise
                    await maybe_cancel_promise(_db, room_id=room_id, user_input=user_input)
                    # 时间约定提取（私聊 + 群聊）：AI 回复里和用户约定了未来具体时间（如「明天七点我叫你」）
                    # → 排期 delay_tasks(kind=time_promise)，到点由调度器主动兑现承诺。
                    # 归属角色：群聊用本轮发言的 speaker_character_id，私聊回退房间绑定角色
                    # （promise_service 内部按群成员校验，拿不准就放弃，不猜第一个成员）。
                    # 内部有正则预筛 + 幂等 + 每日上限，异常静默，不影响其他流水线。
                    from app.services.promise_service import maybe_extract_promise
                    await maybe_extract_promise(
                        _db, room_id=room_id, user_id=user_id,
                        ai_reply=full_reply, source_id=user_msg_id, deepseek=client,
                        character_id=speaker_character_id,
                    )
                    # 分层记忆：滚动总结（无上下文限制）+ 递归浓缩成长期记忆
                    from app.services.layered_memory import maybe_summarize, maybe_consolidate
                    await maybe_summarize(_db, room_id, client=client)
                    if room_row and room_row.character_id:
                        # 私聊房：直接按房间绑定的角色浓缩
                        await maybe_consolidate(_db, room_row.character_id, client=client)
                    elif room_row and room_row.type == "group":
                        # 群聊房 character_id 为 NULL：对群内每个角色分别浓缩，让群摘要也能进长期记忆。
                        # maybe_consolidate 内部先做「摘要条数是否达阈值」判断，未达阈值不调模型，成本可控。
                        _group_chars = await RoomService(_db).get_room_characters(room_id)
                        for _c in _group_chars:
                            await maybe_consolidate(_db, _c.id, client=client)
            except Exception as e:
                logger.warning("AI 回复后流水线失败：%s: %s", type(e).__name__, e)

        # 记忆提取/故事评审都要调 LLM，走信号量限流（limited 默认 True），不阻塞收发循环
        _spawn_background(_spawn_pipeline())

    return msg_id

async def _tts_backfill(room_id: int, msg_id: int, text: str) -> None:
    """语音轮次：AI 文字回复落库后，后台合成语音并回填 assistant 消息的 audio_url。

    音色取房间绑定角色的 voice（群聊房无绑定角色 → 用默认晓晓）；
    合成前会剥离括号/星号旁白，只朗读对白。
    失败（无网络/依赖缺失）静默放弃——AI 文字回复照常可用，语音只是「锦上添花」，
    绝不能因 TTS 失败影响主聊天链路。"""
    try:
        from app.services.speech_service import synthesize
        from app.models.chat_room import ChatRoom
        from app.models.character import Character
        from sqlalchemy import select as _sel

        # 1) 取角色音色（单独一次会话，避免 TTS 网络调用期间长期占用连接）
        voice = None
        async with async_session() as db:
            room = (await db.execute(
                _sel(ChatRoom).where(ChatRoom.id == room_id)
            )).scalar_one_or_none()
            if room is not None and room.character_id:
                ch = (await db.execute(
                    _sel(Character).where(Character.id == room.character_id)
                )).scalar_one_or_none()
                voice = ch.voice if ch is not None else None

        # 2) 合成（voice 为空时用服务默认音色）
        audio_rel, dur = await synthesize(text, voice=voice) if voice else await synthesize(text)
        if not audio_rel:
            return

        async with async_session() as db:
            result = await db.execute(_sel(ChatMessage).where(ChatMessage.id == msg_id))
            msg = result.scalar_one_or_none()
            if msg is None:
                return
            msg.msg_type = "voice"
            msg.audio_url = audio_rel
            msg.duration = dur
            await db.commit()
        await manager.broadcast_to_room(room_id, {
            "type": "voice_ready",
            "room_id": room_id,
            "message_id": msg_id,
            "audio_url": audio_rel,
            "duration": dur,
        })
    except Exception as e:  # noqa: BLE001
        logger.warning("AI 语音回填失败：%s: %s", type(e).__name__, e)


async def chat_ws(websocket: WebSocket, token: str = Query(...), room_id: int = Query(...)):
    payload = decode_token(token)
    if not payload or payload.get("type") != "access":
        await websocket.close(code=4001, reason="认证失败")
        return

    try:
        user_id = int(payload["sub"])
    except (TypeError, ValueError, KeyError):
        # 缺 sub / 非数字：直接拒绝握手，不能继续（与 notify_ws 保持一致）
        await websocket.close(code=4001, reason="认证失败")
        return

    async with async_session() as db:
        room_svc = RoomService(db)
        if not await room_svc.is_member(room_id, user_id):
            await websocket.close(code=4003, reason="不是房间成员")
            return

        # 【修复 2026-10-03】token 有效期内被封禁的用户仍能连 WS（HTTP 侧 get_current_user 会拦，
        # WS 侧原先不查）→ 被封禁后还能继续聊天。这里补一次状态校验。
        from sqlalchemy import select as _select
        from app.models.user import User as _User
        _u = (await db.execute(_select(_User).where(_User.id == user_id))).scalar_one_or_none()
        if _u is None or _u.is_banned:
            await websocket.close(code=4001, reason="账号不可用")
            return

        # BYOK：优先使用用户自己的 API Key 调用 AI。
        # 用户未配置 Key 时，明确提示去设置，不静默回退平台 Key（费用由用户 Key 承担）。
        from app.services.api_key_service import ApiKeyService
        key_svc = ApiKeyService(db)
        deepseek, _ = await key_svc.get_client_for(user_id)

    if deepseek is None:
        await websocket.close(code=4002, reason="未配置 API Key")
        return

    await manager.connect(room_id, websocket)
    manager.user_online(user_id)  # 用户在线（供 AI 自主聊天判断）

    # 每轮一个全局递增序号：同秒内连发的多轮也有明确先后，
    # 前端排序副键使用它，保证所有端看到的顺序一致（根治同秒错位）
    turn_seq = count()

    try:
        while True:
            raw = await websocket.receive_text()
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                await manager.send_personal(websocket, {"type": "error", "content": "消息格式不正确"})
                continue

            text = data.get("message", "").strip()
            image_url = data.get("image_url") or None
            audio_url = data.get("audio_url") or None
            duration = data.get("duration") or None
            # 图片路径校验 + 归一化。
            # 【修复 2026-10-03】上一版误写成「路径必须含 `uploads/` 子串」，而上传接口
            # `/api/rooms/upload-image` 返回的 image_url 实际是 **`chat/xxxx.jpg`**（相对
            # uploads 目录的路径，不含 "uploads/"）→ 于是每张图片都被置空，
            # 「照片功能」整体失效（前端还能靠 `/uploads/`+image_url 显示，但 WS 里丢了图）。
            # 现在只做必要性校验：必须是相对路径、无穿越、无协议、长度不超列宽 255。
            if image_url is not None:
                if not isinstance(image_url, str):
                    image_url = None
                else:
                    _u = image_url.strip()
                    # 兼容历史/其它写法：剥掉可能带的 "/uploads/" 或前导 "/"
                    for _pfx in ("/uploads/", "uploads/", "/"):
                        if _u.startswith(_pfx):
                            _u = _u[len(_pfx):]
                    if (not _u or len(_u) > 255 or ".." in _u
                            or "://" in _u or _u.startswith("/")):
                        _u = None
                    image_url = _u
            # 音频路径校验 + 归一化（规则与图片一致）
            if audio_url is not None:
                if not isinstance(audio_url, str):
                    audio_url = None
                else:
                    _a = audio_url.strip()
                    for _pfx in ("/uploads/", "uploads/", "/"):
                        if _a.startswith(_pfx):
                            _a = _a[len(_pfx):]
                    if (not _a or len(_a) > 255 or ".." in _a
                            or "://" in _a or _a.startswith("/")):
                        _a = None
                    audio_url = _a
            # 时长归一化：必须是正数（秒）
            if duration is not None:
                try:
                    duration = float(duration)
                    if duration <= 0:
                        duration = None
                except (TypeError, ValueError):
                    duration = None
            turn_id = data.get("turn_id") or None
            # 每轮一个服务器时钟时间戳（epoch 毫秒），作为全端统一排序主键：
            # 与数据库 created_at 解析后的 epoch 数值直接可比，无时区/格式差异
            server_ts = int(datetime.now(timezone.utc).timestamp() * 1000)
            server_seq = next(turn_seq)
            if not text and not image_url and not audio_url:
                await manager.send_personal(websocket, {"type": "error", "content": "消息不能为空", "turn_id": turn_id, "server_ts": server_ts, "server_seq": server_seq})
                continue

            # ---- 语音消息：后端 STT 转文字（线程池，CPU 密集，避免阻塞事件循环）----
            # 前端录音不带 text，由后端识别；识别出的文字同时作为 content 落库，
            # 供 prompt 组装 / 记忆提取 / 「转文字」展示复用，无需重复识别。
            is_voice_turn = audio_url is not None
            if audio_url and not text:
                try:
                    from app.services.speech_service import transcribe
                    text = await asyncio.to_thread(transcribe, audio_url)
                except Exception as e:  # noqa: BLE001
                    logger.warning("语音识别调用异常：%s: %s", type(e).__name__, e)
                    text = ""
                if not text:
                    text = "（语音消息，未识别出文字）"
            msg_type = "voice" if audio_url else ("image" if image_url else "text")

            # ---- 合规：用户输入内容审核（敏感词 + 可选 AI 审核）----
            if text:
                async with async_session() as db:
                    from app.services.moderation_service import ModerationService
                    mod_svc = ModerationService(db)
                    # 违规审核：命中敏感词则拦截该条消息，不发送给 AI
                    check = await mod_svc.check_text(user_id, text, "input")
                    if check.blocked:
                        await manager.send_personal(websocket, {
                            "type": "moderation_blocked",
                            "content": "你的消息包含违规内容，已被拦截。请遵守相关法律法规和平台规范。",
                            "violation_type": check.violation_type,
                            "turn_id": turn_id, "server_ts": server_ts, "server_seq": server_seq,
                        })
                        continue

            # 发送者昵称（广播用；群聊消息上显示发言者名）
            sender_name = None
            async with async_session() as db:
                from sqlalchemy import select
                from app.models.user import User
                result = await db.execute(select(User).where(User.id == user_id))
                user = result.scalar_one_or_none()
                if user:
                    sender_name = user.nickname or user.username

            # Broadcast user message to room
            await manager.broadcast_to_room(room_id, {
                "type": "user_message",
                "room_id": room_id,
                "content": text,
                "image_url": image_url,
                "msg_type": msg_type,
                "audio_url": audio_url,
                "duration": duration,
                "sender_id": user_id,
                "sender_name": sender_name,
                "turn_id": turn_id,
                "server_ts": server_ts,
                "server_seq": server_seq,
            })

            # 用户消息即时落库 + 广播正式回执（带数据库 id）：
            # 撤回/删除/多选/转发不再需要等 AI 回复完成（修复刚发消息不能撤回）
            user_msg_id = await _persist_user_now(
                room_id, user_id, text, image_url, sender_name, turn_id, server_ts,
                msg_type=msg_type, audio_url=audio_url, duration=duration,
            )

            # 用户一发言：立即暂停该会话的 AI 自主聊天（私聊重置冷却 + 取消排队任务；群聊暂停导演）
            from app.services.autonomy import on_user_message
            _spawn_background(on_user_message(room_id, user_id, text), limited=False)

            # Stream AI response
            async with async_session() as db:
                chat_svc = ChatService(db)
                room_svc = RoomService(db)

                # 群聊：预取群内角色名单，用于识别模型输出的 [角色名] 前缀 / 回退默认发言者
                # name_to_id：角色名 → character_id，落库时记录归属角色（替代冗余存名字）
                group_names: list[str] = []
                name_to_id: dict[str, int] = {}
                room_obj = await room_svc.get_room(room_id)
                if room_obj and room_obj.type == "group":
                    for c in await room_svc.get_room_characters(room_id):
                        group_names.append(c.name)
                        name_to_id[c.name] = c.id

                try:
                    # exclude_msg_id：本轮用户消息上面已「即时落库」，历史查询会把它读进来，
                    # 若不去重会与末尾追加的 user_input 重复 → AI 收到两条一样的消息
                    msgs = await chat_svc.prepare_messages(
                        room_id, text, sender_name, image_url, exclude_msg_id=user_msg_id
                    )
                except Exception as e:  # noqa: BLE001
                    # 兜底：组装 Prompt 内部任何异常都不能让整个 WS 连接崩溃，
                    # 否则表现为「发消息后 AI 永远不回」且连接不自愈。
                    logger.exception("[chat_ws] 组装 Prompt 失败：%s: %s", type(e).__name__, e)
                    await manager.send_personal(websocket, {"type": "error", "content": "服务器处理异常，请重发一次", "turn_id": turn_id, "server_ts": server_ts, "server_seq": server_seq})
                    continue

            # 群聊多角色：模型以「[名字]」或「名字: / 名字： / @名字」开头标记发言者，
            # 流式剥离该前缀并识别是谁在说话。只认群成员名字，匹配不到就当普通正文放行，
            # 绝不把「小满: xxx」之类的文本留在气泡里。
            # 分隔符兼容：冒号（正常）、句点/句号（模型偶发「苏晚.内容」变体）。
            # 刻意不含逗号——「苏晚，你觉得呢？」更可能是称呼别人而非自我标记，不能剥。
            NAME_RE = re.compile(r"^(?:\[([^\]]+)\]|@([^\s:：@]+)|([^\s:：@.。]{1,8})\s*[:：.。])\s*")
            reply_parts: list[str] = []
            stripped_parts: list[str] = []
            prefix_pending = ""
            speaker_name: str | None = None

            def pick_name(m) -> str | None:
                for g in (m.group(1), m.group(2), m.group(3)):
                    if g is not None and g.strip():
                        return g.strip()
                return None

            def resolve_speaker(nm: str | None) -> str | None:
                """把模型自标的名字对到群成员：先精确匹配；匹配不上再宽松兜底——
                候选名(≥2字)与「恰好一个」成员名共享汉字时归到该成员
                （容错角色改名、模型带出别人人设里的名字，如实测模型把成员「苏晚」自标成了
                其角色人设里出现的「苏晚」）；0 个或多个命中即放弃，宁可名字漏进气泡也不安错人。"""
                if not nm:
                    return None
                if nm in group_names:
                    return nm
                if len(nm) < 2:
                    return None
                hits = [g for g in group_names if any(ch in g for ch in nm)]
                return hits[0] if len(hits) == 1 else None

            async def emit_token(content: str) -> None:
                stripped_parts.append(content)
                await manager.broadcast_to_room(room_id, {
                    "type": "token", "room_id": room_id, "content": content, "sender": "ai",
                    "turn_id": turn_id, "server_ts": server_ts, "server_seq": server_seq,
                })

            # 群导演复位（群聊才有效，内部对私聊直接 return；幂等 + 自带异常兜底）。
            # 必须**在所有收尾路径**都调用：用户发言会把 director.paused 置 True，
            # 若这一轮以失败收场却不复位，该群此后再也不会触发自聊（永久静默）。
            from app.services.autonomy import on_ai_reply_done

            stream_failed = False
            try:
                # 主聊天基础预算 4096（2026-10-05 由 2048 上调）：
                # 推理模型会先输出 reasoning_content 并**计入** max_tokens，思考长的时候会把预算吃光
                # → `finish_reason=length` + 正文 0 字（线上真实案例：completion_tokens=2048，
                # 其中 reasoning_tokens=2048、正文一个字都没有）。
                # max_tokens 只是上限不是计费额，正常回复仍只花 200 左右，只有「思考特别长」那一次才会多花；
                # 而上调能直接让这类回复一次成功，比「失败后翻倍重试」更省。
                # deepseek.stream 内还有一层兜底（正文为空时再放大预算重试一次）。
                async for token_text in deepseek.stream(msgs, max_tokens=4096):
                    reply_parts.append(token_text)
                    if not group_names:
                        await emit_token(token_text)
                        continue
                    if speaker_name is not None:
                        if prefix_pending:
                            await emit_token(prefix_pending)
                            prefix_pending = ""
                        await emit_token(token_text)
                        continue
                    # 还没识别发言者：缓存前缀，直到能判定是不是「名字」开头。
                    # 兼容 [名字]、名字:、名字：、@名字 四种格式；只认群成员，匹配不到就当普通正文。
                    prefix_pending += token_text
                    s = prefix_pending.strip()
                    m = NAME_RE.match(s)
                    if m:
                        nm = resolve_speaker(pick_name(m))
                        if nm:
                            speaker_name = nm
                            prefix_pending = ""
                            rest = s[m.end():]
                            if rest:
                                await emit_token(rest)
                        else:
                            # 名字格式但解析不到群成员：当普通正文原样放行
                            prefix_pending = ""
                            await emit_token(s)
                        continue
                    # 名字/冒号还没输完：继续缓存，上限 24 字符防死等
                    if len(s) > 24:
                        prefix_pending = ""
                        await emit_token(s)
                        continue
            except Exception as e:
                stream_failed = True
                logger.warning("[chat_ws] AI 流式回复失败：%s: %s", type(e).__name__, e)
                # BYOK：把流式失败按错误码分类（余额不足/Key 失效/限流/网络），
                # 让前端能明确提示用户，而非笼统的「网络好像不太好」。
                from app.services.api_key_service import _error_code
                err_code, err_msg = _error_code(e)
                await manager.broadcast_to_room(room_id, {
                    "type": "error",
                    "room_id": room_id,
                    "content": err_msg,
                    "error_code": err_code,
                    "turn_id": turn_id, "server_ts": server_ts, "server_seq": server_seq,
                })

            if stream_failed:
                # 流式失败（Key 失效/余额不足/限流/网络）：不伪造回复、不落库、不发 done，
                # 避免把一条不存在的 AI 消息写进历史（前面已广播具体 error 给前端）。
                _spawn_background(on_ai_reply_done(room_id), limited=False)
                continue

            # 主聊天 token 记账：stream() 已把最后一次响应的 usage 存到客户端实例上，这里取出，
            # 随 assistant 消息落库到 meta.usage（原实现下主聊天 usage 从未被记录，无法观测成本）。
            stream_usage = getattr(deepseek, "last_usage", None) or {}

            # 收尾：流式结束时 prefix_pending 里若有未判定内容，也解析并落库
            if prefix_pending:
                s = prefix_pending.strip()
                if speaker_name is None:
                    m = NAME_RE.match(s)
                    if m:
                        nm = resolve_speaker(pick_name(m))
                        if nm:
                            speaker_name = nm
                            s = s[m.end():].strip()
                if s:
                    await emit_token(s)
                prefix_pending = ""

            # 正文为空：**绝不伪造**一条 AI 消息。
            # 旧实现会在这里塞一句「嗯…没听清，再说一遍好吗？(歪头)」当兜底，而且**照样落库**
            # （进聊天历史、进 LLM 上下文，还会喂给记忆/故事流水线、被 TTS 合成）。
            # 线上真实案例：用户发「进店点了碗馄饨」，推理模型把 2048 的预算全用在思考上
            # （completion_tokens=reasoning_tokens=2048、正文 0 字），于是历史里多出一条假的 AI 消息。
            # deepseek.stream 现在已对「思考吃光预算 → 空正文」放大预算重试过一次，
            # 走到这里说明重试后仍为空 → 按可恢复错误提示用户重发，**不落库、不跑流水线**。
            if not stripped_parts:
                logger.warning(
                    "[chat_ws] AI 正文为空（重试后仍为空），不落库 room=%s turn=%s usage=%s retry=%s",
                    room_id, turn_id, stream_usage, getattr(deepseek, "last_retry_info", None),
                )
                await manager.broadcast_to_room(room_id, {
                    "type": "error",
                    "room_id": room_id,
                    "content": "嗯…没听清，再说一遍好吗？(歪头)",
                    "error_code": "EMPTY_REPLY",
                    "turn_id": turn_id, "server_ts": server_ts, "server_seq": server_seq,
                })
                _spawn_background(on_ai_reply_done(room_id), limited=False)
                continue

            full_reply = "".join(stripped_parts)

            # ---- 合规：AI 输出内容审核（敏感词过滤）----
            output_blocked = False
            if full_reply:
                async with async_session() as db:
                    from app.services.moderation_service import ModerationService
                    mod_svc = ModerationService(db)
                    out_check = await mod_svc.check_text(user_id, full_reply, "output")
                    if out_check.blocked:
                        output_blocked = True
                        full_reply = "（本条回复因内容合规原因未展示，请换个话题聊）"

            await manager.broadcast_to_room(room_id, {"type": "done", "room_id": room_id, "turn_id": turn_id, "server_ts": server_ts, "server_seq": server_seq, "sender_name": speaker_name})

            # AI 回复完成：恢复群导演（重置话题，让新话题从「沉默 60s」重新触发）
            _spawn_background(on_ai_reply_done(room_id), limited=False)

            # AI 回复落库：落库 + 广播回执很快（<100ms），直接 await 以便拿到 assistant 消息 id，
            # 语音轮次据此做 TTS 回填。记忆/故事等重流水线仍在 _persist_assistant_reply 内部 spawn。
            # 群聊：根据识别的 speaker_name 反查 character_id，落库记录归属角色（改名后历史显示新名）。
            speaker_character_id = name_to_id.get(speaker_name) if (speaker_name and name_to_id) else None
            ai_msg_id = await _persist_assistant_reply(room_id, user_id, full_reply, turn_id, server_ts, speaker_name, text, speaker_character_id, user_msg_id, sender_name, stream_usage)

            # 语音轮次：AI 文字回复落库后，后台合成语音回填（edge-tts 网络耗时，不阻塞收发循环）。
            # 失败静默降级——文字回复照常，语音只是锦上添花。
            if is_voice_turn and ai_msg_id and full_reply:
                _spawn_background(_tts_backfill(room_id, ai_msg_id, full_reply), limited=False)

    except WebSocketDisconnect:
        pass
    except Exception as e:  # noqa: BLE001
        # 最后防线：任何未预期异常都不应让 WS 静默断开（用户表现为「AI 卡住」）
        logger.exception("[chat_ws] 接收循环异常：%s: %s", type(e).__name__, e)
        try:
            await manager.send_personal(websocket, {"type": "error", "content": "服务器处理异常，请重发一次"})
        except Exception:
            pass
    finally:
        manager.user_offline(user_id)
        manager.disconnect(room_id, websocket)


async def notify_ws(websocket: WebSocket, token: str = Query(...)):
    """用户级全局通知通道：跨房间接收 AI 主动消息等提醒（微信式）。

    与 /ws/chat 不同，本连接不绑定房间，登录后建立一条即可，
    用于在用户浏览其他页面 / 其他房间时仍能收到「TA 主动发来消息」的提醒。
    """
    payload = decode_token(token)
    if not payload or payload.get("type") != "access":
        await websocket.close(code=4001, reason="认证失败")
        return
    try:
        user_id = int(payload["sub"])
    except (TypeError, ValueError):
        await websocket.close(code=4001, reason="认证失败")
        return

    await manager.connect_user(user_id, websocket)
    try:
        while True:
            # 仅保持连接存活；客户端发送的内容（可作心跳）忽略
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        manager.disconnect_user(user_id, websocket)
