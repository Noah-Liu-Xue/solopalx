"""
「我们的故事」模块 —— 多角色流水线。

消息 != 故事。生成单位是「关系事件」，不是单条消息。

流水线：
    记录员(本地规则，不调大模型) 抽取候选事件 -> 候选池(pending)
    -> 触发评审(每N轮/每天/里程碑/手动)
    -> 主编 AI(小模型) 批量评审 -> ignore / fragment / chapter
    -> 冷却 + 去重 + 每周配额 过滤
    -> 写手 AI 仅对 chapter 生成篇章
    -> 用户行为反馈 -> 动态调整主编阈值
"""
import asyncio
import json
import re
from datetime import datetime, timezone, timedelta

from sqlalchemy import update, select, func, or_, and_, delete as _delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character import Character
from app.models.chat_room import ChatRoom
from app.models.room_character import RoomCharacter
from app.models.story import StoryCandidate, StoryChapter, StoryState, StoryFeedback
from app.config import settings
from app.services.deepseek_client import DeepSeekClient
from app.utils.logger import get_logger
from app.utils.time import utc_iso, CHINA_TZ

logger = get_logger("story")


def _now_utc() -> datetime:
    """naive UTC 时间戳（写 DB / 比较用）。与落库口径一致，不依赖服务器本地时区。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


# 记录员：本地规则初筛（不调大模型，每条消息零 token 成本）
EVENT_PATTERNS: list[tuple[str, dict]] = [
    # (正则, 事件属性)
    (r"(第一次|首次|头一次|从来没|初次)", {"event_type": "第一次", "first_time": True}),
    (r"(约定|说好|拉钩|一言为定|以后每天|以后每周|以后都|保证|答应|承诺)", {"event_type": "约定", "promise": True, "relation_advance": True}),
    (r"(和好|原谅|对不起|道歉|我错了|翻篇|不吵了|和解)", {"event_type": "和解", "conflict": True, "relation_advance": True}),
    (r"(下个月|明天|下周|以后|将来|计划|打算|准备去|想去|见面|见你|来找你)", {"event_type": "共同计划", "future_plan": True}),
    (r"(好开心|太高兴|激动|感动|惊喜|爱死|想你|好想|特别|超级|泪目|破防|甜)", {"event_type": "情绪峰值", "relation_advance": True}),
]

# 明显日常闲聊的负向过滤（命中则大概率是日常）
DAILY_PATTERNS = re.compile(
    r"(吃了|吃饭|早饭|午饭|晚饭|今天天气|睡了吗|在干嘛|起床|晚安|早安|哈哈|嗯|哦|好的|知道了)"
)

# 里程碑触发：第一次叫昵称 / 吵架和好 / 约定见面 / 第100条 / 连续7天
MILESTONE_PATTERNS: list[tuple[str, str]] = [
    (r"(第一次.{0,6}(叫|喊).{0,4}(宝贝|亲爱的|老公|老婆|小名))", "第一次叫昵称"),
    (r"(吵架|闹别扭|生气|冷战).{0,12}(和好|原谅|道歉|和解)", "吵架后和好"),
    (r"(第一次|约定).{0,6}(见面|见你|来找你)", "约定见面"),
]

# 冷却 / 配额
REVIEW_INTERVAL = 20  # 每 20 轮对话评审一次
REVIEW_INTERVAL_MAX = 30
# 单次主编评审最多投喂的候选数。刻意保持 10：主编 prompt 里有「每 10 段对话最多 1 篇
# chapter」的硬约束，且推理模型会把 reasoning 计入 max_tokens，批次再大就装不下
# → 空正文 → 静默降级（见 _editor_decide 的注释）。消化积压靠「连做几批」而非「加大批次」。
REVIEW_BATCH_LIMIT = 10
# 单次评审最多连做几批：一次触发最多消化 REVIEW_BATCH_LIMIT × 该值 条候选。
# 刻意压到 3：整条流水线持有全局 LLM 信号量（_LLM_SEM=4）的一个槽位，
# 连做太多批会让单个房间长时间占坑、拖慢其他房间的记忆提取。
# 宁可「多触发几次、每次少做几批」——配额与触发频率比单次批量更公平。
MAX_BATCHES_PER_REVIEW = 3
CHAPTER_COOLDOWN_HOURS = 6  # 生成一篇后 6 小时不再自动生成
WEEKLY_CHAPTER_QUOTA = 3  # 每周最多 3 篇
# 每天最多调用主编几次。原为 2 —— 与「单批 10 条」相乘只有 20 条/天的消化能力，
# 而线上实测单房间产出可达 160+ 候选/天，必然净积压（线上 room 2 积了 299 条 pending）。
# 现在 8 × 3 批 × 10 条 = 240 条/天，能追平产出。
# 配额只在「真的触发评审」时才消耗，活跃度低的房间根本用不到，故上调只影响重度房间。
DAILY_REVIEW_QUOTA = 8
# 积压追赶：候选池堆积到该数量时，不等满 REVIEW_INTERVAL 轮就提前评审，
# 让「已经积压但最近话少」的房间也能慢慢追平。
BACKLOG_TRIGGER = 30
# 积压检查的最短消息间隔：避免每条 AI 回复都做一次 COUNT 查询。
BACKLOG_CHECK_MIN_GAP = 5
DEDUP_THRESHOLD = 0.85  # 相似度 > 0.85 视为重复

# 正在评审的房间集合：群聊里多个角色并发回复会同时触发 maybe_review，两次评审都读到
# 提交前的 story_states（last_chapter_at 还是旧值）→ 同一个候选事件被写成两篇标题相同的
# 重复故事（2026-10-08 线上实测：story_chapters 出现相隔 13~28 秒的成对同标题章节）。
# 进程内集合保证「同一房间同时只跑一次评审」；跨进程则由 _generate_chapter 的条件更新兜底。
_review_in_flight = set()  # 故意不写注解：Cython 对模块级类型化容器有坑

# 主编阈值边界（动态调整）
THRESHOLD_MIN = 4
THRESHOLD_MAX = 9

# 主编不可用时的本地兜底判定门槛（评分上界 9，口径见 _local_fallback_decision_from_dicts）
FALLBACK_CHAPTER_SCORE = 5  # >= 5 成篇（「第一次」级关系里程碑）
FALLBACK_FRAGMENT_SCORE = 2  # >= 2 记为碎片（保留待后续重估）


class StoryService:
    def __init__(self, db: AsyncSession, api_client=None):
        self.db = db
        self.deepseek = api_client or DeepSeekClient()

    # ------------------------------------------------------------------ 记录员
    async def record(self, room_id: int, user_input: str, source_message_id: int | None = None, source_type: str | None = None) -> StoryCandidate | None:
        """本地规则抽取候选事件，不调用大模型。无候选返回 None。

        source_message_id / source_type：来源血缘，记录候选事件由哪条消息抽取而来，
        供撤回/删除时精确清理派生数据。群聊消息也走此入口（群聊角色发言可由导演/委派触发）。
        """
        text = (user_input or "").strip()
        if not text or len(text) < 2:
            return None

        room = await self._get_room(room_id)
        # source_type 兜底：未显式传时按房间类型推导
        if source_type is None and room:
            source_type = room.type

        candidate = StoryCandidate(
            room_id=room_id,
            character_id=room.character_id if room else None,
            source_message_id=source_message_id,
            source_type=source_type,
            event_type="日常",
            summary=text[:120],
            keywords=json.dumps(self._keywords(text), ensure_ascii=False),
            emotion="",
        )

        for pattern, attrs in EVENT_PATTERNS:
            if re.search(pattern, text):
                candidate.event_type = attrs.get("event_type", candidate.event_type)
                candidate.first_time = candidate.first_time or attrs.get("first_time", False)
                candidate.promise = candidate.promise or attrs.get("promise", False)
                candidate.conflict = candidate.conflict or attrs.get("conflict", False)
                candidate.future_plan = candidate.future_plan or attrs.get("future_plan", False)
                candidate.relation_advance = candidate.relation_advance or attrs.get("relation_advance", False)

        # 情绪粗判
        if re.search(r"(开心|高兴|感动|惊喜|爱|想|甜|激动)", text):
            candidate.emotion = "期待" if candidate.future_plan else "开心"
        elif re.search(r"(难过|伤心|委屈|生气|烦|累|哭)", text):
            candidate.emotion = "低落"

        # 纯日常负向过滤：命中日常且无任何事件特征 -> 不入池
        if candidate.event_type == "日常" and DAILY_PATTERNS.search(text):
            return None

        self.db.add(candidate)
        await self.db.flush()
        return candidate

    def _keywords(self, text: str) -> list[str]:
        """简单中文分词近似：抽取有意义的片段作为关键词。"""
        tokens = re.findall(r"[\u4e00-\u9fa5]{2,6}", text)
        seen: list[str] = []
        for t in tokens:
            if t not in seen:
                seen.append(t)
        return seen[:8]

    # ------------------------------------------------------------------ 触发判断
    async def maybe_review(self, room_id: int, force: bool = False) -> bool:
        """判断是否触发一次主编评审。返回是否真的执行了评审。"""
        state = await self._get_or_create_state(room_id)
        state.total_message_count += 1
        state.message_count_since_review += 1

        milestone = False
        if state.total_message_count == 100:
            milestone = True
        if state.message_count_since_review >= REVIEW_INTERVAL:
            milestone = True
        # 积压追赶：候选池堆到 BACKLOG_TRIGGER 就不等满 REVIEW_INTERVAL 轮，提前评审，
        # 让「曾经话很多、最近话变少」的房间也能把积压消化掉。
        # 只在攒了几条消息后才查 COUNT（BACKLOG_CHECK_MIN_GAP），避免每条回复都查一次。
        if not milestone and state.message_count_since_review >= BACKLOG_CHECK_MIN_GAP:
            if await self._pending_count(room_id) >= BACKLOG_TRIGGER:
                milestone = True

        if not force and not milestone:
            await self.db.commit()
            return False

        # 每天主编调用配额。按「北京时间」自然日重置：
        # 服务器时区是 UTC，date.today() 会在 UTC 零点（比北京早 8 小时）提前重置「每天」额度。
        if not force:
            today = datetime.now(timezone.utc).astimezone(CHINA_TZ).date()
            if state.review_date != today:
                state.review_date = today
                state.daily_review_count = 0
            if state.daily_review_count >= DAILY_REVIEW_QUOTA:
                await self.db.commit()
                return False

        state.daily_review_count += 1
        state.message_count_since_review = 0
        state.last_review_at = _now_utc()

        try:
            reviewed = await self._run_review(room_id)
            if not reviewed:
                # 无候选事件可评审：不消耗当日主编配额
                state.daily_review_count -= 1
        except Exception as e:
            # 评审失败时不消耗配额：回滚计数，避免失败也扣减当日额度
            state.daily_review_count -= 1
            logger.warning("[story] 评审失败：%s: %s", type(e).__name__, e)
        await self.db.commit()
        return True

    # ------------------------------------------------------------------ 主编 + 写手
    async def _run_review(self, room_id: int) -> bool:
        """同房间评审互斥包装：并发触发直接跳过（在跑的那次会消化积压），避免重复成篇。"""
        if room_id in _review_in_flight:
            logger.info("[story] room=%s 评审进行中，跳过本次并发触发", room_id)
            return False
        _review_in_flight.add(room_id)
        try:
            return await self._run_review_impl(room_id)
        finally:
            _review_in_flight.discard(room_id)

    async def _run_review_impl(self, room_id: int) -> bool:
        """主编批量评审候选事件，输出 ignore / fragment / chapter，然后写手成篇。

        一次触发最多连做 MAX_BATCHES_PER_REVIEW 批（每批 REVIEW_BATCH_LIMIT 条），
        用来消化积压——否则「产出速率 > 消化速率」，候选池只增不减。
        返回是否真正执行了评审（无候选事件时返回 False，供调用方决定是否消耗配额）。
        """
        state = await self._get_or_create_state(room_id)
        room = await self._get_room(room_id)
        # 本轮已被投喂过的候选 id：主编若漏判某条（返回里没有它），它会保持 pending，
        # 下一批若不排除就会重复投喂同一条 → 白烧 token 且不推进积压。
        seen_ids: set[int] = set()
        reviewed_any = False

        for _ in range(MAX_BATCHES_PER_REVIEW):
            pending = await self._get_pending_candidates(room_id, exclude_ids=seen_ids)
            if not pending:
                break

            # 主编去重只取「当前角色」的已有故事，避免跨角色串味、也更省 token。
            # 每批重新取：本批新生成的篇章要参与下一批的去重。
            chapters = await self._get_chapters_meta(room_id, room.character_id if room else None)
            decision = await self._editor_decide(room_id, pending, chapters, state)

            for item in decision:
                try:
                    cid = int(item.get("candidate_id", 0))
                except (TypeError, ValueError):
                    # 主编偶尔返回非数字 candidate_id，跳过该条而非让整批评审失败
                    continue
                cand = next((c for c in pending if c.id == cid), None)
                if not cand:
                    continue
                action = item.get("decision", "ignore")
                if action == "ignore":
                    cand.status = "ignore"
                elif action == "fragment":
                    cand.status = "fragment"
                elif action == "chapter":
                    # 冷却/配额未过：保留 pending 待下次评审，不降级为 fragment。
                    # fragment 状态不会再进入评审，若在此处降级，重要事件会被永久丢弃。
                    if not await self._can_generate(state, item):
                        continue
                    # 去重：与已有篇章相似度 > 阈值则合并，不新开章。
                    # 注意：去重用候选事件自身的关键词（cand.keywords），
                    # 主编返回的 decision 里没有 keywords 字段，用 item.get("keywords") 恒为空会导致去重失效。
                    if await self._is_duplicate(cand, chapters):
                        cand.status = "merged"
                        continue
                    if await self._generate_chapter(room_id, cand, item, state):
                        cand.status = "chapter"
                    else:
                        cand.status = "fragment"
                else:
                    cand.status = "ignore"

            await self.db.commit()
            reviewed_any = True
            seen_ids.update(c.id for c in pending)
            if len(pending) < REVIEW_BATCH_LIMIT:
                # 这一批没取满，说明积压已清空，不必再查
                break

        return reviewed_any

    async def _editor_decide(self, room_id: int, candidates: list[StoryCandidate], chapters: list[dict], state: StoryState) -> list[dict]:
        """调用主编 AI 批量评审，返回 JSON 数组。失败时回退到本地规则判定。"""
        candidate_lines = [
            {
                "candidate_id": c.id,
                "event_type": c.event_type,
                "summary": c.summary,
                "keywords": json.loads(c.keywords) if c.keywords else [],
                "emotion": c.emotion,
                "relation_advance": c.relation_advance,
                "first_time": c.first_time,
                "promise": c.promise,
                "future_plan": c.future_plan,
            }
            for c in candidates
        ]
        existing = [{"title": ch["title"], "summary": ch["summary"], "keywords": ch["keywords"]} for ch in chapters]

        prompt = self._editor_prompt(candidate_lines, existing, state)
        try:
            raw = await self.deepseek.call(
                [{"role": "user", "content": prompt}],
                # 【修复 2026-10-03】原为 400：推理模型会先消耗 reasoning 预算，400 根本装不下
                # 「10 条候选的 JSON 数组 + 思考」，实测返回**空正文**（finish_reason=length），
                # 于是 _parse_editor_json 每次都静默降级成本地规则 → 候选几乎全被判 ignore、
                # **一篇篇章都生成不出来**（用户看到的「故事模块不能用」）。
                # 实测 1600 可稳定返回合法 JSON。max_tokens 是上限而非计费额；
                # 且原先「空正文 + 客户端 ×4 重试」反而更费 token。
                max_tokens=1600,
                temperature=0.2,
            )
            return self._parse_editor_json(raw, candidate_lines)
        except Exception as e:
            logger.warning("[story] 主编调用失败，回退本地规则：%s: %s", type(e).__name__, e)
            return self._local_fallback_decision(candidates)

    def _editor_prompt(self, candidates: list[dict], existing: list[dict], state: StoryState) -> str:
        return (
            "你是「我们的故事」的主编，负责从候选的聊天事件里挑选值得写成篇章的关系里程碑。\n"
            "判断标准：\n"
            "- 日常寒暄、吃了什么、重复闲聊 -> ignore\n"
            "- 有情绪但零散、未来可能有用 -> fragment\n"
            "- 首次、约定、和解、共同经历、强情感峰值、关系推进 -> chapter\n"
            "- 与已有故事重复 -> 只能 fragment 或 merged，不能新开章\n"
            "硬性约束：每 10 段对话最多 1 篇 chapter。\n\n"
            f"当前关系阶段阈值：{state.threshold}/10\n"
            f"最近已有故事：{json.dumps(existing, ensure_ascii=False)[:800]}\n\n"
            f"候选事件：{json.dumps(candidates, ensure_ascii=False)}\n\n"
            "只输出 JSON 数组，不要任何解释，格式如下：\n"
            '[{"candidate_id": 1, "decision": "ignore|fragment|chapter", "importance": 0-10, "novelty": 0-10, "reason": "..."}]'
        )

    def _parse_editor_json(self, raw: str, candidates: list[dict]) -> list[dict]:
        """从主编输出中稳健提取 JSON 数组。"""
        text = raw.strip()
        # 去掉可能的 markdown 代码块包裹
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
        try:
            data = json.loads(text)
            if isinstance(data, list):
                return data
        except json.JSONDecodeError:
            pass
        # 尝试提取第一个 [...] 片段
        m = re.search(r"\[.*\]", text, re.DOTALL)
        if m:
            try:
                data = json.loads(m.group(0))
                if isinstance(data, list):
                    return data
            except json.JSONDecodeError:
                pass
        return self._local_fallback_decision_from_dicts(candidates)

    def _local_fallback_decision(self, candidates: list[StoryCandidate]) -> list[dict]:
        dicts = [{"candidate_id": c.id, "event_type": c.event_type, "relation_advance": c.relation_advance,
                  "first_time": c.first_time, "promise": c.promise, "future_plan": c.future_plan} for c in candidates]
        return self._local_fallback_decision_from_dicts(dicts)

    def _local_fallback_decision_from_dicts(self, candidates: list[dict]) -> list[dict]:
        """本地规则兜底判定（主编不可用时的降级）。

        评分口径（上界 9）：first_time +3、promise/future_plan +2、relation_advance +2、
        event_type ∈ {第一次, 和解, 约定} +2。据此各事件类型的分数：
            约定 = 6（promise 2 + relation_advance 2 + 类型 2）
            第一次 = 5（first_time 3 + 类型 2）
            和解 = 4（relation_advance 2 + 类型 2）
            共同计划 / 情绪峰值 = 2（仅 relation_advance 或 future_plan）
        【修复 2026-10-05】成篇门槛由 4 上调到 5：原门槛太低，`和解`（分数 4）就能成篇，
        而「对不起/我错了/和好」在闲聊里极其常见，主编一失败（空正文/网络异常降级到本地规则）
        就批量成篇，与主编 prompt 里「每 10 段对话最多 1 篇 chapter」的约束彻底脱节。
        5 = 「第一次」级别，才是明确的关系里程碑；和解降级为 fragment（保留，不丢），
        等主编恢复后仍有机会被重新评估。
        """
        out = []
        for c in candidates:
            score = 0
            if c.get("first_time"):
                score += 3
            if c.get("promise") or c.get("future_plan"):
                score += 2
            if c.get("relation_advance"):
                score += 2
            et = c.get("event_type", "日常")
            if et in ("第一次", "和解", "约定"):
                score += 2
            decision = "chapter" if score >= FALLBACK_CHAPTER_SCORE else (
                "fragment" if score >= FALLBACK_FRAGMENT_SCORE else "ignore"
            )
            out.append({
                "candidate_id": c["candidate_id"],
                "decision": decision,
                "importance": score,
                "novelty": 1 if score >= FALLBACK_CHAPTER_SCORE else 0,
                "reason": "本地规则兜底",
            })
        return out

    # ------------------------------------------------------------------ 冷却/去重/配额
    async def _can_generate(self, state: StoryState, item: dict) -> bool:
        """冷却 + 每周配额检查。"""
        now = _now_utc()
        # 冷却：生成一篇后 6 小时不再自动生成
        if state.last_chapter_at:
            if now - state.last_chapter_at < timedelta(hours=CHAPTER_COOLDOWN_HOURS):
                return False
        # 每周配额：按北京时间自然周（周一 00:00）重置，与 review_date 的自然日口径一致
        now_china = datetime.now(CHINA_TZ)
        this_monday = now_china - timedelta(days=now_china.weekday())
        week_start_utc = this_monday.replace(hour=0, minute=0, second=0, microsecond=0) \
            .astimezone(timezone.utc).replace(tzinfo=None)
        if state.week_start is None or state.week_start < week_start_utc:
            state.week_start = week_start_utc
            state.week_chapter_count = 0
        if state.week_chapter_count >= WEEKLY_CHAPTER_QUOTA:
            return False
        return True

    async def _is_duplicate(self, cand: StoryCandidate, chapters: list[dict]) -> bool:
        """与已有篇章按关键词相似度去重。"""
        new_kws = json.loads(cand.keywords) if cand.keywords else []
        if not new_kws:
            return False
        new_set = set(new_kws)
        for ch in chapters:
            ch_kws = set(ch.get("keywords") or [])
            if not ch_kws:
                continue
            inter = new_set & ch_kws
            union = new_set | ch_kws
            if union and len(inter) / len(union) > DEDUP_THRESHOLD:
                return True
        return False

    async def _generate_chapter(self, room_id: int, cand: StoryCandidate, item: dict, state: StoryState) -> bool:
        """写手 AI 生成篇章（只在 chapter 且通过冷却/去重/配额后调用）。

        群聊候选（character_id 为空）成篇时只归属群内第一个角色（见 _target_character_ids），
        避免同一事件被复制成多篇重复故事。写手调用只发生一次，冷却/周配额也只算一次。
        """
        # 并发防线（跨进程也有效）：用条件更新原子抢占候选——UPDATE ... WHERE status='pending'。
        # 行锁保证并发的两次评审里只有一次能抢到；抢不到说明已被别的评审成篇/合并，直接放弃。
        # （不能只靠先读再判：MySQL 默认 REPEATABLE READ 下，事务快照读不到别的事务的新提交。）
        claimed = await self.db.execute(
            update(StoryCandidate)
            .where(StoryCandidate.id == cand.id, StoryCandidate.status == "pending")
            .values(status="chapter")
            .execution_options(synchronize_session=False)
        )
        if claimed.rowcount == 0:
            logger.info("[story] 候选 %s 已被其他评审抢占，跳过重复成篇", cand.id)
            return False
        # 无法去重的候选不成篇：关键词为空时 _is_duplicate 恒返回 False（无保护），
        # 等于绕过去重敞开写——线上 584 条候选里有 2 条空关键词，属于同一类隐患。
        if not (cand.keywords and json.loads(cand.keywords)):
            logger.info("[story] 候选 %s 无关键词，无法去重，降级 fragment", cand.id)
            return False

        title = self._default_title(cand)
        prompt = self._writer_prompt(cand, title)

        try:
            content = await self.deepseek.call(
                [{"role": "user", "content": prompt}],
                # 600 太小：推理模型的 reasoning 会吃掉大半预算，正文（篇章本体）会被截断成空
                max_tokens=1600,
                temperature=0.8,
            )
        except Exception as e:
            logger.warning("[story] 写手调用失败：%s: %s", type(e).__name__, e)
            return False

        content = self._strip_markdown(content)
        if not content or len(content) < 10:
            return False

        content = self._tag_ai_content(content)

        target_ids = await self._target_character_ids(room_id, cand.character_id)
        created = []
        for cid in target_ids:
            chapter_no = await self._next_chapter_no(room_id, cid)
            chapter = StoryChapter(
                room_id=room_id,
                character_id=cid,
                chapter_no=chapter_no,
                title=title[:200],
                summary=cand.summary[:500],
                content=content,
                keywords=cand.keywords,
                emotion=cand.emotion,
                event_type=cand.event_type,
                importance=int(item.get("importance", 0)),
                novelty=int(item.get("novelty", 0)),
                source_candidate_ids=json.dumps([cand.id]),
            )
            self.db.add(chapter)
            created.append(chapter)
        state.last_chapter_at = _now_utc()
        state.week_chapter_count += 1
        await self.db.flush()
        # 隐式标识需 content_id（章节 id），flush 后回填
        for chapter in created:
            chapter.ai_metadata = self._ai_metadata(chapter.id)
        await self.db.flush()
        return True

    def _writer_prompt(self, cand: StoryCandidate, title: str) -> str:
        return (
            f"请为这段关系事件写一篇短小精炼的故事篇章，标题「{title}」。\n"
            f"事件：{cand.summary}\n"
            f"关键词：{cand.keywords or ''}\n"
            f"情绪：{cand.emotion or '平静'}\n\n"
            "要求：\n"
            "用第二人称「你和我」的叙事视角，篇幅 150~300 字，像一个真实回忆，不要像 AI 流水账。\n"
            "结构：时间 -> 场景 -> 对话 -> 转折 -> 情绪 -> 一句话总结。\n"
            "只输出正文，不要标题，不要任何解释。"
        )

    def _default_title(self, cand: StoryCandidate) -> str:
        return (cand.summary[:12] + "...") if len(cand.summary) > 12 else cand.summary

    def _strip_markdown(self, text: str) -> str:
        return re.sub(r"```[a-zA-Z]*\s*", "", text).strip()

    def _tag_ai_content(self, content: str) -> str:
        """合规：AI 生成内容显式标识——在正文末尾追加「本内容由 AI 生成」。"""
        return content.rstrip() + "\n\n（本内容由 AI 生成）"

    def _ai_metadata(self, chapter_id: int) -> str:
        """合规：AI 生成内容隐式标识（写入元数据）。"""
        return json.dumps({
            "ai_generated": True,
            "service_provider": settings.app_name,
            "content_id": str(chapter_id),
            "generated_at": utc_iso(_now_utc()),
        }, ensure_ascii=False)

    # ------------------------------------------------------------------ 反馈闭环
    async def apply_feedback(self, room_id: int, chapter_id: int | None, action: str) -> None:
        """用户行为反馈 -> 调整主编阈值。正反馈降阈值(更易成篇)，负反馈升阈值(更谨慎)。

        幂等：同一章节的 favorite/edit 只记录一次，避免用户重复点击收藏/反复改标题
        时阈值被反复压低到下限。
        """
        # 章节归属校验：防止用自己房间的 id 对他人章节记反馈（删他人收藏 / 刷他人阈值）
        if chapter_id is not None:
            owner_room = (
                await self.db.execute(select(StoryChapter.room_id).where(StoryChapter.id == chapter_id))
            ).scalar_one_or_none()
            if owner_room is None or owner_room != room_id:
                return
        if action == "unfavorite" and chapter_id is not None:
            # 取消收藏：删除 favorite 记录，并恢复阈值（+1，与收藏时的 -1 抵消）
            fav = await self.db.execute(
                select(StoryFeedback).where(
                    StoryFeedback.chapter_id == chapter_id,
                    StoryFeedback.action == "favorite",
                )
            )
            row = fav.scalars().first()
            if row is not None:
                await self.db.delete(row)
                state = await self._get_or_create_state(room_id)
                state.threshold = min(THRESHOLD_MAX, state.threshold + 1)
                await self.db.commit()
            return
        if action in ("favorite", "edit") and chapter_id is not None:
            dup = await self.db.execute(
                select(StoryFeedback.id).where(
                    StoryFeedback.chapter_id == chapter_id,
                    StoryFeedback.action == action,
                )
            )
            if dup.scalar() is not None:
                # 幂等去重：该动作已记录过。但调用方可能同时有未提交改动
                # （如 edit_chapter_title 先改 ch.title 再调本方法），
                # 此处必须 commit，否则那些改动会被静默丢弃（接口仍回 200）。
                await self.db.commit()
                return
        self.db.add(StoryFeedback(room_id=room_id, chapter_id=chapter_id, action=action))
        state = await self._get_or_create_state(room_id)
        if action in ("favorite", "edit", "reread", "share"):
            state.threshold = max(THRESHOLD_MIN, state.threshold - 1)
        elif action in ("delete", "skip"):
            state.threshold = min(THRESHOLD_MAX, state.threshold + 1)
        await self.db.commit()

    async def is_favorited(self, chapter_id: int) -> bool:
        """该章节是否已被收藏（供详情页初始化收藏态）。"""
        result = await self.db.execute(
            select(StoryFeedback.id).where(
                StoryFeedback.chapter_id == chapter_id,
                StoryFeedback.action == "favorite",
            )
        )
        return result.scalar() is not None

    async def remember_now(self, room_id: int, text: str) -> StoryChapter | None:
        """用户手动「记住这段」：突破冷却/配额，立即成篇。

        群聊房（character_id 为空）只归属群内第一个角色，返回该篇作为响应。
        """
        room = await self._get_room(room_id)
        state = await self._get_or_create_state(room_id)
        cand = StoryCandidate(
            room_id=room_id,
            character_id=room.character_id if room else None,
            event_type="共同计划",
            summary=text[:120],
            keywords=json.dumps(self._keywords(text), ensure_ascii=False),
            emotion="",
            relation_advance=True,
            status="chapter",  # 手动成篇：直接标记为已消费，避免后续自动评审重复成篇
        )
        self.db.add(cand)
        await self.db.flush()

        title = self._default_title(cand)
        try:
            content = await self.deepseek.call(
                [{"role": "user", "content": self._writer_prompt(cand, title)}],
                # 同上：600 会被 reasoning 吃掉导致空正文，放大到 1600
                max_tokens=1600,
                temperature=0.8,
            )
        except Exception:
            return None
        content = self._strip_markdown(content)
        if not content:
            return None

        content = self._tag_ai_content(content)

        target_ids = await self._target_character_ids(room_id, cand.character_id)
        created = []
        for cid in target_ids:
            chapter_no = await self._next_chapter_no(room_id, cid)
            chapter = StoryChapter(
                room_id=room_id,
                character_id=cid,
                chapter_no=chapter_no,
                title=title[:200],
                summary=cand.summary[:500],
                content=content,
                keywords=cand.keywords,
                emotion=cand.emotion,
                event_type=cand.event_type,
                importance=8,
                novelty=8,
                source_candidate_ids=json.dumps([cand.id]),
            )
            self.db.add(chapter)
            created.append(chapter)
        state.last_chapter_at = _now_utc()
        await self.db.flush()
        for chapter in created:
            chapter.ai_metadata = self._ai_metadata(chapter.id)
        await self.db.commit()
        first = created[0] if created else None
        if first is not None:
            await self.db.refresh(first)
        return first

    # ------------------------------------------------------------------ 查询
    async def list_chapters(self, room_id: int) -> list[dict]:
        result = await self.db.execute(
            select(StoryChapter)
            .where(StoryChapter.room_id == room_id)
            .order_by(StoryChapter.chapter_no.asc())
        )
        chapters = list(result.scalars().all())
        return [
            {
                "id": ch.id,
                "chapter_no": ch.chapter_no,
                "title": ch.title,
                "summary": ch.summary,
                "content": ch.content,
                "keywords": json.loads(ch.keywords) if ch.keywords else [],
                "emotion": ch.emotion,
                "event_type": ch.event_type,
                "importance": ch.importance,
                "novelty": ch.novelty,
                "created_at": utc_iso(ch.created_at),
            }
            for ch in chapters
        ]

    # ------------------------------------------------------------------ 分组查询（三层结构：角色分组 -> 章节时间线 -> 章节详情）
    def _dt(self, v) -> str | None:
        # 统一带时区（UTC ISO），前端 new Date 解析后按中国时区显示，避免 naive 字符串错 8 小时
        return utc_iso(v)

    @staticmethod
    def _safe_ts(dt) -> float:
        """安全地把 naive UTC datetime 转 epoch 秒（排序用）。None 或极值归 0。"""
        if dt is None:
            return 0.0
        try:
            return dt.replace(tzinfo=timezone.utc).timestamp()
        except (OverflowError, OSError, ValueError):
            return 0.0

    def _chapter_to_dict(self, ch: StoryChapter, include_content: bool = True) -> dict:
        d = {
            "id": ch.id,
            "characterId": ch.character_id,
            "roomId": ch.room_id,
            "chapterNo": ch.chapter_no,
            "title": ch.title,
            "summary": ch.summary,
            "keywords": json.loads(ch.keywords) if ch.keywords else [],
            "emotion": ch.emotion,
            "eventType": ch.event_type,
            "importance": ch.importance,
            "novelty": ch.novelty,
            "createdAt": self._dt(ch.created_at),
        }
        if include_content:
            d["content"] = ch.content
        return d

    async def _owned_character(self, character_id: int, owner_id: int) -> Character | None:
        result = await self.db.execute(
            select(Character).where(Character.id == character_id, Character.owner_id == owner_id)
        )
        return result.scalar_one_or_none()

    async def list_story_groups(self, owner_id: int) -> list[dict]:
        """故事首页：返回用户所有角色（仅活跃角色）的分组卡片（有故事的在前，按最近更新倒序）。"""
        result = await self.db.execute(
            select(Character)
            .where(Character.owner_id == owner_id, Character.is_active == True)  # noqa: E712
            .order_by(Character.created_at.desc())
        )
        chars = list(result.scalars().all())
        if not chars:
            return []
        char_ids = [c.id for c in chars]

        count_result = await self.db.execute(
            select(StoryChapter.character_id, func.count(StoryChapter.id))
            .where(StoryChapter.character_id.in_(char_ids))
            .group_by(StoryChapter.character_id)
        )
        counts = {cid: cnt for cid, cnt in count_result.all()}

        # 只取每个角色的最新一篇：用 MAX(chapter_no) 子查询定位，避免把该角色全部章节
        # （含 content 大文本）一次性拉进内存只为找最新一篇。chapter_no 按角色递增，最大即最新。
        latest_no = (
            select(StoryChapter.character_id, func.max(StoryChapter.chapter_no).label("max_no"))
            .where(StoryChapter.character_id.in_(char_ids))
            .group_by(StoryChapter.character_id)
        ).subquery()
        latest_result = await self.db.execute(
            select(StoryChapter)
            .join(
                latest_no,
                and_(
                    StoryChapter.character_id == latest_no.c.character_id,
                    StoryChapter.chapter_no == latest_no.c.max_no,
                ),
            )
        )
        latest_map: dict[int, StoryChapter] = {}
        for ch in latest_result.scalars().all():
            # 兜底去重（chapter_no 理论上唯一，但极端情况下仍按 id 大者优先）
            if ch.character_id not in latest_map:
                latest_map[ch.character_id] = ch

        groups = []
        for c in chars:
            cnt = counts.get(c.id, 0)
            # 【修复 2026-10-03】不要再 `if cnt == 0: continue`。
            # 这个过滤让「还没有任何篇章」的角色全部消失——而前端卡片本来就实现了
            # 「0 章」分支（隐藏章数角标、显示「还没有故事」），两边口径不一致的结果是：
            # 只要一篇故事都还没生成，故事首页就**永远空白**（用户直接判定「故事模块不能用」）。
            latest = latest_map.get(c.id)
            ref_ts = latest.created_at if (latest and latest.created_at) else c.created_at
            groups.append({
                # 排序用 epoch 秒：naive datetime.timestamp() 对 datetime.min 会在部分平台抛
                # OverflowError/OSError，这里统一安全换算，None 归 0
                "_ts": self._safe_ts(ref_ts),
                "characterId": c.id,
                "name": c.name,
                "identity": c.identity,
                "avatarUrl": c.avatar_url,
                "groupTitle": c.story_group_title or f"我和{c.name}的故事",
                "chapterCount": cnt,
                "latestChapter": {
                    "id": latest.id,
                    "chapterNo": latest.chapter_no,
                    "title": latest.title,
                    "createdAt": self._dt(latest.created_at),
                } if latest else None,
                "lastUpdatedAt": self._dt(ref_ts),
            })

        groups.sort(key=lambda g: -g["_ts"])
        for g in groups:
            g.pop("_ts", None)
        return groups

    async def get_group(self, character_id: int, owner_id: int) -> dict | None:
        """角色故事页头：返回角色信息 + 分组标题 + 章节数。"""
        char = await self._owned_character(character_id, owner_id)
        if not char:
            return None
        cnt_result = await self.db.execute(
            select(func.count(StoryChapter.id)).where(StoryChapter.character_id == character_id)
        )
        cnt = cnt_result.scalar() or 0
        return {
            "characterId": char.id,
            "name": char.name,
            "identity": char.identity,
            "avatarUrl": char.avatar_url,
            "groupTitle": char.story_group_title or f"我和{char.name}的故事",
            "chapterCount": cnt,
        }

    async def list_chapters_by_character(self, character_id: int, owner_id: int) -> list[dict] | None:
        """角色故事页：只查该角色的章节，按章节号倒序（最新的在前）。"""
        char = await self._owned_character(character_id, owner_id)
        if not char:
            return None
        q = select(StoryChapter).where(StoryChapter.character_id == character_id)
        # 兜底：兼容早期 character_id 为空的章节（按角色私聊房间回填）
        room_result = await self.db.execute(
            select(ChatRoom.id).where(ChatRoom.character_id == character_id, ChatRoom.type == "private")
        )
        room_id = room_result.scalar()
        if room_id is not None:
            q = select(StoryChapter).where(
                (StoryChapter.character_id == character_id)
                | ((StoryChapter.character_id.is_(None)) & (StoryChapter.room_id == room_id))
            )
        q = q.order_by(StoryChapter.chapter_no.desc())
        result = await self.db.execute(q)
        chapters = list(result.scalars().all())
        return [self._chapter_to_dict(ch, include_content=False) for ch in chapters]

    async def get_owned_chapter(self, character_id: int, chapter_id: int, owner_id: int) -> StoryChapter | None:
        """章节详情：校验章节属于该用户拥有的角色。"""
        result = await self.db.execute(
            select(StoryChapter)
            .join(Character, Character.id == StoryChapter.character_id)
            .where(
                StoryChapter.id == chapter_id,
                StoryChapter.character_id == character_id,
                Character.owner_id == owner_id,
            )
        )
        return result.scalar_one_or_none()

    async def update_group_title(self, character_id: int, owner_id: int, title: str) -> bool:
        char = await self._owned_character(character_id, owner_id)
        if not char:
            return False
        char.story_group_title = title[:100] if title else None
        await self.db.commit()
        return True

    async def delete_chapter(self, chapter_id: int, room_id: int) -> bool:
        result = await self.db.execute(select(StoryChapter).where(StoryChapter.id == chapter_id))
        ch = result.scalar_one_or_none()
        if not ch or ch.room_id != room_id:
            return False
        # 反馈闭环：删除是负反馈（升阈值）。
        # 【修复 2026-10-03】必须在**删除之前**调用 apply_feedback——它内部要按 chapter_id
        # 反查所属房间做归属校验，章节删掉（flush 后）就查不到，会直接 return，
        # 导致「删章节」这个负反馈永远不入账、主编阈值不会被上调（原实现顺序反了）。
        await self.apply_feedback(room_id, chapter_id, "delete")
        await self.db.delete(ch)
        # story_feedback.chapter_id 是**无外键的裸 Integer**，删篇章不会级联，
        # 不清就会留下永远指向不存在章节的孤儿行（线上实测有这类残留）。
        await self.db.execute(_delete(StoryFeedback).where(StoryFeedback.chapter_id == chapter_id))
        await self.db.commit()
        return True

    async def delete_owned_chapter(self, character_id: int, chapter_id: int, owner_id: int) -> bool:
        """按「角色归属」删除章节（story-groups 路由用）。

        与 delete_chapter 的区别：后者按 room_id 校验，是「按房间」维度的路由（`/rooms/{id}/stories`）
        的口径。角色维度的路由必须沿用 get_owned_chapter 的归属判断（章节属于该角色、且角色属于该用户），
        否则两条路由会出现两套归属规则（历史上曾把一个章节的 room_id 传进 delete_chapter，
        看着能删、其实归属校验早已形同虚设）。
        """
        ch = await self.get_owned_chapter(character_id, chapter_id, owner_id)
        if ch is None:
            return False
        return await self.delete_chapter(chapter_id, ch.room_id)

    async def clear_all(self, room_id: int) -> int:
        """清空某房间的所有故事篇章、候选事件与关联反馈。返回删除的篇章数。"""
        result = await self.db.execute(
            select(StoryChapter).where(StoryChapter.room_id == room_id)
        )
        chapters = list(result.scalars().all())
        for ch in chapters:
            await self.db.delete(ch)
        # 一并清空候选池（pending/fragment/ignore 等）
        result2 = await self.db.execute(
            select(StoryCandidate).where(StoryCandidate.room_id == room_id)
        )
        for c in result2.scalars().all():
            await self.db.delete(c)
        # 篇章已清空 → 该房间的反馈行全部成为孤儿（chapter_id 无外键），一并清掉。
        # 【修复 2026-10-05】原实现只删篇章与候选，story_feedback 完全没碰。
        await self.db.execute(_delete(StoryFeedback).where(StoryFeedback.room_id == room_id))
        await self.db.commit()
        return len(chapters)

    async def delete_character_stories(self, character_id: int, owner_id: int) -> int | None:
        """删除某角色的所有故事篇章、候选事件与关联反馈。

        返回删除的篇章数；角色不存在返回 None。群聊成篇会把同一篇写进群内多个角色，
        这里只按 character_id 清理该角色名下的篇章，不影响其他角色。

        兜底兼容早期 character_id 为 NULL 的旧数据：按该角色的私聊房间回填清理。
        """
        char = await self._owned_character(character_id, owner_id)
        if not char:
            return None

        room_result = await self.db.execute(
            select(ChatRoom.id).where(ChatRoom.character_id == character_id, ChatRoom.type == "private")
        )
        room_id = room_result.scalar()

        chapter_cond = StoryChapter.character_id == character_id
        if room_id is not None:
            chapter_cond = or_(
                StoryChapter.character_id == character_id,
                and_(StoryChapter.character_id.is_(None), StoryChapter.room_id == room_id),
            )
        chapters_result = await self.db.execute(select(StoryChapter).where(chapter_cond))
        chapters = list(chapters_result.scalars().all())
        chapter_ids = [ch.id for ch in chapters]
        for ch in chapters:
            await self.db.delete(ch)

        # 群聊房的候选 character_id 为 NULL（记录员落库时群房没有绑定角色），
        # 所以单纯按 character_id 删除**永远匹配不到群房候选**——用户「清空该角色的故事」
        # 之后，该群房里的旧候选还会被主编写成新篇章、挂回这个角色名下。
        # 归属口径与 _target_character_ids 完全一致：群聊成篇只写给群内**第一个**角色
        # （按 RoomCharacter.id 升序），所以「本角色是某群首个成员」的群房候选属于本角色。
        member_room_ids = list(
            (
                await self.db.execute(
                    select(RoomCharacter.room_id).where(RoomCharacter.character_id == character_id)
                )
            ).scalars().all()
        )
        first_member_room_ids: list[int] = []
        if member_room_ids:
            first_rows = (
                await self.db.execute(
                    select(RoomCharacter.room_id, func.min(RoomCharacter.id))
                    .where(RoomCharacter.room_id.in_(member_room_ids))
                    .group_by(RoomCharacter.room_id)
                )
            ).all()
            owners = (
                await self.db.execute(
                    select(RoomCharacter.room_id, RoomCharacter.character_id).where(
                        RoomCharacter.id.in_([mid for _, mid in first_rows])
                    )
                )
            ).all()
            first_member_room_ids = [rid for rid, cid in owners if cid == character_id]

        cand_conds = [StoryCandidate.character_id == character_id]
        if room_id is not None:
            cand_conds.append(
                and_(StoryCandidate.character_id.is_(None), StoryCandidate.room_id == room_id)
            )
        if first_member_room_ids:
            cand_conds.append(
                and_(
                    StoryCandidate.character_id.is_(None),
                    StoryCandidate.room_id.in_(first_member_room_ids),
                )
            )
        cands_result = await self.db.execute(select(StoryCandidate).where(or_(*cand_conds)))
        for c in cands_result.scalars().all():
            await self.db.delete(c)

        # 反馈清理：story_feedback.chapter_id 是没有外键的裸 Integer，删篇章不会级联。
        # 这里按「本次删掉的篇章」+「该角色私聊房」两个口径清理，顺带收掉历史遗留的孤儿行。
        # 【修复 2026-10-05】原实现把这段包在 `if chapters:` 里，篇章为空时就完全不清理。
        fb_conds = []
        if chapter_ids:
            fb_conds.append(StoryFeedback.chapter_id.in_(chapter_ids))
        if room_id is not None:
            fb_conds.append(StoryFeedback.room_id == room_id)
        if fb_conds:
            await self.db.execute(_delete(StoryFeedback).where(or_(*fb_conds)))

        await self.db.commit()
        return len(chapters)

    async def edit_chapter_title(self, chapter_id: int, room_id: int, title: str) -> bool:
        result = await self.db.execute(select(StoryChapter).where(StoryChapter.id == chapter_id))
        ch = result.scalar_one_or_none()
        if not ch or ch.room_id != room_id:
            return False
        ch.title = title[:200]
        await self.db.flush()
        # 反馈闭环：编辑标题是正反馈（降阈值）。apply_feedback 内部 commit。
        await self.apply_feedback(room_id, chapter_id, "edit")
        return True

    # ------------------------------------------------------------------ 内部辅助
    async def _get_room(self, room_id: int) -> ChatRoom | None:
        result = await self.db.execute(select(ChatRoom).where(ChatRoom.id == room_id))
        return result.scalar_one_or_none()

    async def _get_or_create_state(self, room_id: int) -> StoryState:
        result = await self.db.execute(select(StoryState).where(StoryState.room_id == room_id))
        state = result.scalar_one_or_none()
        if not state:
            state = StoryState(room_id=room_id)
            self.db.add(state)
            try:
                await self.db.flush()
            except IntegrityError:
                # 【修复 2026-10-03】story_states.room_id 有唯一约束。并发的两条消息会同时
                # 判定「state 不存在」并各自 INSERT，后者撞唯一键 → 整条流水线异常。
                # 这里回滚后重新读取已存在的那行。
                await self.db.rollback()
                result = await self.db.execute(select(StoryState).where(StoryState.room_id == room_id))
                state = result.scalar_one_or_none()
                if state is None:
                    raise
        return state

    async def _pending_count(self, room_id: int) -> int:
        """该房间 pending 候选数量（走 idx_candidate_room_status 索引）。"""
        return int(
            (
                await self.db.execute(
                    select(func.count())
                    .select_from(StoryCandidate)
                    .where(StoryCandidate.room_id == room_id, StoryCandidate.status == "pending")
                )
            ).scalar()
            or 0
        )

    async def _get_pending_candidates(
        self,
        room_id: int,
        exclude_ids: set[int] | None = None,
        limit: int | None = None,
    ) -> list[StoryCandidate]:
        # 【修复 2026-10-03】改为**按时间正序（最旧优先）**取候选。
        # 原实现 `created_at.desc() + limit 10` 每次都只看「最新的 10 条」，
        # 于是积压超过 10 条后，较早的候选**永远进不了评审窗口**（永久卡 pending），
        # 而且成篇顺序会倒挂。正序既能消化积压，也保证篇章按发生顺序生成。
        # exclude_ids：本轮已投喂过的候选，防止主编漏判时同一批被反复投喂。
        stmt = select(StoryCandidate).where(
            StoryCandidate.room_id == room_id, StoryCandidate.status == "pending"
        )
        if exclude_ids:
            stmt = stmt.where(StoryCandidate.id.notin_(exclude_ids))
        result = await self.db.execute(
            stmt.order_by(StoryCandidate.id.asc()).limit(limit or REVIEW_BATCH_LIMIT)
        )
        return list(result.scalars().all())

    async def _get_chapters_meta(self, room_id: int, character_id: int | None = None) -> list[dict]:
        """取章节元信息供主编去重。character_id 传入时只取该角色的章节
        （含 character_id 为 NULL 的旧数据，避免老章节漏判导致重复成篇）。

        只取去重需要的三列（title/summary/keywords），并按章节号倒序取最近 50 篇——
        去重只需与「近期的故事」比对，不必把全量正文拉进内存。"""
        # 去重索引的作用域（2026-10-08 复查修正）：
        #  · 私聊房（character_id 有值）→ **按角色跨房间**取：故事是角色的记忆，同一角色在
        #    别的房间写过的内容必须参与去重，否则同一事件会在不同房间重复成篇；
        #    同时保留本房间 character_id 为 NULL 的旧数据（历史章节无归属）。
        #  · 群聊房（character_id 为 None）→ 只看本房间（群事件只归群内第一个角色）。
        if character_id is not None:
            conds = [or_(
                StoryChapter.character_id == character_id,
                and_(StoryChapter.character_id.is_(None), StoryChapter.room_id == room_id),
            )]
        else:
            conds = [StoryChapter.room_id == room_id]
        result = await self.db.execute(
            select(StoryChapter.title, StoryChapter.summary, StoryChapter.keywords)
            .where(*conds)
            .order_by(StoryChapter.chapter_no.desc())
            .limit(50)
        )
        return [
            {
                "title": title,
                "summary": summary,
                "keywords": json.loads(keywords) if keywords else [],
            }
            for title, summary, keywords in result.all()
        ]

    async def _target_character_ids(self, room_id: int, character_id: int | None) -> list[int | None]:
        """成篇归属的角色列表：私聊=该角色；群聊(character_id 为空)=群内第一个角色。

        修复「群聊故事重复」：原实现把群聊成篇写进群内**所有**角色，导致同一事件在
        阿岚/苏晚/小满名下各出现一篇内容相同的故事（用户看到三份重复）。改为只归属
        群内第一个角色（按 RoomCharacter.id 升序），去重且不产生孤儿。
        """
        if character_id is not None:
            return [character_id]
        result = await self.db.execute(
            select(RoomCharacter.character_id)
            .where(RoomCharacter.room_id == room_id)
            .order_by(RoomCharacter.id.asc())
            .limit(1)
        )
        first = result.scalar_one_or_none()
        if first is None:
            return [None]  # 兜底：群聊无角色时保留原行为，避免丢故事
        return [first]

    async def _next_chapter_no(self, room_id: int, character_id: int | None = None) -> int:
        """下一个章节号。按角色全局计数（跨房间连续），否则同一角色在私聊房和群聊房
        各自从 1 开始，出现「两个第一章」。character_id 为空（群聊无角色兜底）时退化为按房间计数。"""
        if character_id is not None:
            result = await self.db.execute(
                select(func.max(StoryChapter.chapter_no)).where(StoryChapter.character_id == character_id)
            )
        else:
            result = await self.db.execute(
                select(func.max(StoryChapter.chapter_no)).where(StoryChapter.room_id == room_id)
            )
        current = result.scalar()
        return (current or 0) + 1
