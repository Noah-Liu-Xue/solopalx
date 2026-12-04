"""分层记忆（无上下文限制）。

像人脑一样对历史分层总结，而不是每次读全量聊天记录：
- 近期层：最近 N 条原始消息直接进 prompt（由 chat_service 的 HISTORY_LIMIT 控制）。
- 中期层：较早消息按时间窗口滚动总结成段落摘要（MemorySummary）。
- 长期层：中期摘要再浓缩成用户/角色级长期记忆（LongTermMemory），按话题检索。

触发机制：房间消息 id 超过「已总结窗口」阈值时，从最旧未总结消息开始滚动浓缩。
递归浓缩：中期摘要条数超过阈值时，再浓缩成长期记忆，避免无限膨胀。
**可见性分层（2026-10-05）**：私聊房摘要 → visibility='private' 的长期记忆（只在私聊注入）；
群房摘要 → visibility='public' 的长期记忆（群聊也注入）。群摘要的浓缩以「群」为单位推进，
同群其余角色直接继承结论，不再各花一次 LLM。

硬约束：只写 summary/long_term 派生表，绝不修改原始消息；来源消息删除时标记失效或重建。
"""
import json
import time
from datetime import datetime, timezone

from sqlalchemy import select, func

from app.models.chat_room import ChatRoom
from app.models.character import Character
from app.models.long_term_memory import LongTermMemory
from app.models.memory_summary import MemorySummary
from app.models.message import ChatMessage
from app.services.deepseek_client import DeepSeekClient
from app.utils.logger import get_logger

logger = get_logger("layered_memory")

# 长期浓缩的「重复尝试」防抖：key=(character_id, 批首摘要id, 批尾摘要id) → 上次尝试的 monotonic 时间。
# 同一批摘要若尝试后仍未推进游标，1 小时内不再重试，避免每个 world_tick 重复调用 LLM。
# 注意：不要加 `dict[tuple[...], float]` 注解——Cython 会把数值值类型的字典当类型化容器（见 cross_session 里的说明）。
_consolidate_attempts = {}

# 正在生成摘要的房间集合（并发去重）：见 maybe_summarize 的说明。
_summarize_inflight: set[int] = set()

# 中期摘要：每个窗口最多浓缩多少条消息
SUMMARY_WINDOW = 30
# 触发阈值：本房间「未总结的消息条数」达到该值才触发一次滚动总结
# 从 30 降到 12：群聊→私聊记忆互通依赖中期摘要，30 条门槛太高，
# 群聊常常聊十几句就切私聊，导致私聊时根本没有群摘要可读。
# 注意：必须是「房间内条数」而不是「全局 id 差」——chat_messages.id 是全库自增的。
SUMMARY_STEP = 12
# 递归浓缩：中期摘要条数超过此值时，浓缩成长期记忆
LONG_TERM_TRIGGER = 10
# 长期记忆每批最多浓缩的中期摘要条数
LONG_TERM_BATCH = 10

# 「整窗都是图片」时写入的占位摘要文本（见 _maybe_summarize_impl）。
# 【2026-10-05】它只是为了推进 window_end_id 游标、防止滚动摘要被整窗图片卡死，
# **本身不含任何信息**。所以：① 不计入 LONG_TERM_TRIGGER（否则纯图片段会白占长期浓缩的额度）；
# ② 不注入 prompt（否则【近期回顾】/【往事回顾】里会冒出一句「这段时间只有图片消息」的噪音）。
# 统一用这个常量，写入端与各过滤点口径一致。
IMAGE_ONLY_SUMMARY = "（这段时间只有图片消息）"


async def _room(db, room_id: int) -> ChatRoom | None:
    return (await db.execute(select(ChatRoom).where(ChatRoom.id == room_id))).scalar_one_or_none()


async def _room_character_id(db, room_id: int) -> int | None:
    room = await _room(db, room_id)
    return room.character_id if room else None


async def _source_type(db, room_id: int) -> str:
    room = await _room(db, room_id)
    return room.type if room else "private"


async def maybe_summarize(db, room_id: int, client: DeepSeekClient | None = None) -> None:
    """房间消息数超过阈值时，从最旧未总结消息开始滚动总结成中期摘要（并发安全入口）。

    【修复 2026-10-03】本函数会被多条路径并发调用：AI 回复后的流水线、群导演的摘要回流
    （spawn_group_backflow）、world_tick 兜底。而「读游标 → 取一批 → 写摘要 → 推进游标」
    不是原子操作——并发时两条路径会读到同一个 last_sum，各自总结出**覆盖区间互相重叠的
    两条摘要**，同一段对话被重复注入 prompt（白花 token，且摘要顺序错乱）。
    这里用最轻量的「在跑即跳过」：本轮让位，下次流水线再补（摘要是滚动累积的，跳过不丢内容）。
    """
    if room_id in _summarize_inflight:
        return
    _summarize_inflight.add(room_id)
    try:
        await _maybe_summarize_impl(db, room_id, client=client)
    finally:
        _summarize_inflight.discard(room_id)


async def _maybe_summarize_impl(db, room_id: int, client: DeepSeekClient | None = None) -> None:
    """房间消息数超过阈值时，从最旧未总结消息开始滚动总结成中期摘要。

    触发器修复：旧实现用「本房间最大消息 id - 已总结到的最新 id」和 SUMMARY_STEP 比较，
    但 chat_messages.id 是**全库自增**，不是房间内计数。后果是
    (a) 新房间第一条消息的 id 通常已远大于 12（如全库已有 5000 条 → id=5001），
        于是 1 条消息就触发一次 LLM 摘要（垃圾摘要、白花 token）；
    (b) 别的房间/别的用户在刷消息同样推高 id，本房间只聊两句又触发一次，成本失控。
    现改为**按本房间未总结的消息条数**判断，语义与注释一致。
    """
    try:
        last_sum = (await db.execute(
            select(func.max(MemorySummary.window_end_id)).where(MemorySummary.room_id == room_id)
        )).scalar()
        last_sum = int(last_sum) if last_sum else 0

        conds_count = [
            ChatMessage.room_id == room_id,
            ChatMessage.deleted_at.is_(None),
            ChatMessage.content != "（图片）",
        ]
        if last_sum:
            conds_count.append(ChatMessage.id > last_sum)
        pending_count = int(
            (await db.execute(select(func.count(ChatMessage.id)).where(*conds_count))).scalar() or 0
        )
        if pending_count < SUMMARY_STEP:
            return

        # 取「已总结窗口之后」的最旧一批消息。
        # 排除纯图片占位消息：图片不进文本摘要；否则若一个窗口恰好全是图片，
        # lines 会为空导致下方提前 return、window_end_id（last_sum）永不推进，
        # 滚动摘要被这批图片永久卡死，后续文字消息也永远无法被总结。
        conds = [ChatMessage.room_id == room_id, ChatMessage.deleted_at.is_(None)]
        if last_sum:
            conds.append(ChatMessage.id > last_sum)
        rows = (
            await db.execute(
                select(ChatMessage).where(*conds)
                .order_by(ChatMessage.id.asc()).limit(SUMMARY_WINDOW)
            )
        ).scalars().all()
        if not rows:
            return

        lines = []
        last_id = last_sum
        for m in rows:
            last_id = m.id
            if not m.content or m.content == "（图片）":
                continue
            who = m.sender_name or ("用户" if m.role == "user" else "AI")
            lines.append(f"{who}：{m.content}")
        if not lines:
            # 整窗都是图片：仍要推进窗口游标，否则永远卡死在这里
            db.add(MemorySummary(
                room_id=room_id,
                character_id=(await _room_character_id(db, room_id)),
                content=IMAGE_ONLY_SUMMARY,
                source_type=(await _source_type(db, room_id)),
                window_start_id=rows[0].id,
                window_end_id=last_id,
                window_start_at=rows[0].created_at,
                window_end_at=rows[-1].created_at,
                msg_count=len(rows),
            ))
            await db.commit()
            return

        room = await _room(db, room_id)
        source_type = room.type if room else "private"
        character_id = room.character_id if room else None
        from app.services.api_key_service import resolve_room_client
        cli = client or await resolve_room_client(db, room_id)
        if cli is None:
            return
        msgs = [
            {"role": "system", "content": "你是记忆摘要记录员，只复述这段聊天发生了什么，不多想不多解释。"},
            {"role": "user", "content": "把这段对话概括成 2~3 句要点（保留人物、事件、约定、情绪）：\n" + "\n".join(lines)},
        ]
        try:
            text = await cli.call(msgs, max_tokens=800, temperature=0.4, effort="low")  # effort=low：摘要复述类任务
        except Exception as e:
            logger.warning("[layered_memory] 摘要调用失败：%s: %s", type(e).__name__, e)
            text = "；".join(lines[-3:])
        text = (text or "").strip()
        if not text or text in ("无", "。"):
            text = "；".join(lines[-3:])

        db.add(MemorySummary(
            room_id=room_id,
            character_id=character_id,
            content=text[:500],
            source_type=source_type,
            window_start_id=rows[0].id,
            window_end_id=rows[-1].id,
            window_start_at=rows[0].created_at,
            window_end_at=rows[-1].created_at,
            msg_count=len(rows),
        ))
        await db.commit()
    except Exception as e:
        logger.warning("[layered_memory] maybe_summarize(%s) 失败：%s: %s", room_id, type(e).__name__, e)


async def _client_for_character(
    db, character_id: int, client: DeepSeekClient | None
) -> DeepSeekClient | None:
    """解析该角色归属用户的 BYOK 客户端；未配 Key 返回 None（调用方直接放弃本轮）。

    绝不兜底平台 Key —— 后台浓缩任务一律用用户自己的 Key。
    """
    if client is not None:
        return client
    from app.services.api_key_service import resolve_client

    owner_id = (
        await db.execute(select(Character.owner_id).where(Character.id == character_id))
    ).scalar_one_or_none()
    return await resolve_client(db, owner_id)


async def maybe_consolidate(db, character_id: int, client: DeepSeekClient | None = None) -> None:
    """递归浓缩：把该角色的中期摘要浓缩成长期记忆（分层记忆的「长期层」）。

    【2026-10-05 重构】按**可见性**拆成两条独立链路：
    - private：该角色的私聊房摘要 → visibility='private' 的长期记忆（只在私聊注入）；
    - public ：该角色所在**群**的摘要 → visibility='public' 的长期记忆（群聊也注入）。

    为什么要拆：不拆的话两类摘要混在同一批里浓缩，产出的长期记忆无法判断
    「该不该出现在群聊 prompt 里」，只能整体注入——私聊内容就串台到群里了。
    拆开后群聊只读 public，私聊读全部，拟真隔离才成立。

    群摘要的跨角色去重（省钱要点）：群摘要的 character_id 恒为 NULL，原先群内**每个**
    角色都会把同一段群历史各浓缩一次（5 个角色 = 5 次 LLM + 5 份高度重复的长期记忆）。
    现在以「群」为单位推进：已浓缩到哪由该群**所有角色**共同决定，
    同群其他角色已产出的条目直接复制给本角色（纯 DB，零 LLM）。
    """
    try:
        await _consolidate_private(db, character_id, client)
        await _consolidate_groups(db, character_id, client)
    except Exception as e:
        logger.warning(
            "[layered_memory] maybe_consolidate(%s) 失败：%s: %s", character_id, type(e).__name__, e
        )


async def _consolidate_private(db, character_id: int, client: DeepSeekClient | None = None) -> None:
    """私聊链路：该角色私聊房的滚动摘要 → visibility='private' 的长期记忆。"""
    sums = list(
        (
            await db.execute(
                select(MemorySummary).where(
                    MemorySummary.character_id == character_id,
                    MemorySummary.invalidated == False,  # noqa: E712
                    # 群摘要的 character_id 恒为 NULL，这个条件其实是冗余的双保险：
                    # 万一将来有别的写入路径给群摘要填了 character_id，也不会污染私聊链路。
                    MemorySummary.source_type != "group",
                    # 纯图片占位摘要不含信息，不占长期浓缩的额度（见 IMAGE_ONLY_SUMMARY）
                    MemorySummary.content != IMAGE_ONLY_SUMMARY,
                ).order_by(MemorySummary.window_end_id.asc())
            )
        ).scalars().all()
    )
    if len(sums) < LONG_TERM_TRIGGER:
        return

    existing_ids: set[int] = set()
    ltm_rows = (
        await db.execute(
            select(LongTermMemory.source_summary_ids).where(
                LongTermMemory.character_id == character_id,
                LongTermMemory.visibility == "private",
            )
        )
    ).scalars().all()
    for r in ltm_rows:
        if r:
            try:
                existing_ids.update(json.loads(r))
            except (json.JSONDecodeError, TypeError):
                pass

    batch = [
        s for s in sorted(sums, key=lambda s: s.window_end_id or 0) if s.id not in existing_ids
    ][:LONG_TERM_BATCH]
    if not batch:
        return
    await _write_long_term_batch(
        db, character_id, batch, visibility="private", room_id=batch[0].room_id, client=client
    )


async def _copy_group_long_term(db, character_id: int, group_room_id: int) -> int:
    """把同群**其他角色**已产出的 public 长期记忆复制给本角色（零 LLM 调用）。

    群摘要同一段历史只需要被浓缩一次；其余角色直接继承结论即可——他们本来就都记得
    同一件事（群内公开），没必要各花一次 LLM。返回复制条数。
    """
    rows = list(
        (
            await db.execute(
                select(LongTermMemory).where(
                    LongTermMemory.room_id == group_room_id,
                    LongTermMemory.visibility == "public",
                ).order_by(LongTermMemory.id.asc())
            )
        ).scalars().all()
    )
    if not rows:
        return 0

    from app.services.cross_session import _norm_memory_text as _nm

    mine: set[str] = set()
    for r in rows:
        if r.character_id == character_id:
            mine.add(_nm(r.content or ""))

    copied = 0
    for r in rows:
        if r.character_id == character_id:
            continue
        n = _nm(r.content or "")
        if not n or n in mine:
            continue
        mine.add(n)
        db.add(LongTermMemory(
            character_id=character_id,
            room_id=group_room_id,
            mem_type=r.mem_type,
            content=r.content,
            importance=r.importance,
            visibility="public",
            source_summary_ids=r.source_summary_ids,
            event_time=r.event_time,
        ))
        copied += 1
    if copied:
        await db.commit()
        logger.info(
            "[layered_memory] 角色 %s 继承群 %s 的公开长期记忆 %s 条（省 %s 次 LLM）",
            character_id, group_room_id, copied, copied,
        )
    return copied


async def _consolidate_groups(db, character_id: int, client: DeepSeekClient | None = None) -> None:
    """群聊链路：该角色所在各群的滚动摘要 → visibility='public' 的长期记忆。"""
    from app.models.room_character import RoomCharacter

    group_room_ids = list(
        (
            await db.execute(
                select(RoomCharacter.room_id).where(RoomCharacter.character_id == character_id)
                .order_by(RoomCharacter.id.desc()).limit(20)
            )
        ).scalars().all()
    )
    if not group_room_ids:
        return

    for gid in group_room_ids:
        sums = list(
            (
                await db.execute(
                    select(MemorySummary).where(
                        MemorySummary.room_id == gid,
                        MemorySummary.invalidated == False,  # noqa: E712
                        # 纯图片占位摘要不含信息，不占长期浓缩的额度（见 IMAGE_ONLY_SUMMARY）
                        MemorySummary.content != IMAGE_ONLY_SUMMARY,
                    ).order_by(MemorySummary.window_end_id.asc())
                )
            ).scalars().all()
        )
        if not sums:
            continue

        # 1) 先继承同群其他角色已经浓缩出的结论（纯 DB）
        await _copy_group_long_term(db, character_id, gid)

        if len(sums) < LONG_TERM_TRIGGER:
            continue

        # 2) 已浓缩到哪：由**该群所有角色**共同推进，避免 N 个角色把同一批各浓缩一遍
        processed: set[int] = set()
        peer_rows = (
            await db.execute(
                select(LongTermMemory.source_summary_ids).where(
                    LongTermMemory.room_id == gid,
                    LongTermMemory.visibility == "public",
                )
            )
        ).scalars().all()
        for r in peer_rows:
            if r:
                try:
                    processed.update(json.loads(r))
                except (json.JSONDecodeError, TypeError):
                    pass

        batch = [s for s in sums if s.id not in processed][:LONG_TERM_BATCH]
        if not batch:
            continue
        await _write_long_term_batch(
            db, character_id, batch, visibility="public", room_id=gid, client=client
        )


async def _write_long_term_batch(
    db,
    character_id: int,
    batch: list[MemorySummary],
    visibility: str,
    room_id: int | None,
    client: DeepSeekClient | None = None,
) -> None:
    """把一批中期摘要浓缩成长期记忆（含本地近似去重与「命中已有则并入来源」）。

    visibility 决定产出的长期记忆属于 private（私聊专属）还是 public（群内公开）。
    """
    try:

        # 防重试护栏：同一批摘要若此前尝试过（且未推进游标），1 小时内直接跳过——
        # 必须放在**调用 LLM 之前**，否则「批内容全是重复/模型返回不可解析」时，
        # 每个 world_tick 都会白白烧一次浓缩调用。key 用批次边界摘要 id 标识。
        _key = (character_id, visibility, batch[0].id, batch[-1].id)
        _now_m = time.monotonic()
        if _now_m - _consolidate_attempts.get(_key, 0.0) < 3600:
            return
        _consolidate_attempts[_key] = _now_m
        if len(_consolidate_attempts) > 512:
            _consolidate_attempts.clear()
            _consolidate_attempts[_key] = _now_m

        content_lines = "\n".join(f"- {s.content}" for s in batch)
        cli = await _client_for_character(db, character_id, client)
        if cli is None:
            return
        msgs = [
            {"role": "system", "content": "你是长期记忆提炼员。把多条阶段摘要浓缩成几条长期记忆，按类型标注。"},
            {"role": "user", "content": (
                "把下面的阶段摘要浓缩成长期记忆，每条单独一行，用[类型]开头"
                "（类型：事实/偏好/关系/事件），第三人称、去掉当下场景。\n"
                "只保留长期稳定成立的信息；临时状态和短期安排"
                "（如要出差、过段时间要出国、明天开会、这几天很忙）一律不要写入，它们很快失效。\n"
                + content_lines
            )},
        ]
        try:
            result = await cli.call(msgs, max_tokens=1500, temperature=0.3, effort="low")  # effort=low：浓缩提炼类任务
        except Exception as e:
            logger.warning("[layered_memory] 浓缩调用失败：%s: %s", type(e).__name__, e)
            return

        # 已有长期记忆（用于本地近似去重；命中重复时把本批来源并入它，从而推进游标）
        existing_rows: list[LongTermMemory] = []
        existing_texts: list[str] = []
        _norm_memory_text = None  # type: ignore[assignment]
        _similar = None  # type: ignore[assignment]
        SIMILARITY_THRESHOLD = 0.86
        try:
            from app.services.cross_session import (
                _norm_memory_text as _nm,
                _similar as _sim,
                SIMILARITY_THRESHOLD as _st,
            )

            _norm_memory_text, _similar, SIMILARITY_THRESHOLD = _nm, _sim, _st
            # ⚠️ 必须按 visibility 过滤：去重目标只能是**同可见性**的既有记忆。具体危害：
            #  - 私聊批命中已有 public 行 → 私聊内容被并进公开行 → 串台到群聊（隐私泄漏）；
            #  - 群批命中已有 private 行 → 群内容被并进私聊行 → 群里公开说过的事在群里反而想不起来。
            # 拟真隔离要求「private 与 public 两套长期记忆互不合并」。
            existing_rows = list(
                (
                    await db.execute(
                        select(LongTermMemory).where(
                            LongTermMemory.character_id == character_id,
                            LongTermMemory.visibility == visibility,
                        )
                        .order_by(LongTermMemory.id.desc()).limit(60)
                    )
                ).scalars().all()
            )
            existing_texts = [
                x for x in (_norm_memory_text(r.content or "") for r in existing_rows) if x
            ]
        except Exception:
            _norm_memory_text = None  # type: ignore[assignment]
            existing_rows = []
            existing_texts = []

        batch_ids = sorted({s.id for s in batch})
        new_texts: list[str] = []
        merge_targets: list[LongTermMemory] = []
        for line in (result or "").strip().split("\n"):
            line = line.strip().lstrip("-–—·•1234567890.)、 ").strip()
            if not line or line == "无" or len(line) < 6:
                continue
            mem_type = "fact"
            if line.startswith("[偏好]"):
                mem_type = "preference"
            elif line.startswith("[关系]"):
                mem_type = "relationship"
            elif line.startswith("[事件]"):
                mem_type = "event"
            elif line.startswith("[事实]"):
                mem_type = "fact"
            line = line.replace("[偏好]", "").replace("[关系]", "").replace("[事件]", "").replace("[事实]", "").strip()
            if not line:
                continue

            # 本地近似去重：命中「已有长期记忆」→ 记为并入目标；命中「本批已生成」→ 丢弃
            if _norm_memory_text is not None:
                norm = _norm_memory_text(line)
                dup = next(
                    (i for i, t in enumerate(existing_texts)
                     if _similar(norm, t) >= SIMILARITY_THRESHOLD),
                    None,
                )
                if dup is not None:
                    ltm = existing_rows[dup]
                    if ltm not in merge_targets:
                        merge_targets.append(ltm)
                    continue
                if any(_similar(norm, t) >= SIMILARITY_THRESHOLD for t in new_texts):
                    continue
                new_texts.append(norm)

            # 事件时间：优先取本条来源摘要的时间起点（比整批最早时间更准）
            event_time = None
            for s in batch:
                if s.window_start_at is not None:
                    event_time = s.window_start_at
                    break
            db.add(LongTermMemory(
                character_id=character_id,
                room_id=room_id,
                mem_type=mem_type,
                content=line[:300],
                importance=4,
                visibility=visibility,
                source_summary_ids=json.dumps(batch_ids),
                event_time=event_time,
            ))

        # 命中的已有记忆：把这批摘要 id 并入其 source_summary_ids。
        # 【修复 2026-10-03】原实现只写新增项，命中重复时什么都不记 → 这批摘要在
        # existing_ids 里始终缺席 → 每次 maybe_consolidate 都重复处理同一批（白烧 token）。
        for ltm in merge_targets:
            try:
                cur = set(json.loads(ltm.source_summary_ids)) if ltm.source_summary_ids else set()
            except (json.JSONDecodeError, TypeError):
                cur = set()
            ltm.source_summary_ids = json.dumps(sorted(cur | set(batch_ids)))
        await db.commit()
    except Exception as e:
        logger.warning(
            "[layered_memory] 长期记忆浓缩失败(char=%s, vis=%s)：%s: %s",
            character_id, visibility, type(e).__name__, e,
        )


async def get_recent_summaries(db, room_id: int, limit: int = 2) -> list[str]:
    """取某房间最近的中期摘要文本（注入 prompt）。纯图片占位摘要已排除（不含信息）。"""
    rows = (
        await db.execute(
            select(MemorySummary).where(
                MemorySummary.room_id == room_id,
                MemorySummary.invalidated == False,  # noqa: E712
                MemorySummary.content != IMAGE_ONLY_SUMMARY,
            )
            .order_by(MemorySummary.window_end_id.desc()).limit(limit)
        )
    ).scalars().all()
    return [s.content for s in reversed(rows)]


async def get_older_summaries(db, room_id: int, skip_recent: int = 10, limit: int = 35) -> list[str]:
    """取「较早」的中期摘要（跳过最近的 skip_recent 段）——用作 prompt 里的【往事回顾】。

    与 get_recent_summaries 的分工：
    - 近期摘要负责「刚聊过什么」（细节完整）；
    - 这里负责「很久以前发生过什么」（浓缩后的往事），把可回忆的时间跨度拉长到数百轮，
      又不会把全部摘要都塞进 prompt（只多花几千 token）。
    浓缩成长期记忆时原摘要并不删除（maybe_consolidate 只记录 source_summary_ids），
    所以这里始终能读到完整的滚动摘要链。
    """
    if limit <= 0:
        return []
    rows = (
        await db.execute(
            select(MemorySummary.content).where(
                MemorySummary.room_id == room_id,
                MemorySummary.invalidated == False,  # noqa: E712
                # 排除占位摘要后 offset/limit 才只数真实摘要，否则【往事回顾】会白占额度
                MemorySummary.content != IMAGE_ONLY_SUMMARY,
            )
            .order_by(MemorySummary.window_end_id.desc())
            .offset(max(0, skip_recent)).limit(limit)
        )
    ).scalars().all()
    return list(reversed(rows))  # 时间正序：越早的往事越靠前


async def get_recent_long_term(
    db, character_id: int, limit: int = 5,
    visibility: str | None = None, topic: str | None = None,
) -> list[str]:
    """取某角色的长期记忆文本（注入 prompt）。

    参数：
    - visibility=None 读全部（**私聊**用：角色在私下能调动自己的全部记忆）；
      visibility='public' 只读公开部分（**群聊**用：群是公开场合，私聊专属内容不该出现）。
    - topic 非空时按「话题相关性 + 重要度 + 时间衰减」重排。

    【2026-10-05】旧实现只按 importance/created_at 死取前 N 条，"按话题检索"形同虚设
    （search_long_term 定义了却从无调用方）。这里补上相关性重排，并把 search_long_term
    改成它的薄封装——死代码变成活路径。候选池也放大到 6 倍上限，并取
    「最新 ∪ 重要度最高」的并集，避免新写的小事把关键的长期记忆顶出窗口。
    """
    # 候选池 = 「最新 pool 条」∪「重要度最高的 pool 条」（同 build_role_memories 的口径）。
    # 【2026-10-05 修】只取最新会把「很久以前浓缩出的关键长期记忆」永久挡在池外：
    # 实测某角色 private 长期记忆 191 条，旧池只有 30 条 → 覆盖率 25.1%，
    # 而长期记忆本身已经是「沉淀下来的稳定事实」，恰恰是最该被长期想起的那一批。
    base_conds = [LongTermMemory.character_id == character_id]
    if visibility is not None:
        base_conds.append(LongTermMemory.visibility == visibility)
    _pool = max(limit * 6, 30)
    _recent_lt = (
        await db.execute(
            select(LongTermMemory).where(*base_conds)
            .order_by(LongTermMemory.id.desc()).limit(_pool)
        )
    ).scalars().all()
    _key_lt = (
        await db.execute(
            select(LongTermMemory).where(*base_conds)
            .order_by(
                LongTermMemory.importance.desc(),
                LongTermMemory.event_time.desc(),
                LongTermMemory.id.desc(),
            )
            .limit(_pool)
        )
    ).scalars().all()
    rows: list[LongTermMemory] = []
    _lt_seen: set[int] = set()
    for _r in list(_recent_lt) + list(_key_lt):
        if _r.id in _lt_seen:
            continue
        _lt_seen.add(_r.id)
        rows.append(_r)
    if not rows:
        return []

    def _fallback() -> list[str]:
        rows.sort(key=lambda r: (int(r.importance or 3), int(r.id or 0)), reverse=True)
        return [c for c in ((r.content or "").strip() for r in rows[:limit]) if c]

    top = (topic or "").strip()
    if not top:
        return _fallback()
    try:
        from app.services.cross_session import _norm_memory_text, _parse_keywords, _recall_score
    except Exception:
        return _fallback()

    now = datetime.now(timezone.utc)
    keywords = _parse_keywords(top)
    if not keywords:
        return _fallback()
    scored: list[tuple[float, LongTermMemory]] = []
    for r in rows:
        norm = _norm_memory_text(r.content or "")
        if not norm:
            continue
        # 长期记忆是浓缩产物、没有 last_seen_at：用事件时间回退 created_at
        scored.append((
            _recall_score(r.content or "", norm, keywords, r.importance, r.event_time or r.created_at, now),
            r,
        ))
    if not scored:
        return _fallback()
    scored.sort(key=lambda x: x[0], reverse=True)
    return [c for c in ((r.content or "").strip() for _, r in scored[:limit]) if c]


async def search_long_term(
    db, character_id: int, keyword: str, limit: int = 5,
    visibility: str | None = None,
) -> list[str]:
    """按关键词/话题检索某角色的长期记忆。

    语义上就是 get_recent_long_term(topic=keyword) 的别名：相关性重排里已包含关键词命中
    加分，而旧的「先 LIKE 精确匹配、命中不到再退化为最近 N 条」实现只认字面包含，
    会漏掉同义改写（「去上海出差」检索不到「去上海」），且该函数此前从未被任何地方调用。
    """
    return await get_recent_long_term(
        db, character_id, limit=limit, visibility=visibility, topic=keyword
    )


async def purge_room_derivatives(db, room_id: int) -> dict:
    """硬删除某房间的**中期摘要**，并连带清理由这些摘要浓缩出的**长期记忆**。

    用于「清空聊天记录」：如果不清理派生数据，被清空的对话仍会以摘要 / 长期记忆的形式
    被注入 prompt，AI 会继续提起「已经删掉的对话」，用户会觉得没清干净。
    返回 {"summaries": n, "long_terms": m}。
    """
    rows = list(
        (
            await db.execute(select(MemorySummary).where(MemorySummary.room_id == room_id))
        ).scalars().all()
    )
    sids = {s.id for s in rows}
    ltm_deleted = 0
    if sids:
        from app.models.room_character import RoomCharacter

        group_char_ids = (
            await db.execute(
                select(RoomCharacter.character_id).where(RoomCharacter.room_id == room_id)
            )
        ).scalars().all()
        candidates = {c for c in ([s.character_id for s in rows] + list(group_char_ids)) if c}
        if candidates:
            ltm_rows = (
                await db.execute(
                    select(LongTermMemory).where(LongTermMemory.character_id.in_(list(candidates)))
                )
            ).scalars().all()
            for ltm in ltm_rows:
                try:
                    ids = json.loads(ltm.source_summary_ids) if ltm.source_summary_ids else []
                except (json.JSONDecodeError, TypeError):
                    ids = []
                if any(i in sids for i in ids):
                    await db.delete(ltm)
                    ltm_deleted += 1
        for s in rows:
            await db.delete(s)
    await db.commit()
    return {"summaries": len(rows), "long_terms": ltm_deleted}


async def invalidate_summaries_for_message(db, room_id: int, message_id: int) -> None:
    """来源消息被撤回/删除后，标记覆盖该消息的中期摘要失效，
    并删除由这些摘要浓缩而来的长期记忆（否则被删内容会以长期记忆形式"复活"）。"""
    rows = (
        await db.execute(
            select(MemorySummary).where(
                MemorySummary.room_id == room_id,
                MemorySummary.window_start_id <= message_id,
                MemorySummary.window_end_id >= message_id,
            )
        )
    ).scalars().all()
    invalid_ids = [s.id for s in rows]
    char_ids = {s.character_id for s in rows if s.character_id}
    for s in rows:
        s.invalidated = True
    # 长期记忆通过 source_summary_ids 反向引用来源摘要：命中失效摘要的长期记忆整条删除。
    # 群聊摘要的 character_id 为 NULL，但它所属群的每个角色都可能浓缩过它——
    # 这里按「该群绑定的角色 + 摘要自身的 character_id」把候选 LTM 控制住，
    # 不再对全库 LTM 做无差别扫描（旧实现用 character_id IS NOT NULL 会扫全表）。
    candidates: set[int] = set(char_ids)
    if invalid_ids:
        from app.models.room_character import RoomCharacter

        group_char_ids = (
            await db.execute(select(RoomCharacter.character_id).where(RoomCharacter.room_id == room_id))
        ).scalars().all()
        candidates.update(c for c in group_char_ids if c)
    if invalid_ids and candidates:
        ltm_rows = (
            await db.execute(
                select(LongTermMemory).where(LongTermMemory.character_id.in_(list(candidates)))
            )
        ).scalars().all()
        for ltm in ltm_rows:
            try:
                sids = json.loads(ltm.source_summary_ids) if ltm.source_summary_ids else []
            except (json.JSONDecodeError, TypeError):
                continue
            if any(sid in invalid_ids for sid in sids):
                await db.delete(ltm)
    if rows:
        await db.commit()
