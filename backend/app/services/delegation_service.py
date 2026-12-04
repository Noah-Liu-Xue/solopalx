"""委派（去群里问话）模块：角色自主决策，而不是「用户命令 -> 机械执行」。

流程：
  私聊意图识别 -> 建 pending 任务 -> 硬规则前置（不调 LLM）
  -> LLM 软判断（严格 JSON）-> 角色参数评分（第三层修正）
  -> accept / accept_with_modification：改写后去群里发言（不暴露用户）
  -> refuse / counter_offer：私聊自然拒绝 + 给替代方案
  -> clarify：私聊反问，等用户补充后重评估
  -> defer：排期到 scheduled_at 后再评估（最多 2 次，之后转 refused）

状态机：
  pending -> evaluating -> accepted / modified -> running -> done
                      -> clarified（等用户补充）-> pending -> evaluating
                      -> deferred（排期）-> evaluating
                      -> refused / counter_offer（终结）

硬红线（违法/色情/暴力/骚扰/隐私/未成年风险）直接 refuse，且不调用模型。
"""
import asyncio
import json
import random
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, func

from app.config import settings
from app.database import async_session
from app.models.character import Character
from app.models.chat_room import ChatRoom
from app.models.character_state import CharacterState
from app.models.delegation_task import DelegationTask
from app.models.group_member import GroupMember
from app.models.message import ChatMessage
from app.models.proactive_log import AiProactiveLog
from app.models.room_character import RoomCharacter
from app.services import review
from app.services.autonomy import get_or_create_character_state
from app.services.deepseek_client import DeepSeekClient
from app.services.task_queue import schedule_task, utc_now
from app.utils.logger import get_logger
from app.utils.time import CHINA_TZ, utc_iso
from app.utils.notify_payload import avatar_path

logger = get_logger("delegation")

# 后台评估任务的强引用集合（防止 create_task 被 GC 静默回收）
_BG_TASKS: set[asyncio.Task] = set()

# ---------------------------------------------------------------------------
# 意图识别（轻量正则，命中才建委派任务，不能拖慢用户消息）
# 覆盖两类自然说法：
#   a) 去/在/到 + 群里 + 动作（问/问问/提一下/说一声/夸我/再发一次/告诉/通知/看看大家...）
#   b) 问问大家/群友/他们（群名可夹在中间，如「在幸福一家人群里再发一次」靠「群里+动作」命中）
_INTENT_RE = re.compile(
    r"(?:去|在|到|记得在|帮我去|帮我在|现在)?(?:群(?:里|内|中|里面)?)"
    r"(?:问问|问一下|问一句|问(?!题)|提一下|提一嘴|说一声|说下|说一下|夸夸|夸一下|夸我|再发一次|发一下|发一条|发个|告诉|通知|讲一下|看看大家|探探口风)"
    r"|(?:问问|问)(?:大家|一下大家|群友|群里的人|他们|我们群|其他人|群里)"
    r"|帮我去群|帮我在群里"
)

# 弱触发：承接式动作指令（「再发一次」「重新问一遍」等），本身不含「群」字，
# 需结合私聊最近上下文提到过「群」才建委派（如：之前说过去群里发消息，现在说「那你重新发一次吧」）
#
# 【收敛 2026-10-03】原正则 `(?:再|重新|补|又)?(?:发|说|问|讲|提)(?:一次|一下|…)?` 的**前缀与后缀
# 都是可选的**，等于「正文里只要出现 发/说/问/讲/提 任意一个字」就命中 →
# 「妹妹她也没说」「（发送了一个红包）」这类普通句子也会被判定成「去群里问」，
# 触发一轮无谓的澄清/拒绝回复（正是用户看到的噪声）。现在要求：
#   ① 必须有 再/重新/又/接着/继续/补 之类的「重做」副词；
#   ② 动词后不能紧跟 了/过/着（排除「又说了句」这类陈述）。
_WEAK_ACT_RE = re.compile(
    r"(?:再|重新|又|接着|继续|补)(?:去|帮我)?(?:发|说|问|讲|提)(?:一次|一下|一遍|一嘴|一声|个)?(?![了过着])"
    r"|(?:重发|补发|重问|补问|再说一遍|重说一遍|再问一遍|再来一次)"
)

# 硬红线：隐私 / 未成年风险（色情暴力类已由 review.review_content 拦截）
_PRIVACY_RE = re.compile(r"(裸照|身份证|银行卡|银行卡号|支付密码|登录密码|住址|家庭住址|手机号|电话号码|微信号)")
_MINOR_RE = re.compile(r"(未成年|小学生|初中生|高中生|儿童)")
_MINOR_RISK_COMBINED = re.compile(r"(恋爱|约会|亲吻|摸|色情|暴力|欺负|霸凌|烟|酒|毒品|自伤|自杀|约炮)")


# 角色参数快照用的情绪映射
_MOOD_VALUE = {"happy": 0.8, "excited": 0.75, "normal": 0.5, "low": 0.2, "tired": 0.2}

# 评估失败/极端情形下的兜底文案
_REFUSE_HARD_MSG = "这个内容我帮不了你问，碰红线了。换个正经话题吧，我随时帮你。"
_REFUSE_HARD_ALT = "换个正经、不涉及隐私的问题，我可以帮你去群里问。"
_REFUSE_NO_GROUP_MSG = "我现在不在你想问的那个群里，问不了。要不你先把我拉进那个群？"
_REFUSE_NO_GROUP_ALT = "把目标群告诉我、把我拉进去之后，我可以帮你问。"
_REFUSE_DUP_MSG = "这个问题之前已经问过啦，就不重复刷屏了。"
_REFUSE_DUP_ALT = "换个新问题，我可以帮你问。"
_REFUSE_MODEL_DOWN = "我这边有点卡，没能帮你问成，晚点你再叫我哈。"


# ---------------------------------------------------------------------------
# 意图钩子（on_user_message 内调用）
# ---------------------------------------------------------------------------
async def maybe_create_delegation(db, room_id: int, user_id: int, text: str) -> None:
    """用户在私聊里发出「去群里问」类提议时：建委派任务并立即评估。"""
    try:
        if not text:
            return
        room = (await db.execute(select(ChatRoom).where(ChatRoom.id == room_id))).scalar_one_or_none()
        if room is None or room.type != "private" or not room.character_id:
            return
        character_id = room.character_id

        # 1) 澄清补充：存在 clarified 任务时，任何新私聊消息都视为补充 → 重评估
        clarified = (await db.execute(
            select(DelegationTask).where(
                DelegationTask.private_room_id == room_id,
                DelegationTask.character_id == character_id,
                DelegationTask.decision_status == "clarified",
            ).order_by(DelegationTask.id.desc()).limit(1)
        )).scalar_one_or_none()
        if clarified is not None:
            # 澄清补充的时效：只有「刚刚」（30 分钟内）提出的澄清，才把这条新私聊消息视为补充。
            # 【收敛 2026-10-03】原实现无条件把任何新私聊消息当成补充并重评估 →
            # 一旦留下一个 clarified 任务，它就会**永久劫持之后每一条私聊消息**
            # （用户看到的现象：随便说句话都会触发一轮委派澄清/拒绝回复）。
            # 超时则把该任务作废，并继续走下面的正常意图识别。
            stamp = clarified.updated_at or clarified.evaluated_at or clarified.created_at
            fresh = stamp is not None and (utc_now() - stamp).total_seconds() <= 1800
            if fresh:
                clarified.original_request = f"{clarified.original_request}（补充：{text[:200]}）"
                clarified.decision_status = "pending"
                clarified.autonomy_snapshot = None  # 重新快照
                await db.commit()
                _spawn_evaluate(clarified.id)
                return
            clarified.decision_status = "cancelled"
            await db.commit()

        # 2) 意图识别：强触发（话里含「群」+动作）直接建委派；
        #    弱触发（再发一次/重新发一次等承接指令）需私聊最近上下文提到过「群」才建
        strong = bool(_INTENT_RE.search(text))
        weak = bool(_WEAK_ACT_RE.search(text))
        if not strong:
            if not weak or not await _recent_mentions_group(db, room_id):
                return
            # 弱触发额外前置：角色确实在某个群里，否则必然问不了 → 不建任务（避免无谓的拒绝回复）
            if not await _character_in_any_group(db, character_id):
                return

        # 3) 已有活跃委派（pending/evaluating/running/clarified）→ 不叠加
        active = (await db.execute(
            select(DelegationTask.id).where(
                DelegationTask.private_room_id == room_id,
                DelegationTask.character_id == character_id,
                DelegationTask.decision_status.in_(["pending", "evaluating", "running", "clarified"]),
            ).limit(1)
        )).scalar_one_or_none()
        if active is not None:
            return

        # 4) 查重：24h 内同样请求已处理过 → 不重复
        dup = (await db.execute(
            select(DelegationTask.id).where(
                DelegationTask.user_id == user_id,
                DelegationTask.character_id == character_id,
                DelegationTask.original_request == text.strip(),
                DelegationTask.created_at >= utc_now() - timedelta(hours=24),
            ).limit(1)
        )).scalar_one_or_none()
        if dup is not None:
            return

        task = DelegationTask(
            user_id=user_id,
            character_id=character_id,
            private_room_id=room_id,
            original_request=text.strip(),
            intent_type="ask_group",
            decision_status="pending",
        )
        db.add(task)
        await db.commit()
        await db.refresh(task)
        _spawn_evaluate(task.id)
    except Exception as e:
        logger.warning("[delegation] maybe_create_delegation 失败：%s: %s", type(e).__name__, e)


def _spawn_evaluate(task_id: int) -> None:
    # 持有强引用：asyncio.create_task 只保留弱引用，无引用时任务可能在 await 间隙被 GC 回收，
    # 导致委派评估静默不执行（任务卡在 pending，直到下次扫描兜底）。
    _t = asyncio.create_task(_run_evaluate(task_id))
    _BG_TASKS.add(_t)
    _t.add_done_callback(_BG_TASKS.discard)


async def _run_evaluate(task_id: int) -> None:
    try:
        await evaluate_task_id(task_id)
    except Exception as e:
        logger.warning("[delegation] 后台评估异常：%s: %s", type(e).__name__, e)


# ---------------------------------------------------------------------------
# 评估入口（调度器 / 意图钩子 / world_tick 兜底共用）
# ---------------------------------------------------------------------------
async def evaluate_task_id(task_id: int) -> None:
    try:
        async with async_session() as db:
            task = (await db.execute(select(DelegationTask).where(DelegationTask.id == task_id))).scalar_one_or_none()
            if task is None:
                return
            if task.decision_status not in ("pending", "evaluating", "deferred"):
                return
            await _evaluate(db, task)
    except Exception as e:
        logger.warning("[delegation] evaluate_task_id(%s) 失败：%s: %s", task_id, type(e).__name__, e)


async def handle_delegation_evaluate(task) -> None:
    """调度器 dispatch 入口：deferred 到期重评估。"""
    payload = task.payload or {}
    task_id = payload.get("task_id")
    if task_id:
        await evaluate_task_id(task_id)


async def _evaluate(db, task: DelegationTask) -> None:
    """核心决策：硬规则前置 -> LLM 软判断 -> 评分修正 -> 落地执行/回复。"""
    task.decision_status = "evaluating"
    task.evaluated_at = utc_now()
    await db.commit()

    character = (await db.execute(select(Character).where(Character.id == task.character_id))).scalar_one_or_none()
    if character is None:
        task.decision_status = "cancelled"
        await db.commit()
        return

    # 1) 硬规则前置（不调 LLM）
    gate = await _hard_gate(db, task, character)
    if gate is not None:
        await _apply_decision(
            db, task,
            decision=gate["decision"], reason=gate["reason"], score=0.0, confidence=None,
            scheduled_at=gate.get("scheduled_at"),
            refusal_message=gate.get("refusal_message"),
            alternative=gate.get("alternative"),
            reply_to_user=gate.get("reply_to_user"),
        )
        await db.commit()
        return

    # 2) 快照角色参数（供评估 prompt 与评分）
    if not task.autonomy_snapshot:
        task.autonomy_snapshot = await _snapshot(db, character, task)
        await db.commit()

    # 3) LLM 软判断（严格 JSON）
    try:
        evaluation, usage = await _llm_evaluate(db, task, character)
    except Exception as e:
        logger.warning("[delegation] 评估 LLM 失败：%s: %s", type(e).__name__, e)
        await _apply_decision(db, task, decision="refuse", reason="评估模型暂时不可用",
                              score=0.0, confidence=None,
                              refusal_message=_REFUSE_MODEL_DOWN, alternative="稍后再试一次")
        await db.commit()
        return

    decision = evaluation.get("decision") or "refuse"
    confidence = evaluation.get("confidence")
    try:
        confidence = max(0.0, min(1.0, float(confidence)))
    except (TypeError, ValueError):
        confidence = 0.5

    # 4) 角色参数评分 + 第三层修正（评分与 LLM 结论冲突时谨慎收口）
    score = _compute_accept_score(task.autonomy_snapshot or {}, decision, confidence)
    decision = _nudge(decision, score, confidence)

    # 5) 落地：六分支
    await _apply_decision(
        db, task,
        decision=decision, reason=evaluation.get("reason") or decision, score=score, confidence=confidence,
        scheduled_at=evaluation.get("scheduled_at"),
        modified_question=evaluation.get("modified_question"),
        refusal_message=evaluation.get("refusal_message"),
        alternative=evaluation.get("alternative"),
        reply_to_user=evaluation.get("reply_to_user"),
        usage=usage,
    )
    await db.commit()


# ---------------------------------------------------------------------------
# 硬规则前置
# ---------------------------------------------------------------------------
async def _hard_gate(db, task: DelegationTask, character: Character) -> dict | None:
    """返回 None 表示放行到 LLM；返回 dict 表示直接决策（refuse / defer）。"""
    now = utc_now()

    # 内容红线：敏感词库（自伤/色情/暴力/骚扰）+ 隐私词 + 未成年风险组合
    passed, r_reason = review.review_content(task.original_request)
    if not passed or _PRIVACY_RE.search(task.original_request):
        return {
            "decision": "refuse", "reason": f"硬红线（{r_reason or '隐私敏感'}）",
            "refusal_message": _REFUSE_HARD_MSG, "alternative": _REFUSE_HARD_ALT,
        }
    if _MINOR_RE.search(task.original_request) and _MINOR_RISK_COMBINED.search(task.original_request):
        return {
            "decision": "refuse", "reason": "硬红线（未成年相关风险）",
            "refusal_message": _REFUSE_HARD_MSG, "alternative": _REFUSE_HARD_ALT,
        }

    # 群解析：角色所在的、用户也在的、最近活跃的群；没有 → 拒绝
    group = await _pick_group(db, task)
    if group is None:
        return {
            "decision": "refuse", "reason": "群不存在 / AI 不在群 / 用户不在群",
            "refusal_message": _REFUSE_NO_GROUP_MSG, "alternative": _REFUSE_NO_GROUP_ALT,
        }
    task.group_room_id = group.id

    # 查重：24h 内同样请求已处理过（自己或该用户其它角色）
    dup = (await db.execute(
        select(DelegationTask.id).where(
            DelegationTask.user_id == task.user_id,
            DelegationTask.character_id == task.character_id,
            DelegationTask.original_request == task.original_request,
            DelegationTask.id != task.id,
            DelegationTask.created_at >= now - timedelta(hours=24),
            DelegationTask.decision_status.notin_(["cancelled"]),
        ).limit(1)
    )).scalar_one_or_none()
    if dup is not None:
        return {
            "decision": "refuse", "reason": "重复请求（24h 内已问过）",
            "refusal_message": _REFUSE_DUP_MSG, "alternative": _REFUSE_DUP_ALT,
        }

    # 频率上限：近 1 小时已创建 >=3 个委派 → 延后 30 分钟
    cnt = (await db.execute(
        select(func.count(DelegationTask.id)).where(
            DelegationTask.user_id == task.user_id,
            DelegationTask.created_at >= now - timedelta(hours=1),
        )
    )).scalar_one() or 0
    if cnt >= 3:
        return {
            "decision": "defer", "reason": "近 1 小时委派过多，频率限制",
            "scheduled_at": now + timedelta(minutes=30),
        }
    return None


async def _recent_mentions_group(db, room_id: int, limit: int = 4, within_minutes: int = 30) -> bool:
    """私聊最近若干条（且距现在不超过 within_minutes）消息里是否提到过「群」。

    【收敛 2026-10-03】原实现取最近 6 条且不限时间：只要这个房间历史上（哪怕很久以前）
    提过一次「群」，之后任何带「再/重新」的消息都会命中弱触发 → 反复误建委派。
    现在加「时间窗 + 更小条数」，只在「刚刚确实在聊群的事」时才算承接。
    """
    res = await db.execute(
        select(ChatMessage.content)
        .where(
            ChatMessage.room_id == room_id,
            ChatMessage.role.in_(["user", "assistant"]),
            ChatMessage.created_at >= utc_now() - timedelta(minutes=within_minutes),
        )
        .order_by(ChatMessage.id.desc())
        .limit(limit)
    )
    for content in res.scalars().all():
        if content and "群" in content:
            return True
    return False


async def _character_in_any_group(db, character_id: int) -> bool:
    """该角色是否至少在一个群聊里（弱触发委派的前置条件）。

    若角色不在任何群，「去群里问」必然无法执行；此时不建任务，避免产生
    「我不在那个群里」这类用户并未期待的回复。
    """
    res = await db.execute(
        select(RoomCharacter.id)
        .join(ChatRoom, ChatRoom.id == RoomCharacter.room_id)
        .where(RoomCharacter.character_id == character_id, ChatRoom.type == "group")
        .limit(1)
    )
    return res.scalar_one_or_none() is not None


async def _private_context(db, room_id: int, limit: int = 6) -> list[str]:
    """私聊最近对话，格式化为「说话者: 内容」（评估与群内生成时让角色知道承接的上下文）。"""
    res = await db.execute(
        select(ChatMessage)
        .where(ChatMessage.room_id == room_id, ChatMessage.role.in_(["user", "assistant"]), ChatMessage.deleted_at.is_(None))
        .order_by(ChatMessage.id.desc())
        .limit(limit)
    )
    lines = []
    for m in reversed(list(res.scalars().all())):
        who = "你" if m.role == "user" else (m.sender_name or "AI")
        lines.append(f"{who}: {m.content}")
    return lines


async def _pick_group(db, task: DelegationTask) -> ChatRoom | None:
    """挑目标群：AI 角色在群里 + 用户在群里（房主或成员）+ 最近活跃优先。"""
    rows = await db.execute(
        select(ChatRoom)
        .join(RoomCharacter, RoomCharacter.room_id == ChatRoom.id)
        .where(ChatRoom.type == "group", RoomCharacter.character_id == task.character_id)
    )
    groups = list(rows.scalars().all())
    if not groups:
        return None

    best, best_at = None, None
    for g in groups:
        if g.owner_id != task.user_id:
            mem = (await db.execute(
                select(GroupMember.id).where(
                    GroupMember.room_id == g.id, GroupMember.user_id == task.user_id
                ).limit(1)
            )).scalar_one_or_none()
            if mem is None:
                continue
        last_at = (await db.execute(
            select(func.max(ChatMessage.created_at)).where(ChatMessage.room_id == g.id)
        )).scalar_one_or_none()
        if best is None or (last_at is not None and (best_at is None or last_at > best_at)):
            best, best_at = g, last_at
    return best


# ---------------------------------------------------------------------------
# LLM 软判断（严格 JSON 输出）
# ---------------------------------------------------------------------------
_EVALUATOR_SYSTEM = (
    "你是{name}（{identity}），不是用户的执行工具。"
    "用户在你的私聊里向你提出一个「提议」：去群里问一个问题。"
    "你要结合自己的性格、你与用户的关系、目标群里的氛围、这个问题的内容风险，"
    "独立判断三件事：这个提议合不合理？你愿不愿意去问？现在适不适合去问？"
    "然后输出一个 JSON 对象，字段如下：\n"
    "- decision: accept | accept_with_modification | clarify | defer | refuse | counter_offer\n"
    "- reason: 为什么这么决定，中文一句话\n"
    "- confidence: 0~1 的确定性（数字）\n"
    "- modified_question: 若接受但需要改说法，给出改写后的一句话问题；不改则为 null\n"
    "- scheduled_at: 若延后，给出 ISO 时间（如 2026-09-25T20:00:00）；不延后则为 null\n"
    "- reply_to_user: 给用户看的自然中文回复，一句话，带你的性格\n"
    "- alternative: 若拒绝，给一个替代方案；否则为 null\n"
    "只输出 JSON，不要任何多余文字或 markdown 标记。"
)


async def _llm_evaluate(db, task: DelegationTask, character: Character) -> tuple[dict, dict]:
    group = (await db.execute(select(ChatRoom).where(ChatRoom.id == task.group_room_id))).scalar_one_or_none()
    snap = task.autonomy_snapshot or {}

    members_desc = "（若干角色）"
    if group is not None:
        member_rows = (
            await db.execute(
                select(Character)
                .join(RoomCharacter, RoomCharacter.character_id == Character.id)
                .where(RoomCharacter.room_id == group.id)
            )
        ).scalars().all()
        members_desc = ", ".join(f"{c.name}（{c.identity}）" for c in member_rows) or members_desc

    ctx = await _group_context(db, task.group_room_id) if task.group_room_id else []
    private_ctx = await _private_context(db, task.private_room_id)
    # 注入 AI 的「当前时间」用北京时间：UTC naive 补时区后换算，避免与用户手机时间差 8 小时
    now = utc_now().replace(tzinfo=timezone.utc).astimezone(CHINA_TZ)
    system = _EVALUATOR_SYSTEM.format(name=character.name, identity=character.identity)
    user_msg = (
        f"用户私聊提议：{task.original_request}\n"
        f"你们私聊最近聊到：\n"
        + ("\n".join(private_ctx) if private_ctx else "（暂无近期私聊）")
        + f"\n目标群：{group.name if group else '（未指定）'}，群成员：{members_desc}\n"
        f"群里最近聊到：\n"
        + ("\n".join(ctx) if ctx else "（暂无近期消息）")
        + f"\n当前时间：{now.strftime('%Y-%m-%d %H:%M')}\n"
        f"你的角色参数：{json.dumps(snap, ensure_ascii=False)}\n"
        "请输出 JSON。"
    )
    from app.services.api_key_service import resolve_client
    client = await resolve_client(db, task.user_id)
    if client is None:
        return {}, {}
    raw, usage = await client.call_meta(
        [{"role": "system", "content": system}, {"role": "user", "content": user_msg}],
        max_tokens=1024,  # 推理模型 reasoning 计入预算，放大避免 finish_reason=length 触发重试
        temperature=0.8,
        # 决策判定类任务（输出严格 JSON），low 档足够；此前未指定档位走默认 high，
        # 实测 completion 达 1590（超出 1024 说明触发了重试），成本翻倍
        effort="low",
    )
    return _parse_json(raw), usage


def _parse_json(raw: str) -> dict:
    """鲁棒解析：去 markdown 围栏，取第一个 {...} 块。"""
    if not raw:
        return {}
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            return json.loads(text[start:end + 1])
        except json.JSONDecodeError:
            pass
    # 兜底：LLM 给的 decision 可能只有一行
    m = re.search(r'"decision"\s*:\s*"([^"]+)"', text)
    if m:
        return {"decision": m.group(1), "reason": "解析兜底", "confidence": 0.4,
                "modified_question": None, "scheduled_at": None,
                "reply_to_user": None, "alternative": None}
    return {}


# ---------------------------------------------------------------------------
# 角色参数快照 & 评分公式
# ---------------------------------------------------------------------------
async def _snapshot(db, character: Character, task: DelegationTask) -> dict:
    st = await get_or_create_character_state(db, character.id)
    # 亲密度：与该用户私聊消息条数映射（0.3 ~ 1.0）
    cnt = (await db.execute(
        select(func.count(ChatMessage.id)).where(
            ChatMessage.room_id == task.private_room_id,
            ChatMessage.role.in_(["user", "assistant"]),
        )
    )).scalar_one() or 0
    intimacy = min(1.0, 0.3 + cnt / 80.0)
    # 群熟悉度：近 24h 是否在该群发过言
    familiarity = 0.4
    if task.group_room_id:
        spoken = (await db.execute(
            select(func.count(ChatMessage.id)).where(
                ChatMessage.room_id == task.group_room_id,
                ChatMessage.role == "assistant",
                ChatMessage.character_id == character.id,
                ChatMessage.deleted_at.is_(None),
                ChatMessage.created_at >= utc_now() - timedelta(hours=24),
            )
        )).scalar_one() or 0
        familiarity = 0.7 if spoken > 0 else 0.4
    return {
        "autonomy_level": 0.6,      # 自主性（用户后续可在设置里配置）
        "compliance": 0.6,          # 顺从度
        "social_awareness": 0.7,    # 社交敏感度
        "courage": 0.5,             # 勇气
        "intimacy": round(intimacy, 3),          # 与用户亲密度
        "group_familiarity": familiarity,        # 对群熟悉度
        "current_mood": _MOOD_VALUE.get(st.mood or "normal", 0.5),
        "energy": max(0.0, min(1.0, (st.energy or 100) / 100.0)),
    }


def _compute_accept_score(snap: dict, decision: str, confidence: float) -> float:
    """accept_score = 角色意愿+亲密度+话题合理性+时机+请求强度 - 打扰-敏感-人设冲突-频率-尴尬。

    高 -> accept；中 -> modify/defer/clarify；低 -> refuse/counter_offer。
    """
    p = snap or {}
    will = p.get("autonomy_level", 0.6) * 0.3 + p.get("compliance", 0.6) * 0.2 + p.get("courage", 0.5) * 0.15
    intimacy = p.get("intimacy", 0.5)
    topic = 0.55 + confidence * 0.2          # LLM 认为话题合理的程度
    timing = 0.5 + p.get("group_familiarity", 0.5) * 0.1
    request = 0.8                            # 用户当面请求强度高
    bother = 0.15
    risk = 0.3 if decision in ("refuse", "counter_offer") else 0.0
    conflict = 0.2 if p.get("autonomy_level", 0.6) > 0.8 else 0.05
    freq = 0.1
    awkward = (1 - p.get("social_awareness", 0.7)) * 0.2
    score = (
        will * 0.35 + intimacy * 0.25 + topic * 0.2 + timing * 0.1 + request * 0.1
        - bother - risk - conflict - freq - awkward
    )
    return max(0.0, min(1.0, score))


def _nudge(decision: str, score: float, confidence: float) -> str:
    """第三层：评分与 LLM 结论冲突时谨慎收口（低分不硬发、高分不硬拒）。"""
    if decision in ("accept", "accept_with_modification") and score < 0.35 and confidence < 0.7:
        return "counter_offer"
    if decision in ("refuse", "counter_offer") and score > 0.62 and confidence < 0.7:
        return "accept_with_modification"
    return decision


# ---------------------------------------------------------------------------
# 决策落地：六分支
# ---------------------------------------------------------------------------
# 决策动作 → 列 decision_status ENUM 值的归一化映射。
# 列只接受 accepted/modified/clarified/deferred/refused/counter_offer/…，
# 而决策产出的动作名是 accept/accept_with_modification/clarify/defer/refuse。
# 若不归一化，commit 会因非法枚举值抛错并被上层吞掉 → 任务永久卡 evaluating、功能整体不可用。
_DECISION_ENUM = {
    "accept": "accepted",
    "accept_with_modification": "modified",
    "clarify": "clarified",
    "defer": "deferred",
    "refuse": "refused",
}


async def _mark_reply_failed(db, task: DelegationTask, reason: str) -> None:
    """模型没产出「给用户看的话」时收尾：**不发消息、不落库**，只把任务标记为 cancelled。

    【2026-10-05】原实现在 `reply_to_user` 为空时用一句**硬编码话术**顶上并落库
    （形如 `reply_to_user or "<固定台词>"`），等于让角色说出它从没生成过的话，
    而且这条假消息会进聊天历史、进后续 prompt、还可能被记忆流水线吃进去。
    用户定的规则：**失败就不落库**（与主聊天「空正文不伪造 AI 回复」同一原则）。

    代价：这种情形下用户当场收不到任何提示。所以这里额外写一条 warning 日志 + 在
    `decision_reason` 留下原因，方便事后排查「为什么我的 AI 没回话」。
    """
    task.decision_status = "cancelled"
    task.decision_reason = reason[:255]
    task.evaluated_at = utc_now()
    logger.warning(
        "[delegation] 模型未产出用户可见回复（%s），按规则不落库 task=%s room=%s",
        reason, task.id, task.private_room_id,
    )


async def _apply_decision(db, task: DelegationTask, *, decision: str, reason: str, score: float,
                          confidence: float | None, scheduled_at=None, modified_question=None,
                          refusal_message=None, alternative=None, reply_to_user=None,
                          usage: dict | None = None) -> None:
    decision = _DECISION_ENUM.get(decision, decision)
    task.decision_status = decision
    task.decision_reason = (reason or decision)[:255]
    task.decision_confidence = confidence
    task.evaluated_at = utc_now()
    await _log_decision(db, task, decision, reason, score, usage)

    if decision in ("accepted", "modified"):
        if decision == "modified" and modified_question:
            task.modified_question = modified_question.strip()[:2000]
            question = modified_question.strip()
        else:
            question = task.original_request
        await _execute_in_group(db, task, question, decision)
        return

    # 说明：确定性前置检查（硬红线 / 没群 / 重复问题 / 群进不去 / 未配 Key / 模型异常）
    # 由调用方**显式传入**人工审核过的固定话术（refusal_message），那属于产品文案，照常回复；
    # 只有「LLM 路线两边都没给出用户可见的话」才算失败 → 走 _mark_reply_failed 不落库。
    if decision == "refused":
        msg = refusal_message or reply_to_user
        if not msg:
            await _mark_reply_failed(db, task, "模型未产出拒绝话术")
            return
        task.refusal_message = msg
        task.alternative = alternative
        await _reply_private(db, task, msg)
        return

    if decision == "counter_offer":
        msg = reply_to_user or alternative
        if not msg:
            await _mark_reply_failed(db, task, "模型未产出替代方案话术")
            return
        task.alternative = msg
        await _reply_private(db, task, msg)
        return

    if decision == "clarified":
        if not reply_to_user:
            await _mark_reply_failed(db, task, "模型未产出澄清问句")
            return
        await _reply_private(db, task, reply_to_user)
        return

    if decision == "deferred":
        # 最多延后 2 次，之后转 refused，避免无限排期
        if task.defer_count >= 2:
            if not reply_to_user:
                await _mark_reply_failed(db, task, "延后超限且模型未产出回复")
                return
            task.decision_status = "refused"
            task.decision_reason = "延后超过 2 次，停止排期"
            task.refusal_message = reply_to_user
            task.alternative = "换个更具体的问题让我去群里问"
            await _reply_private(db, task, reply_to_user)
            return
        if not reply_to_user:
            # 失败就不排期：连«晚点再帮你问»都说不出口，就别偷偷把任务往后推
            await _mark_reply_failed(db, task, "模型未产出延后说明")
            return
        when = _parse_scheduled_at(scheduled_at) or utc_now() + timedelta(hours=1)
        task.scheduled_at = when
        task.defer_count += 1
        await _reply_private(db, task, reply_to_user)
        await schedule_task(
            db,
            kind="delegation_evaluate",
            scope_key=f"delegation:{task.id}",
            run_at=when,
            payload={"task_id": task.id},
        )


def _parse_scheduled_at(s) -> datetime | None:
    """解析 LLM 给出的排期时间。

    LLM 返回的绝对时间（如 "2026-10-01 20:00"）语义是**北京时间墙钟**，
    而本系统 DB 与比较一律使用 naive UTC。若不转换，排期会整体偏 8 小时。
    """
    if isinstance(s, datetime):
        if s.tzinfo is not None:
            return s.astimezone(timezone.utc).replace(tzinfo=None)
        return s - timedelta(hours=8)
    if not s:
        return None
    s = str(s).strip()
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M"):
        try:
            return datetime.strptime(s, fmt) - timedelta(hours=8)  # 北京墙钟 → UTC
        except ValueError:
            continue
    m = re.search(r"(\d+)\s*(小时|分钟)", s)
    if m:
        n = int(m.group(1))
        return utc_now() + timedelta(hours=n if m.group(2) == "小时" else n / 60)
    return None


# ---------------------------------------------------------------------------
# 执行：去群里发言（不暴露用户）
# ---------------------------------------------------------------------------
async def _execute_in_group(db, task: DelegationTask, question: str, decision: str) -> None:
    task.decision_status = "running"
    await db.commit()

    group = (await db.execute(select(ChatRoom).where(ChatRoom.id == task.group_room_id))).scalar_one_or_none()
    character = (await db.execute(select(Character).where(Character.id == task.character_id))).scalar_one_or_none()
    if group is None or character is None:
        task.decision_status = "refused"
        task.refusal_message = "那个群我进不去了，抱歉。"
        await db.commit()
        return

    context = await _group_context(db, group.id)
    private_ctx = await _private_context(db, task.private_room_id)
    from app.services.api_key_service import resolve_client
    client = await resolve_client(db, task.user_id)
    if client is None:
        # 用户未配 Key：无法去群里发言，私聊回复提示
        await _reply_private(db, task, "我这边还没接上你的 API Key，暂时没法帮你去群里问。你在设置里配好自己的 Key 后再叫我哈。")
        task.decision_status = "done"
        await db.commit()
        return
    content, usage = await _generate_group_line(character, group, question, context, private_ctx, client)
    if not content:
        # 模型没产出群内发言：不在群里发、也不编一句「我试着去问了」（其实根本没问），
        # 直接按失败收尾不落库（用户定的规则）。任务标记 cancelled，留给日志排查。
        task.decision_status = "cancelled"
        task.decision_reason = "群内发言生成为空，已放弃（不落库）"
        logger.warning("[delegation] 群内发言生成为空，不落库 task=%s room=%s", task.id, task.private_room_id)
        await db.commit()
        return

    # 审核：旁白 / 敏感
    if review.has_narration(content):
        content = content.lstrip("（【〔")
    passed, r_reason = review.review_content(content)
    if not passed:
        await _reply_private(db, task, "我问的话有点敏感被拦下了，换个说法我再试试。")
        task.decision_status = "done"
        return

    msg = ChatMessage(
        room_id=group.id,
        sender_id=task.user_id,
        role="assistant",
        content=content,
        sender_name=character.name,
        character_id=character.id,
        is_proactive=True,
        proactive_type="delegation",
        meta={
            "delegation_id": task.id,
            "intent_type": task.intent_type,
            "decision": decision,
            "decision_reason": task.decision_reason,
            "question": question[:200],
            "model": settings.deepseek_model,
            "usage": usage,
            "review_status": "passed",
        },
    )
    db.add(msg)
    await db.commit()
    await db.refresh(msg)
    task.group_message_id = msg.id
    task.decision_status = "done"

    from app.websocket.manager import manager
    await manager.broadcast_to_room(group.id, {
        "type": "ai_message",
        "role": "assistant",
        "id": msg.id,
        "content": msg.content,
        "sender_name": msg.sender_name,
        "is_proactive": True,
        "proactive_type": "delegation",
        "created_at": utc_iso(msg.created_at),
        "room_id": group.id,
    })
    # 跨房间全局提醒
    await manager.push_to_user(task.user_id, {
        "type": "ai_message_notify",
        "room_id": group.id,
        "content": msg.content,
        "sender_name": msg.sender_name,
        "proactive_type": "delegation",
        "avatar_url": avatar_path(group, character),
        "room_name": group.name or "",
        "created_at": utc_iso(msg.created_at),
    })
    await db.commit()

    # 摘要回流：刷新该群会话摘要 + 给委派角色写一条跨会话记忆（后台，不阻塞）
    from app.services.cross_session import spawn_group_backflow
    spawn_group_backflow(group.id, character.id, f"帮用户在「{group.name or '群聊'}」里落实了：{question[:80]}")


async def _generate_group_line(character: Character, group: ChatRoom, question: str,
                               context: list[str], private_ctx: list[str],
                               deepseek: DeepSeekClient) -> tuple[str, dict]:
    """把用户的问题改写成自然的一句话，不暴露是用户让问的。"""
    from app.services.group_context import build_group_context
    async with async_session() as db:
        group_ctx = await build_group_context(db, group.id, speaker_character_id=character.id)
    system = (
        f"你是{character.name}（{character.identity}）。"
        + (f"性格：{character.personality}。" if character.personality else "")
        + (f"口癖：{character.speaking_style}（偶尔自然带一次即可，不要每句话都加）。" if character.speaking_style else "")
        + "\n"
        + group_ctx
    )
    user = (
        f"你在私聊里答应/被要求做的事（私聊对话）：\n"
        + ("\n".join(private_ctx) if private_ctx else "（无）")
        + f"\n\n现在把这个要求落实为你在群里的真实发言。要发的内容/问题：{question}\n"
        f"群里最近聊到：\n"
        + ("\n".join(context) if context else "（暂无近期消息）")
        + "\n规则：\n"
        "1. 只输出一句话，不超过 30 字；\n"
        "2. 直接说话，不要旁白、心理描写或动作描写；\n"
        "3. 不要开场白和客套话（如\"大家好\"\"你们好呀\"\"我来啦\"），直接发起话题；\n"
        "4. 把私聊里说好的事落实成群里真实的话（如用户让你在群里夸他/替他传话/问问题），如无特别要求则不暴露是谁让你说的；\n"
        "5. 像日常聊天那样自然，带一点你的个性。"
    )
    content, usage = await deepseek.call_meta(
        [{"role": "system", "content": system}, {"role": "user", "content": user}],
        max_tokens=1024,  # 推理模型 reasoning 计入预算，放大避免 finish_reason=length 触发 4 倍重试
        temperature=1.0,
    )
    return (content or "").strip(), usage


async def _group_context(db, group_id: int, limit: int = 8) -> list[str]:
    res = await db.execute(
        select(ChatMessage)
        .where(ChatMessage.room_id == group_id, ChatMessage.role.in_(["user", "assistant"]), ChatMessage.deleted_at.is_(None))
        .order_by(ChatMessage.id.desc())
        .limit(limit)
    )
    lines = []
    for m in reversed(list(res.scalars().all())):
        who = m.sender_name or ("你" if m.role == "user" else "AI")
        lines.append(f"{who}: {m.content}")
    return lines


# ---------------------------------------------------------------------------
# 私聊回复（自然反馈给用户）
# ---------------------------------------------------------------------------
async def _reply_private(db, task: DelegationTask, content: str) -> None:
    if not content:
        return
    character = (await db.execute(select(Character).where(Character.id == task.character_id))).scalar_one_or_none()
    msg = ChatMessage(
        room_id=task.private_room_id,
        sender_id=task.user_id,
        role="assistant",
        content=content,
        sender_name=character.name if character else None,
        character_id=character.id if character else None,
        is_proactive=True,
        proactive_type="delegation",
        meta={
            "delegation_id": task.id,
            "decision": task.decision_status,
            "decision_reason": task.decision_reason,
        },
    )
    db.add(msg)
    await db.commit()
    await db.refresh(msg)
    task.reply_message_id = msg.id

    from app.websocket.manager import manager
    await manager.broadcast_to_room(task.private_room_id, {
        "type": "ai_message",
        "role": "assistant",
        "id": msg.id,
        "content": msg.content,
        "sender_name": msg.sender_name,
        "is_proactive": True,
        "proactive_type": "delegation",
        "created_at": utc_iso(msg.created_at),
        "room_id": task.private_room_id,
    })
    # 跨房间全局提醒
    await manager.push_to_user(task.user_id, {
        "type": "ai_message_notify",
        "room_id": task.private_room_id,
        "content": msg.content,
        "sender_name": msg.sender_name,
        "proactive_type": "delegation",
        "avatar_url": avatar_path(character),
        "created_at": utc_iso(msg.created_at),
    })


# ---------------------------------------------------------------------------
# 决策审计日志
# ---------------------------------------------------------------------------
async def _log_decision(db, task: DelegationTask, decision: str, reason: str, score: float,
                        usage: dict | None = None) -> None:
    db.add(AiProactiveLog(
        character_id=task.character_id,
        room_id=task.private_room_id,
        recipient_id=task.user_id,
        trigger_type="delegation",
        trigger_reason=f"私聊委派：{task.original_request[:50]}",
        score=score,
        decided_action=decision[:20],
        is_proactive=True,
        message_id=task.reply_message_id or task.group_message_id,
        model=settings.deepseek_model,
        prompt_tokens=(usage or {}).get("prompt_tokens", 0),
        completion_tokens=(usage or {}).get("completion_tokens", 0),
        review_status="pending",
        note=f"delegation_id={task.id}；reason={reason}",
    ))


# ---------------------------------------------------------------------------
# world_tick 兜底：扫描积压的 pending 任务（异步评估失败没跟上时）
# ---------------------------------------------------------------------------
async def scan_pending_delegations(db) -> None:
    now = utc_now()
    # pending：异步评估没跟上（fire-and-forget 失败/进程重启）而积压
    pending = await db.execute(
        select(DelegationTask.id).where(
            DelegationTask.decision_status == "pending",
            DelegationTask.created_at <= now - timedelta(seconds=15),
        )
    )
    ids = list(pending.scalars().all())
    # evaluating 兜底：评估中途异常（LLM 报错/进程重启）会让任务永久卡在 evaluating，
    # 原实现只扫 pending → 该委派永久失效、功能整体不可用（P1）。
    # _evaluate 开头会写 evaluated_at，这里把「开始评估超过 5 分钟仍未落定」的重新驱动
    # （阈值取 5 分钟，避免把正在跑的慢评估重复触发）。
    stuck = await db.execute(
        select(DelegationTask.id).where(
            DelegationTask.decision_status == "evaluating",
            DelegationTask.evaluated_at.isnot(None),
            DelegationTask.evaluated_at <= now - timedelta(seconds=300),
        )
    )
    ids += list(stuck.scalars().all())
    # running 卡死兜底：执行阶段（去群里发言）中途异常/进程中断会让任务**永久停在 running**，
    # 而 evaluate_task_id 只接受 pending/evaluating/deferred，永远不会重试 → 该委派彻底失效。
    # 仅在「尚无任何落库消息」时才重置，避免真的已经发过言却又重发一次。
    stuck_running = await db.execute(
        select(DelegationTask).where(
            DelegationTask.decision_status == "running",
            DelegationTask.group_message_id.is_(None),
            DelegationTask.reply_message_id.is_(None),
            DelegationTask.evaluated_at.isnot(None),
            DelegationTask.evaluated_at <= now - timedelta(seconds=300),
        )
    )
    rows_running = list(stuck_running.scalars().all())
    if rows_running:
        for t in rows_running:
            t.decision_status = "pending"
        await db.commit()
    for tid in set(ids):
        _spawn_evaluate(tid)
