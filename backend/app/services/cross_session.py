"""私聊/群聊「分层互通」：记忆跟着角色走，但按场合隔离可见性。

分层原则：
- 存储层：消息统一在 chat_messages，按 room_id 隔离（既有）；
- 记忆层：跨会话共享「角色全局记忆（RoleMemory）+ 会话语义摘要 + 群列表/成员摘要」；
- **可见性层（2026-10-05 新增，拟真隔离）**：
  * `private` —— 私聊里发生的事，只有当事角色自己知道，**绝不进入任何群聊 prompt**；
  * `public`  —— 群里公开说过/发生过的事，跟着角色走，私聊里、别的群里都能回忆；
  * 同一条事实先在私聊说、后在群里说 → 升级为 public（只升不降）。
  这样「私聊说过的在群里想不起」被修好，同时「私聊内容串台到群里」被堵住。
- 上下文层：私聊、群聊的原始消息严格隔离，Prompt 里只注入摘要而非原文；
- 跨会话：通过本模块按需读取，读取一律由调用方（chat_service）在**已确定房间归属**的
  上下文里进行，本模块自身不再暴露带 user_id 的「Tool 入口」。

对外接口（供 Prompt 组装与委派回流使用）：
- build_role_memories / build_group_shared_memories / build_my_groups_summary（Prompt 注入片段）
- add_role_memory / delete_role_memory_by_content（角色全局记忆写入与清理）
- spawn_group_backflow（群内发言后回流：滚动摘要 + 角色记忆）
- backfill_group_events(_task)（兜底补扫群事件）

【2026-10-05 清理】原先预留的「对外工具」`list_my_groups` / `get_group_members` /
`search_my_memory` 及其私有权限校验 `_is_member` 自始至终**无任何调用方**，已整体删除
（连带清掉只被它们使用的 `GroupMember` / `Memory` / `load_group_members` 导入）。
若将来要挂到函数调用/Tool 框架，请重新实现并**复用调用方已有的房间归属校验**，
不要在本模块里重复一套权限逻辑。
"""
import asyncio
import hashlib
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, func, or_, case

from app.models.chat_room import ChatRoom
from app.models.character import Character
from app.models.message import ChatMessage
from app.models.room_character import RoomCharacter
from app.models.role_memory import RoleMemory
from app.utils.logger import get_logger

logger = get_logger("cross_session")

# 记忆召回候选池：候选要远多于最终注入条数，否则「后来写的一堆小事会把关键的群里事件
# 顶出窗口」——这是「明明经历过却想不起来」的直接原因。
RECALL_CANDIDATES = 60
# 「话题命中」预筛的额外上限：话题相关的老记忆不受「最新 60 条」时间窗限制，单独放一个池子。
# 这是「明明经历过却想不起来」的正面解法——见 build_role_memories 里候选池并集的说明。
RECALL_TOPIC_LIMIT = 120
# 群聊「公开记忆」扫描上限（每个角色）：既用于打分，也用于统计「一条记忆被几个角色拥有」。
# 群记忆库通常只有几十~几百条，全量扫描开销极小；上限只是防御性的（防个别人物被灌爆）。
GROUP_SCAN_LIMIT = 500
# 记忆可见性取值（与 models/role_memory.py 的注释保持同一口径）
VIS_PRIVATE = "private"
VIS_PUBLIC = "public"


def _utc_now_naive() -> datetime:
    """当前 UTC 时间的 naive 形式（与 task_queue.utc_now 同口径，见项目铁律 1）。

    这里内联实现而不 import task_queue，避免服务层之间多一条导入依赖。
    """
    return datetime.now(timezone.utc).replace(tzinfo=None)

# 后台任务强引用集合。
# asyncio.create_task 只保留弱引用，若不自己持有，任务可能在某个 await 间隙被 GC 回收而
# 静默中断（Python 官方明确提示的风险）——表现为「群事件补扫/摘要回流偶尔不执行」。
_BG_TASKS: set[asyncio.Task] = set()


def _spawn(coro) -> asyncio.Task:
    """创建后台任务并持有强引用，完成时自动移除。"""
    task = asyncio.create_task(coro)
    _BG_TASKS.add(task)
    task.add_done_callback(_BG_TASKS.discard)
    return task


# ---------------------------------------------------------------------------
# 记忆文本归一化与近似去重
# ---------------------------------------------------------------------------
_PUNCT_RE = re.compile(r"[\s，。、；：！？…～·,.!?;:\"'“”‘’（）()\[\]【】—\-]+")


# 记忆文本里可能带的「来源前缀」：LLM 按 prompt 要求常写成「群里…」「用户…」，去重时要剥掉。
_MEM_PREFIXES = ("群里", "用户", "角色", "AI角色")


def _norm_memory_text(text: str) -> str:
    """归一化记忆文本用于比较：去掉标点/空白/无意义前后缀。

    ⚠️ 前缀剥离必须**循环到稳定**（2026-10-05 修）。
    旧实现只剥一轮、且按固定顺序，于是「用户群里说他想去上海」剥完变成
    「群里说他想去上海」仍带前缀——归一化结果不唯一。后果很实在：
    `content_fingerprint()` 用归一化文本算 MD5，而 DB 里存的是
    `content_fingerprint(原文)`，两边对不上 → `_find_duplicate_role_memory` 的第一级
    「content_hash 精确命中（走唯一索引，最快）」**永远查不到**，每次都退化到
    「扫最近 60 行 + 跑本地向量」。数据没错，但白烧 CPU，且 60 行窗口外的重复拦不住。
    """
    s = _PUNCT_RE.sub("", (text or "").strip())
    changed = True
    while changed and s:
        changed = False
        for prefix in _MEM_PREFIXES:
            if s.startswith(prefix):
                s = s[len(prefix):]
                changed = True
    return s


def _similar(a: str, b: str) -> float:
    """0~1 相似度：短文本用「包含关系」判定，长文本用 2-gram Dice 系数。

    本地计算、零额外依赖：只用来拦「换了几个字/顺序的同一件事」，
    避免近似重复行把上限额度吃掉（历史上角色记忆按内容全等去重，重复率很高）。
    """
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if len(a) >= 6 and (a in b or b in a):
        return 0.95
    if len(a) < 4 or len(b) < 4:
        return 0.0
    ga = {a[i:i + 2] for i in range(len(a) - 1)}
    gb = {b[i:i + 2] for i in range(len(b) - 1)}
    if not ga or not gb:
        return 0.0
    return 2 * len(ga & gb) / (len(ga) + len(gb))


SIMILARITY_THRESHOLD = 0.72
# 语义相似度判定阈值（远程序列向量/本地哈希向量）：低于它不作为「同一件事」合并
EMBEDDING_MERGE_THRESHOLD = 0.86
# 话题相关性的满分权重（与原实现 min(hits,4)*0.9 的封顶值一致：4×0.9 = 3.6）
RELEVANCE_WEIGHT = 3.6


def content_fingerprint(text: str) -> str:
    """内容指纹：归一化文本的 MD5（与 DB 唯一索引 uk_role_mem_char_hash 配套）。

    应用层用它做「同角色 + 同内容」的幂等插入；历史数据的 NULL 由 migrate.py 回填。
    """
    return hashlib.md5(_norm_memory_text(text).encode("utf-8")).hexdigest()


async def _find_duplicate_role_memory(
    db, character_id: int, normalized: str, candidate_limit: int = RECALL_CANDIDATES
) -> RoleMemory | None:
    """找到与本条内容重复的既有记忆；找不到返回 None。

    三级判定，逐级放宽（这是「同一件事被反复提到」不再吃掉注入额度的关键）：
    1. 指纹精确命中（走 content_hash，DB 有唯一索引，最快）；
    2. 归一化文本全等 / 2-gram Dice ≥ SIMILARITY_THRESHOLD（本地、零成本）；
    3. 向量语义相似（memory_embedding 远程可用时；否则本地哈希向量），阈值 EMBEDDING_MERGE_THRESHOLD。
    """
    exact = (
        await db.execute(
            select(RoleMemory).where(
                RoleMemory.character_id == character_id,
                RoleMemory.content_hash == content_fingerprint(normalized),
            ).limit(1)
        )
    ).scalar_one_or_none()
    if exact is not None:
        return exact

    rows = (
        await db.execute(
            select(RoleMemory).where(RoleMemory.character_id == character_id)
            .order_by(RoleMemory.id.desc()).limit(candidate_limit)
        )
    ).scalars().all()
    for row in rows:
        other = _norm_memory_text(row.content)
        if not other:
            continue
        if other == normalized or _similar(normalized, other) >= SIMILARITY_THRESHOLD:
            return row

    # 第 3 级：语义向量（同义改写，如「去上海出差」vs「去上海」）。
    # 【修复 2026-10-03】原实现在循环里逐行调用 memory_embedding.similarity —— 远程 embedding
    # 启用时每行至少 1 次 HTTP（最多 20 行 = 20 次请求），"写一条记忆" 就放大成几十次网络调用。
    # 改为复用 _embedding_sims 的批量实现：topic 向量 + 全部候选向量各取一次。
    try:
        texts = [_norm_memory_text(r.content) for r in rows]
        sims = await _embedding_sims(normalized, texts)
        if sims:
            best: RoleMemory | None = None
            best_sim = 0.0
            for row, sim in zip(rows, sims):
                if sim > best_sim:
                    best, best_sim = row, sim
            if best is not None and best_sim >= EMBEDDING_MERGE_THRESHOLD:
                return best
    except Exception as e:  # 向量模块缺失/异常时完全不影响写入
        logger.debug("[memory] 语义去重跳过：%s: %s", type(e).__name__, e)
    return None


# ---------------------------------------------------------------------------
# 角色全局记忆
# ---------------------------------------------------------------------------
async def add_role_memory(
    db, character_id: int, room_id: int | None, content: str, importance: int = 3,
    source_id: int | None = None, source_type: str | None = None,
    visibility: str | None = None,
) -> bool:
    """给角色写一条跨会话记忆（幂等）。

    可见性（拟真隔离，详见 models/role_memory.py::visibility）：
    - 不显式传 visibility 时按 source_type 推导：'group' → public，其余 → private。
      这样即使某个调用方忘了传，口径也不会错（群里的事就是公开的）。
    - 命中重复记忆时**只升不降**：私聊说过的事后来在群里公开说了 → 升级为 public。
      反向（public 被私聊重复提到）永不降级——已经在公开场合说过的事收不回来。

    去重升级：content_hash 精确 → 归一化全等 → 2-gram 近似 → 语义向量。
    命中重复时不丢弃：抬高 importance、补全 room_id/source 血缘、**刷新 last_seen_at**
    （否则被反复提起的事会因为 created_at 太旧而在时间衰减里被挤出去）。
    并发安全：唯一索引 uk_role_mem_char_hash 兜底，撞键时回查并合并；真正新增则重新尝试一次。
    返回 True 表示新增，False 表示合并到已有记忆。
    """
    content = (content or "").strip()
    if not content:
        return False
    norm = _norm_memory_text(content)
    if not norm:
        return False
    if visibility is None:
        visibility = "public" if source_type == "group" else "private"
    visibility = "public" if visibility == "public" else "private"
    fingerprint = content_fingerprint(content)

    async def _merge(row: RoleMemory) -> None:
        if importance > (row.importance or 0):
            row.importance = importance
        if row.room_id is None and room_id is not None:
            row.room_id = room_id
        if row.content_hash is None:
            row.content_hash = fingerprint
        if row.visibility is None:
            row.visibility = visibility
        elif visibility == "public" and row.visibility != "public":
            # 同一件事后来在群里公开说了 → 升级；反向不降级
            row.visibility = "public"
        row.last_seen_at = _utc_now_naive()
        await db.commit()

    dup = await _find_duplicate_role_memory(db, character_id, norm)
    if dup is not None:
        await _merge(dup)
        return False

    from sqlalchemy.exc import IntegrityError

    for attempt in range(2):
        db.add(RoleMemory(
            character_id=character_id, room_id=room_id, content=content, importance=importance,
            source_id=source_id, source_type=source_type, content_hash=fingerprint,
            visibility=visibility, last_seen_at=_utc_now_naive(),
        ))
        try:
            await db.commit()
            return True
        except IntegrityError:
            # 并发插入同一件事：回滚后回查并合并（唯一索引保证只有一个赢家）
            await db.rollback()
            winner = (
                await db.execute(
                    select(RoleMemory).where(
                        RoleMemory.character_id == character_id,
                        RoleMemory.content_hash == fingerprint,
                    ).limit(1)
                )
            ).scalar_one_or_none()
            if winner is not None:
                await _merge(winner)
                return False
            if attempt == 1:
                logger.warning("[memory] 角色 %s 记忆写入冲突且回查失败，放弃本条", character_id)
                return False
    return False


async def delete_role_memory_by_content(db, character_id: int, contents: list[str]) -> int:
    """按内容精确删除角色的跨会话记忆（撤回/删除消息时清理已提取的事实）。返回删除条数。"""
    cleaned = [c.strip() for c in contents if c and c.strip()]
    if not cleaned:
        return 0
    rows = (
        await db.execute(
            select(RoleMemory).where(
                RoleMemory.character_id == character_id,
                RoleMemory.content.in_(cleaned),
            )
        )
    ).scalars().all()
    for r in rows:
        await db.delete(r)
    if rows:
        await db.commit()
    return len(rows)


def _parse_keywords(*texts: str | None, max_n: int = 24) -> list[str]:
    """从当前话题文本里抽关键词（2~4 字切分 + 去停用词），用于记忆相关性打分。

    不引入分词依赖：中文按 2 字滑窗做粗粒度匹配，配合下面的打分权重已经足够把
    「正在聊的这件事」相关的记忆顶上来——这是「只记得一部分」的直接解法。
    """
    stop = {
        "我们", "你们", "他们", "什么", "怎么", "这个", "那个", "一下", "现在", "今天",
        "明天", "可以", "是不是", "真的", "就是", "然后", "因为", "所以", "感觉", "觉得",
    }
    blob = " ".join(t for t in texts if t)
    if not blob.strip():
        return []
    words: list[str] = []
    for seg in re.findall(r"[\u4e00-\u9fff]{2,}|[A-Za-z0-9]{2,}", blob):
        if seg in stop:
            continue
        if len(seg) <= 4:
            words.append(seg)
            continue
        for i in range(0, len(seg) - 1, 2):
            w = seg[i:i + 2]
            if w and w not in stop:
                words.append(w)
        if len(words) >= max_n * 2:
            break
    seen: set[str] = set()
    out: list[str] = []
    for w in words:
        if w not in seen:
            seen.add(w)
            out.append(w)
        if len(out) >= max_n:
            break
    return out


def _escape_like(text: str) -> str:
    """转义 LIKE 通配符（\\ % _），避免话题里的这些字符把预筛变成「全表命中」。"""
    return (text or "").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _recall_score(content: str, norm: str, keywords: list[str], importance: int, ts: datetime | None, now: datetime) -> float:
    """记忆召回打分：相关性 > 重要度 > 新鲜度（时间衰减，避免老记忆被永久挤出）。

    ts 传「最近一次被提起的时间」（RoleMemory.last_seen_at），回退 created_at：
    被反复提起的事会不断刷新时间分，不会因为首次记录太久远而被衰减掉。
    """
    score = 0.0
    if keywords:
        hits = sum(1 for k in keywords if k in norm)
        # 相关性按「命中**比例**」给分，而不是「命中 4 个就封顶」。
        # 【2026-10-05 修，有实测数据支撑】话题关键词常有 10~24 个，命中 13 个与命中 4 个是
        # 完全不同的相关度；旧的 min(hits,4)*0.9 让两者都拿满 3.6，于是「完全对上号」的老记忆
        # 会被更近的无关记忆挤掉。实测（角色 2、旧 60 条窗口外的 id=272 作话题）：
        #   目标记忆 13/14 命中 → 5.78（排第 7，被挤出注入窗口）
        #   几条 4/14 命中     → 5.93~6.06（靠 importance + 新鲜度排前面）
        # 改为按比例后，同一批数据里目标记忆升到第 1。分母 max(3, min(len(keywords), 8))：
        # 命中 8 个（或关键词本来就很少时全部命中）即满分，避免长话题把任何记忆都压到接近 0。
        ratio = min(1.0, hits / max(3, min(len(keywords), 8)))
        score += RELEVANCE_WEIGHT * ratio
    score += float(importance or 3) * 0.35   # 重要度：3 → 1.05，5 → 1.75
    if ts is not None:
        ts_aware = ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
        age_days = max(0.0, (now - ts_aware).total_seconds() / 86400.0)
        # 半衰期 3 天：刚在群里发生的事天然排前，30 天前的仍保留存在感
        score += 1.2 * (0.5 ** (age_days / 3.0))
    return score


async def _embedding_sims(topic: str, texts: list[str]) -> list[float] | None:
    """一次批量算「话题 ⟷ 每条文本」的余弦相似度（远程启用时只发 1 次 HTTP）。

    远程未配置/失败：返回 None（调用方回退到纯关键词排序）。
    与逐对调用 memory_embedding.similarity 相比，这里把 topic 向量与全部候选向量
    各取一次，避免「20 条候选 = 20 次远程请求」。
    """
    topic = (topic or "").strip()
    if not topic or not texts:
        return None
    try:
        from app.services import memory_embedding

        if memory_embedding.is_remote_enabled():
            vectors = await memory_embedding.embed_remote([topic, *texts])
            if vectors and len(vectors) == len(texts) + 1:
                tv, cvs = vectors[0], vectors[1:]
                return [memory_embedding.cosine(tv, v) for v in cvs]
        # 本地向量：纯 CPU 计算，无网络
        tv = memory_embedding.embed_sync(topic)
        return [memory_embedding.cosine(tv, memory_embedding.embed_sync(t)) for t in texts]
    except Exception as e:
        logger.debug("[memory] 语义相似度计算跳过：%s: %s", type(e).__name__, e)
        return None


async def _embedding_vectors(texts: list[str]) -> list | None:
    """一次批量取「每条文本」的向量（远程启用时只 1 次 HTTP）；失败返回 None。

    与 _embedding_sims 的区别：后者算的是「话题 ⟷ 每条文本」的相似度，这里只取向量本体，
    供调用方在循环里做**本地** cosine —— 避免「去重循环里逐条发 HTTP」。
    """
    if not texts:
        return None
    try:
        from app.services import memory_embedding

        if memory_embedding.is_remote_enabled():
            vectors = await memory_embedding.embed_remote(list(texts))
            if vectors and len(vectors) == len(texts):
                return list(vectors)
        return [memory_embedding.embed_sync(t) for t in texts]
    except Exception as e:
        logger.debug("[memory] 向量批量计算跳过：%s: %s", type(e).__name__, e)
        return None


async def build_role_memories(
    db, character_id: int, limit: int = 5, room_id: int | None = None,
    topic: str | None = None, extra_topic: str | None = None,
    visibility: str | None = None,
) -> str | None:
    """Prompt 注入片段：该角色记得的全局记忆。

    与旧实现（按 importance + created_at 倒序直接截断）的区别：
    1. 候选池 = 「最新 RECALL_CANDIDATES 条」∪「话题命中的记忆（SQL 关键词预筛）」∪
       「重要度最高的 RECALL_CANDIDATES 条」——既避免「后来写的一堆小事把关键的群里事件
       顶出窗口」，也避免「久远但正好相关的关键记忆永远进不了池」（见下方并集处注释）；
    2. 用「当前话题相关性（关键词 + 语义向量）+ 重要度 + 时间衰减」重新排序后截断；
    3. 输出前做近似去重，同一件事不占多个额度（向量一次性预取，循环内只做本地 cosine）。

    room_id 参数现状（2026-10-05 核对）：
    - **当前没有任何调用方传 room_id**：私聊读该角色的全部记忆——这是刻意的
      「跨会话互通」。`add_role_memory` 按 (character_id, content_hash) 全局去重，
      同一句事实在 A 群与 B 群只存**一行**，其 room_id 只是「首次来源房间」，
      一旦按 room_id 过滤，B 群就会读不到它其实也说过的事实。（群聊侧曾因此断链，已修。）

    visibility 参数：
    - None（默认）：读该角色的全部记忆（私聊用这个——角色在私聊里能调动自己的全部记忆）；
    - 'public'：只读公开部分（群聊用这个——群是公开场合，不该出现别人的私密内容）。
      群聊更推荐用 build_group_shared_memories（额外做按角色归属标注与配额控制）。
    """
    # 语义打分的候选规模：只对「关键词已经命中一些」的前若干条算向量，
    # 既能把同义改写（去上海 vs 去上海出差）捞回来，又不会 60 条 × 一次向量调用拖慢回复。
    RECALL_TOPIC = (topic or "").strip()
    SEMANTIC_CANDIDATES = 12
    SEMANTIC_WEIGHT = 1.2

    # 候选池 = ①「最新 RECALL_CANDIDATES 条」∪ ②「话题命中的记忆」∪ ③「重要度最高的 RECALL_CANDIDATES 条」。
    #
    # 【2026-10-05 修】旧实现只取最新 60 条：实测某角色 public 共 392 条，覆盖率仅 15.3%，
    # 第 61 条起的关键记忆**无论话题多相关都永远没机会参与打分**——这正是「明明经历过却想
    # 不起来」的量化根源。
    # 实测还发现：只加「重要度最高的 60 条」收益很小（该角色仅 +10 条），因为群事件一律写
    # importance≥4，重要度排序已饱和、退化成时间排序，与「最新 60 条」高度重叠。
    # 所以真正管用的是 ②：按**当前话题**（关键词 LIKE）做 SQL 级预筛，让「很久以前、但正好
    # 和这轮话题相关」的记忆一定进池。它把召回从「按时间取」变成「按时间取 ∪ 按相关性取」。
    base_conds = [RoleMemory.character_id == character_id]
    if room_id is not None:
        base_conds.append(RoleMemory.room_id == room_id)
    if visibility is not None:
        base_conds.append(RoleMemory.visibility == visibility)

    keywords = _parse_keywords(topic, extra_topic)

    def _fetch(result):
        return list(result.scalars().all())

    _recent_rows = _fetch(await db.execute(
        select(RoleMemory).where(*base_conds)
        .order_by(RoleMemory.id.desc()).limit(RECALL_CANDIDATES)
    ))
    _key_rows = _fetch(await db.execute(
        select(RoleMemory).where(*base_conds)
        .order_by(RoleMemory.importance.desc(), RoleMemory.last_seen_at.desc(), RoleMemory.id.desc())
        .limit(RECALL_CANDIDATES)
    ))
    _topic_rows: list[RoleMemory] = []
    # 「群里」这类**来源前缀**几乎每条群记忆都带，参与 LIKE 等于给所有行加同一个常数，
    # 只会把结果集撑满上限、让真正高度相关的那条被截掉——SQL 预筛里剔除它们。
    _kw_sql = [k for k in keywords[:16] if k and k not in _MEM_PREFIXES]
    # 【2026-10-06 降本】LIKE 关键词从「最多 16 个」收到「最长（=最具体）的前 6 个」：
    # 每个关键词都要生成一个 `%kw%` 条件 + 一个 CASE 计数，实测这条查询 **32~35ms**
    # （prompt 组装里最慢的单条）。而 2 字泛化词（「看了」「抬头」这类）命中面极大、
    # 对区分度贡献很小，所以按长度降序取前 6 个：既把 OR/CASE 列表缩到 1/3 以内，
    # 又保证「更具体的词优先参与命中计数」。召回池本身仍有 最新∪最重要 两路兜底。
    _kw_sql = sorted(_kw_sql, key=len, reverse=True)[:6]
    if _kw_sql:
        _likes = [
            RoleMemory.content.like("%" + _escape_like(k) + "%", escape="\\")
            for k in _kw_sql
        ]
        # 排序用「命中了几个关键词」而不是 importance/时间：候选池有上限（RECALL_TOPIC_LIMIT），
        # 若按 importance/时间排，命中 1 个泛化词的近况会挤掉命中十几个关键词的那条——
        # 实测（角色 2、id=272 作话题）就是这样把目标行裁出池外的。
        # 前缀通配符用不上索引，但范围已被 base_conds 限定在「单角色（±单可见性）」上
        # （走 idx_role_mem_char_vis_id），几百行的扫描代价可忽略。
        _hit_expr = sum(
            case(
                (RoleMemory.content.like("%" + _escape_like(k) + "%", escape="\\"), 1),
                else_=0,
            )
            for k in _kw_sql
        )
        _topic_rows = _fetch(await db.execute(
            select(RoleMemory).where(*base_conds, or_(*_likes))
            .order_by(_hit_expr.desc(), RoleMemory.importance.desc(), RoleMemory.id.desc())
            .limit(RECALL_TOPIC_LIMIT)
        ))

    _seen_ids: set[int] = set()
    rows: list[RoleMemory] = []
    for _r in _topic_rows + _recent_rows + _key_rows:
        if _r.id in _seen_ids:
            continue
        _seen_ids.add(_r.id)
        rows.append(_r)
    if not rows:
        return None

    now = datetime.now(timezone.utc)
    # keywords 已在上面构造候选池时算好（同一份分词既用于 SQL 预筛，也用于这里的关键词打分）
    scored: list[tuple[float, RoleMemory, str]] = []
    for r in rows:
        norm = _norm_memory_text(r.content)
        if not norm:
            continue
        # 时间衰减用 last_seen_at（被反复提起会刷新），回退 created_at：
        # 否则天天聊到的事会因为首次记录太旧而被衰减到挤出窗口。
        scored.append((
            _recall_score(
                r.content, norm, keywords, r.importance,
                r.last_seen_at or r.created_at, now,
            ),
            r, norm,
        ))
    scored.sort(key=lambda x: x[0], reverse=True)

    # 语义加成：对最相关的前 SEMANTIC_CANDIDATES 条按「话题 ⟷ 记忆」余弦相似度加权。
    # 一次批量取向量（远程启用时只 1 次 HTTP），失败则保持纯关键词排序。
    if RECALL_TOPIC:
        sims = await _embedding_sims(RECALL_TOPIC, [norm for _, _, norm in scored[:SEMANTIC_CANDIDATES]])
        if sims:
            for idx, sim in enumerate(sims):
                if sim > 0:
                    base_score, r, norm = scored[idx]
                    scored[idx] = (base_score + SEMANTIC_WEIGHT * sim, r, norm)
            scored.sort(key=lambda x: x[0], reverse=True)

    picked: list[str] = []
    picked_norms: list[str] = []
    picked_vecs: list = []
    # 【2026-10-05 修】向量**一次性预取**，循环里只做本地 cosine。
    # 旧实现在循环内对每条已选记忆调用 `await _embedding_sims(norm, picked_norms)`——
    # 远程 embedding 启用时，组装一次 prompt（limit 条 × 每条至少 1 次）最多产生几十次 HTTP，
    # 而 build_role_memories 每条用户消息会被调用 1~2 次（私聊按可见性分两次取）。
    # 现在预取「有资格被选中」的前若干条（4×limit，够覆盖全部最终入选项），
    # 整个函数对外只有 2 次向量调用（语义加成 1 次 + 这里 1 次）。
    _vec_pool = [norm for _, _, norm in scored[:max(limit * 4, 24)]]
    _vecs = await _embedding_vectors(_vec_pool)
    _vec_by_norm = {}
    if _vecs and len(_vecs) == len(_vec_pool):
        _vec_by_norm = dict(zip(_vec_pool, _vecs))

    def _local_cos_max(v):
        if v is None or not picked_vecs:
            return 0.0
        try:
            from app.services import memory_embedding as _me
            return max(_me.cosine(v, pv) for pv in picked_vecs)
        except Exception:
            return 0.0

    for _, r, norm in scored:
        # 输出前去重：先用零成本的 2-gram，再用语义（避免同义条目重复占额度）
        if any(_similar(norm, pn) >= SIMILARITY_THRESHOLD for pn in picked_norms):
            continue
        _v = _vec_by_norm.get(norm)
        if picked and _local_cos_max(_v) >= EMBEDDING_MERGE_THRESHOLD:
            continue
        picked.append(r.content.strip())
        picked_norms.append(norm)
        if _v is not None:
            picked_vecs.append(_v)
        if len(picked) >= limit:
            break
    return "\n".join(f"- {c}" for c in picked) if picked else None


async def build_group_shared_memories(
    db,
    character_ids: list[int],
    character_names: dict[int, str] | None = None,
    limit: int = 6,
    per_character: int = 2,
    topic: str | None = None,
) -> str | None:
    """群聊 Prompt 注入片段：群内各角色**公开**过的记忆（拟真隔离的读取侧）。

    为什么不再直接按房间过滤：
    原实现是 `WHERE character_id IN (群内角色) AND room_id = 本群` —— 而写入端按
    (character_id, content_hash) 全局去重、room_id 只是「首次来源房间」，于是
    「角色在私聊里告诉过用户的事」「角色在 A 群经历过的事」在本群一律读不到，
    造成互通只有单向（群里→私聊通，私聊→群不通）。

    现在的口径（拟真隔离）：
    - **只读 visibility='public'**：群是公开场合，任何人私聊里说过的话都不该出现在这里；
    - 记忆跟着角色走：角色在别的群公开经历过的事，在本群也能想起（人就是这样）；
    - 按角色配额 + 总上限，避免「同一件群事件写给了所有角色」导致 N 份重复内容灌爆 prompt；
    - 输出标注归属：**只被一个角色拥有**的记忆标出是谁（私聊里说过的、在别的群经历的），
      多个角色都拥有的视为群内共识不标注——否则模型会把别人的亲身经历当成本轮发言者的经历
      （「替别人共同回忆」）。判定「几个角色拥有」要扫各角色的**全部**公开记忆，不能只看
      「每人 top-N」这份缩小后的清单（详见下方 owner_map 处的说明）。
    """
    if not character_ids:
        return None
    names = character_names or {}
    keywords = _parse_keywords(topic)
    now = datetime.now(timezone.utc)

    per_char: list[tuple[int, list[tuple[float, str, str]]]] = []
    # 「共识 / 只有某人知道」的判定依据：norm → 有多少个**群内角色**拥有这条公开记忆。
    # ⚠️ 必须统计**该角色的全部公开记忆**，而不是统计「每人取 top-per_character 后的清单」。
    # 踩过的坑：群事件是写给群里所有角色的（发言者 importance=5、其余 4），本该判为共识；
    # 但若只在「每人 top-2」这个缩小后的清单里数，各角色的 top-2 几乎不重叠，
    # 于是明明全群目睹的事被标成「（只有小满知道）」——模型会把它当私密信息，反而不肯在群里提。
    owner_map: dict[str, set[int]] = {}
    for cid in character_ids:
        rows = (
            await db.execute(
                select(
                    RoleMemory.content, RoleMemory.importance,
                    RoleMemory.last_seen_at, RoleMemory.created_at,
                )
                .where(
                    RoleMemory.character_id == cid,
                    RoleMemory.visibility == VIS_PUBLIC,
                )
                .order_by(RoleMemory.id.desc())
                .limit(GROUP_SCAN_LIMIT)
            )
        ).all()
        scored: list[tuple[float, str, str]] = []
        for content, imp, seen_at, created_at in rows:
            norm = _norm_memory_text(content)
            if not norm:
                continue
            text = (content or "").strip()
            if not text:
                continue
            owner_map.setdefault(norm, set()).add(cid)
            scored.append((
                _recall_score(text, norm, keywords, imp, seen_at or created_at, now),
                text, norm,
            ))
        scored.sort(key=lambda x: x[0], reverse=True)
        per_char.append((cid, scored[:max(1, per_character)]))

    if not per_char:
        return None

    lines: list[str] = []
    seen: set[str] = set()
    # 第一轮：群内共识（**多个**群角色都有这条记忆），不带归属
    for _cid, items in per_char:
        for _s, text, norm in items:
            if len(owner_map.get(norm, ())) > 1 and norm not in seen:
                seen.add(norm)
                lines.append(text)
                if len(lines) >= limit:
                    return "\n".join(f"- {x}" for x in lines)
    # 第二轮：只被单个角色知道的（私聊里说过的、或在别的群经历的），标出归属
    for cid, items in per_char:
        for _s, text, norm in items:
            if norm in seen:
                continue
            seen.add(norm)
            who = names.get(cid) or f"角色{cid}"
            lines.append(f"（只有{who}知道）{text}")
            if len(lines) >= limit:
                return "\n".join(f"- {x}" for x in lines)
    return "\n".join(f"- {x}" for x in lines) if lines else None


# ---------------------------------------------------------------------------
# 私聊 Prompt 注入：我加入的群摘要（只共享摘要，不共享群内原始消息）
# ---------------------------------------------------------------------------
async def build_my_groups_summary(db, character_id: int, limit: int = 6, prefer_room_id: int | None = None) -> str | None:
    """「我加入的群最近动态」片段：群名 + 该群语义摘要（无摘要的群不列）。

    召回优化（针对「刚聊完的群，私聊里却想不起来」）：
    1. 群按**最近活跃时间**排序，而不是按 RoomCharacter.id（加入顺序）——
       刚聊过的群一定排在第一个，其摘要不会被其它旧群挤掉；
    2. prefer_room_id（当前私聊角色最近所在/正在聊的群）优先占满首屏；
    3. 每个群最多取 limit 条摘要（原先固定 3 条、再被整体 limit 截断，
       多群场景下第一个群之后的摘要基本拿不到）。
    """
    rows = (
        await db.execute(
            select(RoomCharacter).where(RoomCharacter.character_id == character_id)
            .order_by(RoomCharacter.id.desc()).limit(max(limit * 4, 12))
        )
    ).scalars().all()
    room_ids = [r.room_id for r in rows]
    if not room_ids:
        return None
    rooms = (
        await db.execute(select(ChatRoom).where(ChatRoom.id.in_(room_ids), ChatRoom.type == "group"))
    ).scalars().all()
    if not rooms:
        return None

    # 最近活跃时间（一次查询算完，避免每群一次）
    last_rows = (
        await db.execute(
            select(ChatMessage.room_id, func.max(ChatMessage.created_at))
            .where(ChatMessage.room_id.in_([r.id for r in rooms]))
            .group_by(ChatMessage.room_id)
        )
    ).all()
    last_at = dict(last_rows)

    def _sort_key(room: ChatRoom):
        prefer = 0 if (prefer_room_id is not None and room.id == prefer_room_id) else 1
        ts = last_at.get(room.id)
        # 无消息的群排最后；Naive UTC 时间戳取负号做「越新越靠前」
        epoch = ts.replace(tzinfo=timezone.utc).timestamp() if ts is not None else -1.0
        return (prefer, -epoch)

    # 【修复 2026-10-03】原实现按群顺序 append、一旦 len(out) >= limit 就 return ——
    # 而「最活跃的群」一次就能贡献 4 条（per-group limit=4），于是 limit=6 的预算被
    # 第一个群吃掉 4 条、第二个群吃 2 条，**第 3 个及以后的群一条都拿不到**。
    # 用户的感受是「私聊里只记得最近那个群发生的事，别的群完全想不起来」，
    # 与 docstring 声称的「多群场景都能拿到」不符。
    # 现改为：先「每群各取 1 条」保证覆盖，再用剩余额度按活跃度补深度。
    per_room: list[tuple[str, list[str]]] = []
    for r in sorted(rooms, key=_sort_key):
        from app.services.layered_memory import get_recent_summaries
        sums = await get_recent_summaries(db, r.id, limit=4)
        if sums:
            per_room.append((r.name or "群聊", sums))
    if not per_room:
        return None

    out: list[str] = []
    # 第一轮：每群 1 条（最活跃的群排在前面，优先占额度）
    for name, sums in per_room:
        out.append(f"- 在「{name}」里：{sums[0]}")
        if len(out) >= limit:
            return "\n".join(out)
    # 第二轮：还有额度，则按活跃度补各群的第 2/3/4 条
    for idx in range(1, 4):
        for name, sums in per_room:
            if idx < len(sums):
                out.append(f"- 在「{name}」里：{sums[idx]}")
                if len(out) >= limit:
                    return "\n".join(out)
    return "\n".join(out) if out else None



# ---------------------------------------------------------------------------
# 兜底补齐：用户「刚在群里聊完 → 立刻切到私聊」时，把还没写进角色记忆的群事件补上
# ---------------------------------------------------------------------------
async def backfill_group_events(db, character_id: int, hours: int = 24, max_msgs: int = 60) -> int:
    """补扫某角色所在群「最近 hours 小时」的消息，把其中的事件补写进角色记忆。

    为什么需要它：角色记忆是「每轮 AI 回复后」异步提取的，存在三个漏记窗口
    - 提取任务失败/被信号量排队时该轮直接丢失；
    - 用户发完消息立刻切私聊，后台提取可能还没跑完；
    - 旧版本（或某个模型抽风）那一轮只提取到半句话。
    这里按「最近 N 小时窗口」重新扫一遍原消息，用同一套提取口径补齐，
    并由 add_role_memory 的近似去重保证不会重复膨胀。

    返回新增的记忆条数（0 表示没有新事件或无法提取）。
    """
    from app.models.room_character import RoomCharacter
    from app.services.api_key_service import resolve_client

    rc_rows = (
        await db.execute(
            select(RoomCharacter.room_id).where(RoomCharacter.character_id == character_id)
        )
    ).scalars().all()
    if not rc_rows:
        return 0
    groups = (
        await db.execute(
            select(ChatRoom).where(ChatRoom.id.in_(list(rc_rows)), ChatRoom.type == "group")
        )
    ).scalars().all()
    if not groups:
        return 0

    since = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=hours)
    client = None
    added = 0
    for room in groups:
        # 【修复 2026-10-03】原实现 `.order_by(id.asc()).limit(max_msgs)` 取的是窗口内
        # **最旧**的 60 条：24 小时里消息超过 60 条时，恰恰漏掉「刚刚群里聊的」——
        # 而补扫的初衷就是让角色在私聊里能想起刚发生的事。改为取最新 max_msgs 条（再反转为正序）。
        _desc = (
            await db.execute(
                select(ChatMessage).where(
                    ChatMessage.room_id == room.id,
                    ChatMessage.deleted_at.is_(None),
                    ChatMessage.created_at >= since,
                    ChatMessage.content != "（图片）",
                ).order_by(ChatMessage.id.desc()).limit(max_msgs)
            )
        ).scalars().all()
        msgs = list(reversed(_desc))
        if len(msgs) < 3:
            continue
        if client is None:
            owner_id = (await db.execute(
                select(Character.owner_id).where(Character.id == character_id)
            )).scalar_one_or_none()
            client = await resolve_client(db, owner_id)
            if client is None:
                return 0
        transcript = "\n".join(
            f"{m.sender_name or ('用户' if m.role == 'user' else 'AI')}：{(m.content or '')[:120]}"
            for m in msgs
        )
        prompt = (
            "下面是群里最近一段对话。请提炼「群里发生的事」，每条一行、以「群里」开头、第三人称，"
            "重点包括：用户说了什么/答应了什么、各角色透露的信息、达成的约定、发生的事件。"
            "寒暄、一次性动作不要提取；临时状态和短期安排（要出差、过段时间要出国、明天开会、这几天很忙）"
            "也不要提取，它们很快失效。没有值得记住的只输出「无」。\n\n" + transcript
        )
        try:
            result = await client.call([{"role": "user", "content": prompt}], max_tokens=1200, temperature=0.3, effort="low")  # effort=low：事件提取无需深度推理
        except Exception as e:
            logger.warning("[backfill] 群事件提取失败 room=%s: %s", room.id, type(e).__name__)
            continue
        if not result or result.strip().strip("。.") == "无":
            continue
        for line in result.strip().split("\n"):
            line = line.strip().lstrip("-–—·•1234567890.)、 ").strip()
            if not line or line == "无" or len(line) < 6:
                continue
            if await add_role_memory(db, character_id, room.id, line, importance=4, source_type="group"):
                added += 1
    return added


# 兜底补齐的进程内去抖：同一角色 N 秒内只补扫一次（避免每条私聊消息都扫群历史）
# ⚠️ 绝对不要给这个字典写 `dict[int, float]` 这类**数值值类型**的注解！
# Cython 3 即使 compiler_directives 里 `annotation_typing=False`，仍会把「模块级 + 数值值类型」
# 的字典当成**类型化容器**：`.get()` 取不到键时返回的 None 会被强转成 C double，抛
#   TypeError: must be real number, not NoneType
# （已用最小复现 .so 验证：带注解必炸、去掉注解正常。）
# 本函数在【每条私聊消息】的 prepare_messages 里都会被调用 → 一抛错整轮消息直接失败，
# 用户侧只看到「服务器异常，请重发一次」，而且异常发生在 C 层、堆栈没有行号，极难定位。
_backfill_last_run = {}
BACKFILL_DEBOUNCE_SECONDS = 120.0


def backfill_group_events_task(character_id: int, hours: int = 24) -> asyncio.Task | None:
    """去抖版兜底补齐：自建 session 后台执行，不阻塞聊天主流程。

    返回 None 表示被去抖跳过（最近刚补过）。
    """
    import time as _time

    now = _time.monotonic()
    last = _backfill_last_run.get(character_id)
    if last is not None and now - last < BACKFILL_DEBOUNCE_SECONDS:
        return None
    _backfill_last_run[character_id] = now
    # 简单的容量保护：键数量有限（角色数），但仍防止极端情况下无界增长
    if len(_backfill_last_run) > 5000:
        _backfill_last_run.clear()
        _backfill_last_run[character_id] = now

    async def _run():
        try:
            from app.database import async_session
            async with async_session() as db:
                n = await backfill_group_events(db, character_id, hours=hours)
                if n:
                    logger.info("[backfill] 角色 %s 补写群事件 %s 条", character_id, n)
        except Exception as e:
            logger.warning("[backfill] 角色 %s 补扫失败：%s: %s", character_id, type(e).__name__, e)

    return _spawn(_run())


# ---------------------------------------------------------------------------
# 摘要回流（跨会话委派/群聊发言落库后调用）
# ---------------------------------------------------------------------------
# 私聊里「刚才群里发生了什么」的最后一道保险：直接取最近几条群消息的**短摘录**。
# 默认关闭——项目原有设计原则是「私聊只注入摘要，不注入群内原始消息」（防隐私串台）。
# 若产品上更看重即时回忆（刚聊完就问），把环境变量 GROUP_RECENT_EXCERPT=true 打开：
# 只注入最近 N 条、每条截断，且只对该角色所在的群生效。
GROUP_RECENT_EXCERPT_ENABLED = False
GROUP_RECENT_EXCERPT_LINES = 6
GROUP_RECENT_EXCERPT_MAX_CHARS = 60


async def build_recent_group_excerpt(db, character_id: int, lines: int = GROUP_RECENT_EXCERPT_LINES) -> str | None:
    """取该角色最近活跃群里最近几条消息的短摘录（用于「刚才群里怎么了」类即时回忆）。

    仅在 GROUP_RECENT_EXCERPT_ENABLED 打开时由调用方使用。
    """
    rows = (
        await db.execute(
            select(RoomCharacter).where(RoomCharacter.character_id == character_id)
            .order_by(RoomCharacter.id.desc()).limit(12)
        )
    ).scalars().all()
    room_ids = [r.room_id for r in rows]
    if not room_ids:
        return None
    rooms = (
        await db.execute(select(ChatRoom).where(ChatRoom.id.in_(room_ids), ChatRoom.type == "group"))
    ).scalars().all()
    if not rooms:
        return None
    last_rows = (
        await db.execute(
            select(ChatMessage.room_id, func.max(ChatMessage.id))
            .where(ChatMessage.room_id.in_([r.id for r in rooms]))
            .group_by(ChatMessage.room_id)
        )
    ).all()
    if not last_rows:
        return None
    newest_room_id, newest_id = max(last_rows, key=lambda x: x[1] or 0)
    room = next((r for r in rooms if r.id == newest_room_id), None)
    if room is None:
        return None
    msgs = (
        await db.execute(
            select(ChatMessage).where(
                ChatMessage.room_id == newest_room_id,
                ChatMessage.deleted_at.is_(None),
                ChatMessage.id <= newest_id,
            ).order_by(ChatMessage.id.desc()).limit(lines)
        )
    ).scalars().all()
    msgs = list(reversed(msgs))
    if not msgs:
        return None
    out: list[str] = []
    for m in msgs:
        text = (m.content or "").strip().replace("\n", " ")
        if not text or text == "（图片）":
            continue
        text = text[:GROUP_RECENT_EXCERPT_MAX_CHARS]
        who = m.sender_name or ("用户" if m.role == "user" else "AI")
        out.append(f"{who}：{text}")
    if not out:
        return None
    return f"（我在「{room.name or '群聊'}」里刚刚看到/说过的最后几句）\n" + "\n".join(f"- {l}" for l in out)


def spawn_group_backflow(group_id: int, character_id: int, note: str = "") -> asyncio.Task:
    """群内发言落库后：后台回流——刷新该群会话摘要 + 给角色写一条跨会话记忆。

    自开新数据库会话执行，不借用调用方的 session，避免 use-after-close。
    """
    async def _run():
        try:
            from app.database import async_session
            from app.services.layered_memory import maybe_summarize
            async with async_session() as db:
                # 群内发言落库后：滚动生成中期摘要（MemorySummary），替代已废弃的 refresh_summary
                await maybe_summarize(db, group_id)
                if note and character_id:
                    # source_type='group' → 可见性自动为 public（群里说的是公开的事），
                    # 这样它在任何群/私聊场合都能被回忆起来。
                    await add_role_memory(
                        db, character_id, group_id, note, importance=4, source_type="group"
                    )
        except Exception as e:
            logger.warning("[summary] backflow(%s) 失败：%s: %s", group_id, type(e).__name__, e)

    return _spawn(_run())
