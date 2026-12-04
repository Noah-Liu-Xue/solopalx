import asyncio
import base64
import time
from datetime import datetime, timezone
from pathlib import Path


from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.chat_room import ChatRoom
from app.models.character import Character
from app.models.message import ChatMessage
from app.models.memory import Memory
from app.models.scene import Scene
from app.models.user import User
from app.services.deepseek_client import DeepSeekClient
from app.services.memory_service import MemoryService
from app.services.weather_service import WeatherService
from app.utils.logger import get_logger
from app.utils.time import utc_iso, build_time_note, format_time_separator

logger = get_logger("chat_service")


def _as_naive_utc(dt: datetime) -> datetime:
    """把任意 datetime 归一化为 naive UTC，用于撤回时限计算（与落库口径一致）。"""
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


HISTORY_LIMIT = 24             # 发送给模型的历史消息条数（原 80）；24 条 ≈ 12 轮，更早的交给摘要层
MEMORY_LIMIT = 6               # 注入 Prompt 的「关于他的回忆」条数上限（原 12），防止记忆无限膨胀浪费 token
RECALL_WINDOW_MINUTES = 2  # 撤回时限：超过 2 分钟只能删除不能撤回
MAX_BATCH_MESSAGES = 100  # 批量删除/撤回单次上限，避免一次请求传入海量 id
DEFAULT_PERSONALITY = '温柔、可爱，说话带\u201c呀、呢、嘛、哦\u201d等语气词，会用动作、表情增加亲昵感，主动关心我，偶尔撒娇，但不过分做作。'
DEFAULT_STORY = '我们在一个春天认识，一直很甜蜜。'

# 图片 → data URL 缓存：按 (路径, 修改时间) 缓存，避免高频聊天时反复读盘 + base64 编码。
# 上限 128 条，超出时简单清空（进程内缓存，重启即失效）。
_image_cache: dict[str, str] = {}
_IMAGE_CACHE_MAX = 128

# 单张图片读取上限：超过则不转 base64（防止超大文件读爆内存/撑爆 Prompt）
_IMAGE_MAX_BYTES = 20 * 1024 * 1024

# 持有后台任务引用，避免 create_task 后因无强引用被垃圾回收
_background_tasks: set[asyncio.Task] = set()

# 串行化落库：保证每轮 user+assistant 连续写入（撤回逻辑依赖 id 连续），
# 同时不阻塞 WS 主循环（连发时下一条消息可以立即开始流式处理）
_persist_lock = asyncio.Lock()

# 后台 LLM 任务（记忆提取/故事评审/委派评估等）并发上限。
# 这些任务都调用 DeepSeek，若用户连发消息会瞬间堆积大量后台调用，
# 可能打满 DeepSeek 限流导致 429。用信号量限制同时运行的数量。
_LLM_SEM = asyncio.Semaphore(4)


async def _run_limited(coro):
    """在后台 LLM 并发信号量内执行，超限的任务排队等待而非堆积打满限流。"""
    async with _LLM_SEM:
        await coro


def _spawn_background(coro, *, limited: bool = True) -> None:
    """后台任务统一入口。limited=True 走 LLM 并发信号量（记忆/故事等调模型的任务），
    limited=False 直接 create_task（纯数据库落库/广播等不该被 LLM 限流拖累的任务）。"""
    task = asyncio.create_task(_run_limited(coro) if limited else coro)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


# 记忆提取的本地预筛规则：只有「疑似包含用户亲口说出的事实」才值得调一次 LLM。
# 纯寒暄/短句/无主语的内容直接跳过，省掉大量无意义的模型调用。
_MEMORY_NOISE_WORDS = {"哈哈", "嗯", "哦", "好的", "好", "行", "收到", "知道了", "ok", "OK", "在吗", "你好", "嗨", "早", "晚安", "拜拜", "再见"}

# 房间级记忆提取节流：{room_id: 上次提取时间戳}。同一房间两次提取至少间隔 300s，
# 避免用户连发消息时每条都触发一次 LLM 记忆提取、反复烧 token（进程内字典，重启即失效）。
# ⚠️ 绝对不要给它写 `dict[int, float]` 注解！Cython 3 即使 compiler_directives 里
# `annotation_typing=False`，仍会把「模块级 + 数值值类型」的字典当**类型化容器**：
# `.get()` 未命中时返回的 None 被强转成 C double，抛 `TypeError: must be real number,
# not NoneType`，且异常发生在 C 层、堆栈没有行号，极难定位（详见 cross_session.py 同名说明）。
# 注：`dict[str, str]` 这类**对象值类型**是安全的——C 槽是 PyObject*，能存 None。
_last_memory_extract_ts = {}
_MEMORY_EXTRACT_MIN_INTERVAL_S = 300


def _worth_extracting_memory(user_input: str) -> bool:
    """本地规则判断用户这句话是否值得做记忆提取（避免每条消息都调 LLM）。

    信号词分两层，避免「我 / 是 / 有 / 会 / 在 / 想 / 要」这类超高频词
    让几乎任何 >=4 字的消息都触发一次 LLM（白花 token、大量「返回无」）：
    - 强信号词：明确指向「用户自己的稳定事实/关系/经历」，命中即值得提取。
    - 弱信号词：单独出现多是寒暄/短回应，只有整句足够长（更像在陈述一件事实）才触发。
    权衡：极短的纯弱信号句（如「我是程序员」仅 5 字）可能漏提取，可用「手动记住这段」补。
    """
    if not user_input:
        return False
    text = user_input.strip()
    # 过短的输入基本不含事实
    if len(text) < 4:
        return False
    # 纯寒暄/语气词直接跳过
    if text in _MEMORY_NOISE_WORDS:
        return False
    # 强信号词：直接指向稳定事实/关系/经历，命中即提取
    strong_words = (
        "喜欢", "讨厌", "生日", "名字", "计划", "准备", "工作", "上班", "上学",
        "家里", "爸妈", "爸爸", "妈妈", "朋友", "前女友", "前男友", "女朋友", "男朋友",
        "爱", "怕", "希望", "记得", "去过", "住在", "来自", "老家", "养了", "猫", "狗",
    )
    if any(w in text for w in strong_words):
        return True
    # 弱信号词：太常见，单独出现多是寒暄/短回应，需整句足够长才触发
    # （8→6：稍长一点的陈述句即可触发，提升「用户随口提到的事实」被记住的覆盖率）
    weak_words = ("我", "是", "有", "会", "在", "想", "要", "叫")
    if len(text) >= 6:
        return any(w in text for w in weak_words)
    return False


# 记忆去重归一化：多路来源（房间记忆/角色记忆/长期记忆）常把同一件事实重复注入 prompt，
# 模型看到同一句出现两三次，就会当成重点反复追问（用户反馈过「你怎么一直问喝水没」）。
# 归一化规则：去掉首尾空白 → 去掉结尾标点（。.！!？?）→ 去掉所有空白字符后比较，
# 这样「用户有一个妹妹」与「用户有一个妹妹。」视为同一条。
_MEM_TRAILING_PUNCT = "。.！!？?"


def _norm_memory_for_dedup(text: str) -> str:
    """把一条记忆/事实归一化成用于判重的字符串（任务A/B 共用同一规则）。"""
    s = (text or "").strip().rstrip(_MEM_TRAILING_PUNCT)
    return "".join(s.split())


# 包含关系合并的长度门槛：较短的一条至少 4 个字符才参与判断，
# 避免「好的」「嗯」这类短句被更长的句子「包含」而误伤（它们是不同主题）。
_MEM_CONTAIN_MIN_LEN = 4


def _merge_memory_containment(items: list[str]) -> list[str]:
    """记忆类内容「主题包含合并」：归一化后若一条真包含另一条（较短者 ≥4 字），
    视为同一主题，只保留更长的那条（信息更完整），并保持原顺序与原段落结构。

    仅用于**记忆类**内容（房间记忆/角色记忆/长期记忆等）；
    会话摘要是叙事段落，包含判断会误伤，禁止套用（任务 3 另做保守处理）。
    """
    kept: list[tuple[str, str]] = []  # (归一化文本, 原始文本)
    for it in items:
        n = _norm_memory_for_dedup(it)
        if not n:
            continue
        drop_idx: int | None = None
        skip = False
        for i, (kn, _kt) in enumerate(kept):
            if n == kn:
                skip = True
                break
            # 真包含（且长度差有意义）才视为同一主题：保留更长的
            if min(len(n), len(kn)) >= _MEM_CONTAIN_MIN_LEN and (n in kn or kn in n):
                if len(n) > len(kn):
                    drop_idx = i
                else:
                    skip = True
                break
        if skip:
            continue
        if drop_idx is not None:
            kept[drop_idx] = (n, it)  # 原地替换：保留更长的一条且不改变它的位置
        else:
            kept.append((n, it))
    return [it for _n, it in kept]


# prompt 缓存优化：把「每次都在变」的内容（记忆/摘要/时间/天气/群上下文）从稳定人设中切出来，
# 统一放到「历史消息之后、本轮用户消息之前」。
# DeepSeek 按前缀匹配缓存：只有当开头到某处完全一致时，这段 token 才算命中。
# 实测（私聊，24 条历史）：易变内容夹在人设与历史之间时，命中仅 413/3151；
# 稳定人设（本标记之前的部分）才能被后续所有请求复用。
_VOLATILE_MARK = "\n<<<VOLATILE>>>\n"

# 「绝对最末」标记：易变内容里也有相对稳定/每轮必变之分。缓存的公共前缀止于第一个差异，
# 所以顺序必须是「稳定的在前、每轮都变的在后」。本标记之后的内容（现在时间/天气/当前场景）
# 每轮都在变，排在整个易变块的最后，避免它把前面较稳的记忆（房间记忆/摘要/长期记忆）一起打掉。
_TAIL_MARK = "\n<<<TAIL>>>\n"

# 记忆类注入的统一约束：原先 6 个记忆板块各自重复一整段几乎相同的约束语（纯重复 ≈ 数百 token/轮），
# 合并成开头一句，语义不变、省掉重复。只代表曾经发生过、不代表现在的状态（时效性约束也在这一句里）。
_MEMORY_GUARD = (
    "【记忆·背景】以下都是你记得的事：只在和当前话题自然相关时才提及；不要主动、反复地提起同一件事，"
    "尤其不要在用户没提的情况下反复追问同一个问题；内容按时间从新到旧排列，只代表曾经发生过、"
    "不代表现在的状态——若某条记忆描述的约定或计划已经完成（例如出差已经归来），就别再当作正在发生的事，"
    "判断用户当前状态一律以他最新说的话为准，不要基于旧记忆假设他的状态。\n"
)


def _drop_duplicate_summary_lines(earlier: list[str], later: list[str]) -> list[str]:
    """摘要去重（保守）：later 中与 earlier 归一化后**完全相同**的整条跳过。

    仅做「归一化全等」判定，不做包含/相似度，避免对叙事摘要误伤。
    """
    if not earlier or not later:
        return later
    seen = {_norm_memory_for_dedup(x) for x in earlier if _norm_memory_for_dedup(x)}
    return [x for x in later if _norm_memory_for_dedup(x) not in seen]


class ChatService:
    def __init__(self, db: AsyncSession, api_client: "DeepSeekClient | None" = None):
        self.db = db
        # BYOK：主流程可传入用「用户 Key」构造的客户端；后台任务未传时回退平台 Key 兜底
        self.deepseek = api_client or DeepSeekClient()
        self.weather = WeatherService()

    async def prepare_messages(
        self,
        room_id: int,
        user_input: str,
        sender_name: str | None = None,
        image_path: str | None = None,
        exclude_msg_id: int | None = None,
    ) -> list[dict]:
        room = await self._get_room(room_id)
        # 【修复 2026-10-03】原先用 asyncio.gather 把下面 4 个查询「并发」执行，但它们共用同一个
        # AsyncSession —— SQLAlchemy 不允许在单个 session 上并发执行，会抛
        # "This session is provisioning a new connection; concurrent operations are not permitted"，
        # 外层若未捕获就表现为「发完消息 AI 不回」。改为顺序 await：都是本机 MySQL 的毫秒级
        # 查询，相对随后的 LLM 调用耗时可忽略，但彻底消除并发使用 session 的隐患。
        scene = await (self._get_scene(room.scene_id) if room.scene_id else self._none())
        memories = await self._get_memories(room_id)
        history = await self._get_history(room_id)
        character = await (self._get_character(room.character_id) if room.character_id else self._none())

        # 关键去重：本轮用户消息在 handler 里已经「即时落库」（为了让前端立刻拿到 id 以支持撤回），
        # 于是 _get_history 会把它一并读进 history；而本方法末尾又会把 user_input 再追加一次，
        # 结果是同一条消息在 prompt 里出现两遍（history 一次 + 末尾一次），
        # AI 会误以为用户连着说了两遍同样的话（重复追问 / 重复回应）。
        # 这里按 id 剔除落库副本，只保留末尾那一条（带本轮图片 data url 的完整输入）。
        if exclude_msg_id is not None:
            history = [m for m in history if m.id != exclude_msg_id]

        # 去重兜底（内容级）：调用方可能未传 exclude_msg_id，或 id 对不上，
        # 此时历史里仍会残留「本轮刚落库的用户消息」，而方法末尾又追加一次 user_input，
        # 同句注入两遍会让 AI 以为用户连说了两次。这里只剔除「历史中最后一条 user 消息」，
        # 且要求其内容与本次 user_input 完全相同——用「最后一条」限定，绝不会误删用户更早说过的相同内容。
        _last_user_idx = next(
            (i for i in range(len(history) - 1, -1, -1) if history[i].role == "user"), None
        )
        if (
            _last_user_idx is not None
            and (history[_last_user_idx].content or "") == (user_input or "")
        ):
            history.pop(_last_user_idx)

        # 群聊：拉出本群绑定的多个 AI 角色，按人设让模型决定谁发言
        from app.models.character import Character
        from app.models.room_character import RoomCharacter
        group_characters: list[Character] = []
        if room.type == "group":
            rc_res = await self.db.execute(
                select(RoomCharacter).where(RoomCharacter.room_id == room_id)
            )
            rc_ids = [rc.character_id for rc in rc_res.scalars().all()]
            if rc_ids:
                # 只取未软删的角色：软删角色不应再出现在群人设里，否则 AI 仍会以它发言/提到它
                c_res = await self.db.execute(
                    select(Character).where(
                        Character.id.in_(rc_ids),
                        Character.is_active == True,  # noqa: E712
                    )
                )
                group_characters = list(c_res.scalars().all())

        # 记忆去重（任务A）：下面会把多路「记忆/事实」注入 prompt（房间记忆、角色全局记忆、长期记忆、
        # 群共享记忆），它们内容高度重合（同一事实常同时落进多张表），直接拼接会让模型看到同一句
        # 出现两三次、误当成重点反复追问。用 seen_norms 按「归一化后内容」跨来源去重，
        # 同一条只保留第一次出现的那份，后面来源里重复的整条丢弃。
        seen_norms: set[str] = set()

        # 群聊（多角色）：成员人设写进系统提示词，由模型按人设/话题选择一位角色发言
        if group_characters:
            from app.services.group_context import build_group_context
            group_ctx = await build_group_context(self.db, room_id, user_name=sender_name)
            # 群聊上下文本身不含时间，这里补注入北京时间，避免群里问「现在几点」时 AI 乱答/答空
            system_prompt = (
                "你是一个群聊里的多个 AI 角色，正和用户一起在群里聊天。\n"
                + "\n规则：\n"
                "1. 用户每发一条消息，通常只需要「一位」最适合回应该话题的角色发言，不要全员回复。\n"
                "2. 根据各角色的人设、性格、关系与当前话题，判断谁发言最合适。\n"
                "3. 你的每一条回复必须以「[角色名]」开头标记发言者，例如：[小满] 今天想我了吗？\n"
                "   只能用方括号格式；严禁用「苏晚:」「苏晚.」「苏晚，」「@苏晚」这类其它写法开头标记自己。\n"
                "6. 整条回复只能写这一个人自己的发言：想提别人就自然带一句（如\"小满说她想吃\"），"
                "但绝对禁止在回复里写出别人的发言段（不要出现\"小满: …\"\"阿岚：…\"这种带名字和冒号的第二段话，别人要说会由他自己之后单独发一条）；\n"
                "4. 回复频率体现人物设定：外向热情的角色更常发言，内敛安静的角色少发言、只在被点名或话题相关时开口。\n"
                "5. 不要开场白和客套话（如\"大家好\"\"你们好呀\"\"我来啦\"\"聊起来啦\"），直接回应话题内容本身。"
                + _VOLATILE_MARK
                + group_ctx
                + _TAIL_MARK
                + build_time_note() + "\n"
            )
        elif character:
            # 【修复 2026-10-03】原来这里写死 `_weather_or_fallback(None)` → 永远返回默认城市（北京），
            # 完全无视用户设置的城市。改为读取房主城市，与无角色分支（else）口径一致。
            owner = await self._get_user(room.owner_id)
            weather = await self._weather_or_fallback(owner.city if owner else None)
            system_prompt = self._build_character_prompt(character, scene, memories, user_name=sender_name, weather=weather, seen=seen_norms)
        else:
            owner = await self._get_user(room.owner_id)
            weather = await self._weather_or_fallback(owner.city if owner else None)
            system_prompt = self._build_system_prompt(owner, scene, memories, weather=weather, seen=seen_norms)

        # ===== 分层互通：共享「摘要/记忆」，隔离「原始消息」 =====
        if room.type == "private" and character:
            # 私聊：注入「我加入的群摘要」+「角色全局记忆」，不注入任何群内原始消息。
            # 召回顺序刻意先群后私：先钉住「群里刚发生的事」，再用角色/私聊记忆补细节——
            # 旧实现反过来，群动态在 token 上限末尾，经常整段被截掉（私聊一问群聊就答不上）。
            from app.services.cross_session import (
                build_my_groups_summary,
                build_role_memories,
                build_recent_group_excerpt,
                backfill_group_events_task,
                GROUP_RECENT_EXCERPT_ENABLED,
            )

            # 兜底：用户可能「刚在群里聊完 → 立刻切私聊」，而后台事件提取还没跑完/那一轮漏抽。
            # 去抖 120s，异步补写该角色所在群最近 24h 的事件（不影响本次回复时延）。
            backfill_group_events_task(character.id)

            # 话题 = 本轮用户输入 + 最近几条历史，用于记忆相关性排序
            recent_topic_text = " ".join(
                (m.content or "") for m in history[-4:]
            )
            # 该角色最近活跃的群（用于「优先展示刚聊过的那个群」）
            try:
                from app.models.room_character import RoomCharacter as _RC
                _rc_rows = (await self.db.execute(
                    select(_RC.room_id).where(_RC.character_id == character.id)
                    .order_by(_RC.id.desc()).limit(6)
                )).scalars().all()
                prefer_room_id: int | None = None
                if _rc_rows:
                    from app.models.message import ChatMessage as _CM
                    _last = (await self.db.execute(
                        select(_CM.room_id, func.max(_CM.created_at))
                        .where(_CM.room_id.in_(list(_rc_rows)))
                        .group_by(_CM.room_id)
                    )).all()
                    if _last:
                        prefer_room_id = max(_last, key=lambda x: x[1] or datetime.min)[0]
            except Exception:
                prefer_room_id = None

            groups_sum = await build_my_groups_summary(
                self.db, character.id, limit=4, prefer_room_id=prefer_room_id  # 原 8：群摘要压缩，省 token
            )
            # 记忆板块先集中收集，最后用一句统一约束（_MEMORY_GUARD）串起来注入，
            # 避免每个板块各带一段几乎相同的长约束语、白烧 token。
            mem_sections: list[str] = []
            # 每轮都可能变的板块（按本轮话题相关性召回，顺序/内容会变）单独放最后，
            # 避免它把前面较稳的板块（群动态/摘要/长期记忆）一起从缓存前缀里打断。
            late_sections: list[str] = []
            if groups_sum:
                # 隔离提示：群里的经历不一定和用户一起，防止 AI 把群内细节当成和用户的共同记忆
                mem_sections.append(
                    "【群聊动态】我加入的群聊最近发生的事（优先是最近聊过的那个群；"
                    "这些发生在群里，不一定和用户单独一起，知道就好，不用刻意提）：\n"
                    + groups_sum
                )
            # 可选：刚聊完就来私聊时的即时回忆（默认关闭，见 cross_session 顶部说明）
            if GROUP_RECENT_EXCERPT_ENABLED:
                excerpt = await build_recent_group_excerpt(self.db, character.id)
                if excerpt:
                    mem_sections.append("【刚刚的群聊片段】\n" + excerpt)

            # 私聊 = 当事人视角：private（私下说过的）+ public（公开场合说过的）都要能想起来。
            # 【2026-10-05】改为**按可见性分两次取**，而不是「不加过滤取一次 top-N」：
            # public 的条数往往是 private 的几十倍（一条群事件写给群内所有角色），
            # 混在一个池子里排序，私聊专属的少数记忆会被整体挤出 top-N，
            # 表现为「我私下跟你说过的事你全忘了」——实测某角色 392 public vs 7 private，
            # 私聊里 7 条私密记忆一条都没被召回。分取再合并可保证两边都有配额。
            _rm_parts = []
            for _vis in ("private", "public"):
                _part = await build_role_memories(
                    self.db, character.id, limit=6, topic=user_input,
                    extra_topic=recent_topic_text, visibility=_vis,
                )
                if _part:
                    _rm_parts.append(_part)
            role_mems = "\n".join(_rm_parts) if _rm_parts else None
            if role_mems:
                # 私聊事实会同时写入「房间 Memory」（_build_character_prompt 已注入「关于我的重要回忆」）
                # 和「角色 RoleMemory」（此处注入），直接拼接会把同一事实在 prompt 里出现两遍、白花一倍 token。
                # 这里按「归一化后内容」跨来源去重，只保留房间记忆里没有的条目（角色记忆含群聊里的事实，可能比房间记忆更全）。
                dedup_lines = []
                for _ln in role_mems.split("\n"):
                    _content = _ln.lstrip("- ").strip()
                    _n = _norm_memory_for_dedup(_content)
                    if not _n or _n in seen_norms:
                        continue
                    seen_norms.add(_n)
                    dedup_lines.append(_content)
                # 主题级压缩：同源记忆再做一层「包含关系合并」，同一主题只保留更长的那条
                dedup_lines = _merge_memory_containment(dedup_lines)
                if dedup_lines:
                    late_sections.append(
                        "【我的记忆】我记得这些事（含群里发生的）：\n"
                        + "\n".join(f"- {c}" for c in dedup_lines)
                    )
            # 分层记忆：近期摘要 + 往事回顾 + 长期记忆（覆盖最近数百轮，避免读全量历史）
            try:
                from app.services.layered_memory import (
                    get_recent_summaries,
                    get_older_summaries,
                    get_recent_long_term,
                )
                mid_summaries = await get_recent_summaries(self.db, room_id, limit=8)
                if mid_summaries:
                    mem_sections.append(
                        "【近期回顾】我们最近聊到的要点：\n"
                        + "\n".join(f"- {s}" for s in mid_summaries)
                    )
                # 往事回顾：更早的滚动摘要。skip_recent 必须与上面 get_recent_summaries
                # 的 limit 一致（8）——否则「近期取了 1~8 段、往事又从第 11 段开始」，
                # 第 9/10 段摘要落在两者之间的空档里，**永远不会被注入**（信息静默丢失）。
                older = await get_older_summaries(self.db, room_id, skip_recent=8, limit=18)
                # 摘要去重（保守）：近期/往事两级摘要若出现完全相同的一条，只保留先注入的近期那条
                older = _drop_duplicate_summary_lines(mid_summaries, older)
                if older:
                    mem_sections.append(
                        "【往事回顾】我们更早以前聊过的事（久远记忆，细节可能已模糊，提到时自然一点，别当成刚发生）：\n"
                        + "\n".join(f"- {s}" for s in older)
                    )
                # 长期记忆：私聊里 private（私聊浓缩）+ public（群聊浓缩）都要能回忆；
                # 同样按可见性分两次取，理由与上面的角色记忆一致（public 数量级远大于 private）。
                _lt_topic = f"{user_input or ''} {recent_topic_text}".strip()
                long_terms = []
                for _vis in ("private", "public"):
                    long_terms.extend(await get_recent_long_term(
                        self.db, character.id, limit=5, visibility=_vis, topic=_lt_topic,
                    ))
                if long_terms:
                    # 长期记忆与上面房间/角色记忆同样可能重合，这里按归一化内容去重后再注入。
                    _lt_lines = []
                    for _lt in long_terms:
                        _n = _norm_memory_for_dedup(_lt)
                        if not _n or _n in seen_norms:
                            continue
                        seen_norms.add(_n)
                        _lt_lines.append(_lt)
                    # 主题级压缩：包含关系合并，同一主题只保留更长的那条
                    _lt_lines = _merge_memory_containment(_lt_lines)
                    if _lt_lines:
                        mem_sections.append(
                            "【长期记忆】关于你的长期了解：\n"
                            + "\n".join(f"- {s}" for s in _lt_lines)
                        )
            except Exception as e:
                logger.warning("[chat_service] 分层记忆注入失败：%s", type(e).__name__)
            story_mem = await self._get_character_story_summary(character)
            if story_mem:
                mem_sections.append(
                    "【故事记忆】你们的故事进展，顺着故事继续聊：\n" + story_mem
                )
            # 统一约束只注入一次，节省掉每个板块重复的长约束语；
            # 较稳板块在前、每轮会变的（我的记忆）在后。
            # 关键：插到 _TAIL_MARK 之前（时间/天气之前），这样这些记忆还在“公共前缀”里，
            # 而每轮必变的时间/天气留在最后，不会把它们一起打掉。
            if mem_sections or late_sections:
                _block = "\n\n" + _MEMORY_GUARD + "\n".join(mem_sections + late_sections) + "\n"
                if _TAIL_MARK in system_prompt:
                    system_prompt = system_prompt.replace(_TAIL_MARK, _block + _TAIL_MARK, 1)
                else:
                    system_prompt += _block
        elif room.type == "group" and group_characters:
            # 群聊：注入「群成员**公开**记忆」——拟真隔离的读取侧。
            # 为什么不再按 room_id 过滤：写入端 add_role_memory 按 (character_id, content_hash)
            # 全局去重，room_id 只是「首次来源房间」。一旦按 room_id 过滤，
            # 「角色在别的群公开经历过、或当面和用户说过的事」在本群就全部读不到，
            # 互通长期只有单向（群里→私聊通，私聊→群不通）。
            # 现在只读 visibility='public'：群是公开场合，任何角色私聊里的内容都不该出现在这；
            # 同时记忆跟着角色走——他在别处公开经历过的事，在这个群也能想起来（人就是这样）。
            from app.services.cross_session import build_group_shared_memories

            _topic = (user_input or "").strip()
            _g_sections = []
            grp_mems = await build_group_shared_memories(
                self.db, [c.id for c in group_characters],
                character_names={c.id: c.name for c in group_characters},
                limit=6, per_character=2, topic=_topic,
            )
            if grp_mems:
                # 群成员记忆与稍后注入的房间记忆可能重合，先按归一化内容去重，只保留首次出现。
                _grp_lines = []
                for _raw in grp_mems.split("\n"):
                    _text = _raw.lstrip("- ").strip()
                    _n = _norm_memory_for_dedup(_text)
                    if not _n or _n in seen_norms:
                        continue
                    seen_norms.add(_n)
                    _grp_lines.append(_text)
                # 主题级压缩：包含关系合并，同一主题只保留更长的那条
                _grp_lines = _merge_memory_containment(_grp_lines)
                if _grp_lines:
                    _g_sections.append(
                        "【群成员记忆】群里角色们记得的、公开发生过的事（群是公开场合，私人对话不会出现在这里）：\n"
                        "标注「（只有某某知道）」的条目是那个角色的亲身经历，别的角色不要替他「共同回忆」；"
                        "没有标注的是群内公开共识。\n"
                        + "\n".join(f"- {t}" for t in _grp_lines)
                    )
            # 分层记忆：群聊近期摘要 + 群里往事回顾 + 各角色的公开长期记忆
            try:
                from app.services.layered_memory import (
                    get_recent_summaries, get_older_summaries, get_recent_long_term,
                )
                grp_summaries = await get_recent_summaries(self.db, room_id, limit=6)
                if grp_summaries:
                    _g_sections.append(
                        "【群里近期回顾】这个群最近聊到的要点（这是过去的聊天回顾，仅作为背景；"
                        "不要反复引用同一段往事，也不要每轮都提，除非用户主动聊到）：\n"
                        + "\n".join(f"- {s}" for s in grp_summaries)
                    )
                grp_older = await get_older_summaries(self.db, room_id, skip_recent=6, limit=12)
                # 摘要去重（保守）：若群里往事与近期回顾出现完全相同的一条，只保留先注入的近期那条
                grp_older = _drop_duplicate_summary_lines(grp_summaries, grp_older)
                if grp_older:
                    _g_sections.append(
                        "【群里往事】这个群更早以前聊过的事（久远记忆，细节可能已模糊，仅作为背景；"
                        "不要反复引用同一段往事，也不要每轮都提，除非用户主动聊到）：\n"
                        + "\n".join(f"- {s}" for s in grp_older)
                    )
                # 各角色的 public 长期记忆：群是公开场合，只读公开部分。
                # 同一条被多个角色记得 → 视为群内公开共识，不标注归属；仅一人记得 → 标注「只有X知道」，
                # 以免模型把别人的亲身经历当成本轮发言者自己的经历。
                _lt_owner = {}
                _lt_text = {}
                for _c in group_characters:
                    for _t in await get_recent_long_term(
                        self.db, _c.id, limit=3, visibility="public", topic=_topic
                    ):
                        _n = _norm_memory_for_dedup(_t)
                        if not _n:
                            continue
                        _lt_owner.setdefault(_n, set()).add(_c.id)
                        _lt_text.setdefault(_n, _t.strip())
                _lt_lines = []
                _names = {c.id: c.name for c in group_characters}
                for _n, _t in _lt_text.items():
                    if _n in seen_norms:
                        continue
                    seen_norms.add(_n)
                    _owners = _lt_owner.get(_n) or set()
                    if len(_owners) == 1:
                        _who = next(iter(_owners))
                        _lt_lines.append("（只有%s知道）%s" % (_names.get(_who) or ("角色%d" % _who), _t))
                    else:
                        _lt_lines.append(_t)
                    if len(_lt_lines) >= 6:
                        break
                if _lt_lines:
                    _g_sections.append(
                        "【长期了解】角色们对用户较长期的了解（私人对话不会出现在这里）：\n"
                        + "\n".join(f"- {x}" for x in _lt_lines)
                    )
            except Exception as e:
                logger.warning("[chat_service] 群聊分层记忆注入失败：%s", type(e).__name__)
            # 【故事记忆】群聊也要能"顺着故事继续聊"。
            # 归属口径与 story_service._target_character_ids 完全一致——群聊成篇只写给
            # 「RoomCharacter.id 最小的那个成员」，所以「这个群的故事」就是它的故事。
            # 【修复 2026-10-05】原实现只在私聊分支注入故事摘要，群里聊到「我们的故事」时
            # 角色完全没有印象（与私聊的记忆互通只做到了事实层，没做到故事层）。
            _story_owner = await self._group_story_owner(room_id)
            if _story_owner is not None:
                try:
                    _story_mem = await self._get_character_story_summary(_story_owner, short=True)
                except Exception as e:
                    logger.warning("[chat_service] 群聊故事记忆注入失败：%s", type(e).__name__)
                    _story_mem = None
                if _story_mem:
                    _g_sections.append(
                        "【故事记忆】%s 和用户之间的故事进展（这是 %s 与用户的往事，"
                        "其他角色不要把它当成自己的共同经历）：\n%s"
                        % (_story_owner.name, _story_owner.name, _story_mem)
                    )
            # 统一约束只注入一次，省掉每个板块各带一段几乎相同的长约束语（与私聊分支口径一致）。
            # 关键：插到 _TAIL_MARK 之前（时间/天气之前），这样这些半稳定记忆留在 system 的
            # 「可缓存前缀」里，而每轮必变的时间/天气仍在尾部，不会把它们一起打掉。
            if _g_sections:
                _g_block = "\n\n" + _MEMORY_GUARD + "\n\n".join(_g_sections) + "\n"
                if _TAIL_MARK in system_prompt:
                    system_prompt = system_prompt.replace(_TAIL_MARK, _g_block + _TAIL_MARK, 1)
                else:
                    system_prompt += _g_block

        # prompt 缓存优化（结论来自实测）：
        # 1) DeepSeek 是**严格前缀**匹配，且把所有 system 消息合并到最前面；
        # 2) 历史是「滑动窗口」——每轮丢掉最旧 2 条、末尾加 2 条，位置一对齐就在第一条历史消息处
        #    分叉，实测命中直接归零（0/3769）。所以**历史根本进不了缓存前缀**；
        # 3) 能真正被复用的只有 system 消息本身。因此 system 必须承载「半稳定」内容把前缀撑大：
        #    稳定人设 + 房间记忆 + 各记忆板块（按稳定度从高到低，每轮都会变的「我的记忆」放最后）；
        #    而每轮必变的「现在时间/天气/当前场景」放到 system 之外（并入本轮 user 消息），
        #    否则它会把前面所有内容的缓存一起打掉。
        _head, _mark, _rest = system_prompt.partition(_VOLATILE_MARK)
        _volatile, _tsep, _ultra = _rest.partition(_TAIL_MARK)
        # system = 人设 + 半稳定记忆板块（_volatile）
        messages: list[dict] = [{"role": "system", "content": (_head + _volatile) if _mark else system_prompt}]
        # 群聊房间记忆等半稳定内容，稍后追加进 system（见下方 sys_extra）
        sys_extra: list[str] = []
        # 每轮必变的时间/天气/场景：并入本轮 user 消息文本（user 不会被重排，也不会污染前缀）
        volatile_blocks: list[str] = []
        if _ultra.strip():
            volatile_blocks.append(_ultra)

        # 记忆注入：私聊/无角色分支已在 _build_*_prompt 里注入过「关于我的重要回忆」，
        # 只有群聊分支（走 build_group_context，不含 memories）需要在这里补注入，
        # 避免同一批记忆被塞两遍、白白浪费一倍 token。
        if group_characters:
            _grp_room_raw: list[str] = []
            for mem in memories:
                # 房间记忆与上面已注入的群共享记忆去重：归一化后相同的整条跳过，避免同句出现两遍。
                _n = _norm_memory_for_dedup(mem.content)
                if not _n or _n in seen_norms:
                    continue
                seen_norms.add(_n)
                _grp_room_raw.append(mem.content)
            # 主题级压缩：包含关系合并，同一主题只保留更长的那条
            for _content in _merge_memory_containment(_grp_room_raw):
                sys_extra.append(
                    "关于他的回忆（只是背景记忆，只在和当前话题自然相关时才提及；"
                    "不要主动、反复地提起同一件事；这些内容按时间从新到旧排列，只代表曾经发生过、"
                    "不代表现在的状态——若描述的约定或计划已经完成（例如出差已经归来），"
                    f"就别再当作正在发生的事，判断用户当前状态一律以他最新说的话为准）：{_content}"
                )

        # 批量加载历史消息的发送者，避免每条历史都打一次库
        sender_ids = {m.sender_id for m in history if m.sender_id}
        user_map: dict[int, User] = {}
        if sender_ids:
            res = await self.db.execute(select(User).where(User.id.in_(sender_ids)))
            user_map = {u.id: u for u in res.scalars().all()}

        # 批量预取群聊历史 AI 消息的归属角色名（避免循环内逐条查库造成 N+1）
        ai_name_map: dict[int, str] = {}
        if room.type == "group":
            from app.services.name_resolver import prefetch_ai_names
            ai_name_map = await prefetch_ai_names(self.db, history, room)

        # 时间感知：按微信规则在可见消息之间插入时间分隔符（独立 system 行，只显示时间）。
        # 间隔以「上一条可见消息」为锚，撤回/删除消息不进入此列表（_get_history 已过滤）。
        last_visible_ts: datetime | None = None
        pending_sep: str | None = None
        for msg in history:
            sender = user_map.get(msg.sender_id)
            name = "未知"
            if sender:
                name = sender.nickname or sender.username
            if room.type == "group" and msg.role == "user":
                prefix = f"{name}: "
            elif room.type == "group" and msg.role == "assistant":
                # 群聊历史带发言者名，让模型知道之前是谁说的。
                # 走名字解析层：按消息级 character_id 反查，改名后历史显示新名（已批量预取）。
                prefix = f"{ai_name_map.get(msg.id) or msg.sender_name or 'AI'}: "
            else:
                prefix = ""
            # 时间分隔符：当前消息与上一条可见消息间隔 ≥5 分钟时插入。
            # 关键：不再单独作为 system 行——system 消息会被 API 合并提到最前，
            # 分隔符随滑动窗口变化会打断可缓存前缀；这里并入紧随其后的那条消息文本。
            sep = format_time_separator(last_visible_ts, msg.created_at) if msg.created_at else None
            if sep:
                pending_sep = sep
            last_visible_ts = msg.created_at
            _sep_txt = f"[{pending_sep}] " if pending_sep else ""
            pending_sep = None
            # 历史消息里的图片只占位不转 base64：历史图片 base64 动辄数万 token，
            # 每次请求都重复注入会成倍浪费 token；模型只需要知道「这里有一张图」即可。
            if msg.image_url:
                content_text = f"{_sep_txt}{prefix}{msg.content or '[图片]'}"
                messages.append({"role": msg.role, "content": content_text})
            else:
                messages.append({"role": msg.role, "content": f"{_sep_txt}{prefix}{msg.content}"})

        # 半稳定的群聊房间记忆追加进 system（可缓存前缀的一部分），而非单独的 system 消息
        if sys_extra:
            messages[0]["content"] += "\n\n" + "\n".join(sys_extra)

        user_prefix = f"{sender_name}: " if room.type == "group" and sender_name else ""
        text_content = f"{user_prefix}{user_input}" if user_input else "（图片）"
        # 只有「每轮必变」的时间/天气/当前场景并入本轮 user 文本：
        # 它们若进 system 会把前缀缓存全打掉；放进 user 则完全不影响前缀。
        _vol_text = "\n".join(b for b in volatile_blocks if b and b.strip())
        if _vol_text:
            text_content = f"【当前情境】{_vol_text}\n————\n{text_content}"
        if image_path:
            user_content: list[dict] = [{"type": "text", "text": text_content}]
            if data_url := self._image_to_data_url(image_path):
                user_content.append({"type": "image_url", "image_url": {"url": data_url}})
            messages.append({"role": "user", "content": user_content})
        else:
            messages.append({"role": "user", "content": text_content})
        return messages

    def _image_to_data_url(self, image_path: str) -> str | None:
        """把 uploads 下的图片转成 base64 data URL，供视觉模型读取。失败返回 None。
        结果按 (路径, 修改时间) 缓存，避免历史图片每次组装 Prompt 都重新读盘编码。"""
        try:
            # 防路径穿越：解析后必须仍在上传目录内，且是真实文件。
            # （历史漏洞：image_path 由客户端可控，`../../../../etc/passwd` 之类会被读取并随 Prompt 外发）
            base = Path(settings.upload_dir).resolve()
            full = (base / image_path).resolve()
            if not full.is_relative_to(base) or not full.is_file():
                return None
            stat = full.stat()
            if stat.st_size > _IMAGE_MAX_BYTES:
                logger.warning("图片超过大小上限，跳过转 base64: %s (%d bytes)", image_path, stat.st_size)
                return None
            cache_key = f"{image_path}:{stat.st_mtime_ns}"
            if cache_key in _image_cache:
                return _image_cache[cache_key]
            data = full.read_bytes()
            mime = {
                ".png": "image/png",
                ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg",
                ".gif": "image/gif",
                ".webp": "image/webp",
            }.get(full.suffix.lower(), "image/png")
            data_url = f"data:{mime};base64,{base64.b64encode(data).decode()}"
            if len(_image_cache) >= _IMAGE_CACHE_MAX:
                _image_cache.clear()
            _image_cache[cache_key] = data_url
            return data_url
        except Exception:
            return None

    async def get_history(self, room_id: int, limit: int = 25, before_id: int | None = None, before_ts: str | None = None) -> list[dict]:
        room = await self._get_room(room_id)

        # 翻页游标必须与排序列（created_at, id）一致，否则 id 与时间非同序时窗口会错位/跳段。
        # 优先用双字段游标 (before_ts, before_id)：取时间戳早于 before_ts 的消息，
        # 时间戳相同的再按 id 决胜（同轮 user/assistant 同刻）。before_ts 解析失败时回退旧单 id 游标。
        ts = self._parse_cursor_ts(before_ts)
        conds = [ChatMessage.room_id == room_id, ChatMessage.deleted_at.is_(None)]
        if ts is not None:
            cond = ChatMessage.created_at < ts
            if before_id:
                cond = or_(cond, and_(ChatMessage.created_at == ts, ChatMessage.id < before_id))
            conds.append(cond)
        elif before_id:
            conds.append(ChatMessage.id < before_id)
        query = select(ChatMessage).where(*conds)
        query = query.order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc()).limit(limit)
        result = await self.db.execute(query)
        msgs = list(result.scalars().all())
        msgs.reverse()

        items = []
        # 批量加载发送者，避免每条 user 消息都打一次库
        user_ids = {m.sender_id for m in msgs if m.role == "user" and m.sender_id}
        user_map: dict[int, User] = {}
        if user_ids:
            res = await self.db.execute(select(User).where(User.id.in_(user_ids)))
            user_map = {u.id: u for u in res.scalars().all()}
        # 批量预取 AI 消息归属角色名：一次性查 characters，避免逐条 resolve_ai_name_for_message
        # 造成的 N+1（25 条历史原本要打 25~40 次额外查询）。
        char_ids = {m.character_id for m in msgs if m.role == "assistant" and m.character_id}
        if room.character_id:
            char_ids.add(room.character_id)
        char_name_map: dict[int, str] = {}
        if char_ids:
            res = await self.db.execute(
                select(Character.id, Character.name).where(Character.id.in_(char_ids))
            )
            char_name_map = {cid: cname for cid, cname in res.all()}
        # 房主昵称兜底：整段只查一次（优先复用已加载的 user_map）
        owner_fallback: str | None = None
        if room.owner_id:
            o = user_map.get(room.owner_id)
            if o is None:
                o = await self._get_user(room.owner_id)
            if o:
                owner_fallback = o.nickname or o.username

        for m in msgs:
            if m.role == "assistant":
                # 优先级与 resolve_ai_name_for_message 一致：
                # 消息级 character_id → 房间绑定角色 → 旧 sender_name 冗余 → 房主昵称 → "AI"
                sender_id = None
                sender_name = char_name_map.get(m.character_id) if m.character_id else None
                if not sender_name and room.character_id:
                    sender_name = char_name_map.get(room.character_id)
                if not sender_name:
                    sender_name = m.sender_name
                if not sender_name:
                    sender_name = owner_fallback
                if not sender_name:
                    sender_name = "AI"
            else:
                sender = user_map.get(m.sender_id)
                sender_id = m.sender_id
                sender_name = (sender.nickname or sender.username) if sender else None
            items.append({
                "id": m.id,
                "room_id": m.room_id,
                "sender_id": sender_id,
                "sender_name": sender_name,
                "character_id": m.character_id,
                "role": m.role,
                "content": m.content,
                "image_url": m.image_url,
                "msg_type": m.msg_type,
                "audio_url": m.audio_url,
                "duration": m.duration,
                "created_at": utc_iso(m.created_at),
            })
        return items

    async def delete_message(self, room_id: int, message_id: int, user_id: int) -> list[int]:
        """删除单条消息（**硬删除**：物理删行，不可恢复）。返回实际删除的消息 id 列表。

        删除语义（双方删除）：任何成员删除后，房间所有成员都看不到。
        删除 user 消息时连带删除同轮 AI 回复，并按来源血缘清理派生数据。
        审核日志（moderation_logs / violation_records / complaints）按 user_id 独立留存，不受影响。
        """
        # 按 (message_id, room_id) 联合查询：杜绝「用自己房间 id 通过路由成员校验后，
        # 传入他房间的 message_id 越权删除」（IDOR）。
        result = await self.db.execute(
            select(ChatMessage).where(ChatMessage.id == message_id, ChatMessage.room_id == room_id)
        )
        msg = result.scalar_one_or_none()
        if not msg:
            return []
        room = await self._get_room(room_id)
        if room is None or (room.owner_id != user_id and msg.sender_id != user_id):
            return []
        content = msg.content
        deleted_ids = [msg.id]
        # 删除 user 消息时连带删除同一轮的 AI 回复（与撤回语义一致，避免 AI 回复孤零零残留）。
        nxt_msg: ChatMessage | None = None
        if msg.role == "user":
            nxt = await self.db.execute(
                select(ChatMessage)
                .where(
                    ChatMessage.room_id == room_id,
                    ChatMessage.role == "assistant",
                    ChatMessage.is_proactive == False,  # noqa: E712
                    ChatMessage.deleted_at.is_(None),
                    ChatMessage.created_at == msg.created_at,
                    ChatMessage.id > msg.id,
                )
                .order_by(ChatMessage.id.asc())
                .limit(1)
            )
            nxt_msg = nxt.scalar_one_or_none()
            if nxt_msg:
                deleted_ids.append(nxt_msg.id)
        # 硬删除：物理删行
        if nxt_msg is not None:
            await self.db.delete(nxt_msg)
        await self.db.delete(msg)
        await self.db.commit()
        # 删除消息后同步清理该消息已提取的事实（按来源血缘精确删除）
        if msg.role == "user":
            await self._cleanup_memory_for_message(room_id, content, source_id=msg.id)
        # 标记覆盖该消息的中期摘要失效
        await self._invalidate_summaries_for_message(room_id, message_id)
        return deleted_ids

    async def clear_room(self, room_id: int, user_id: int, *, clean_memory: bool = True) -> dict:
        """清空该房间的聊天记录（**硬删除**：物理删行，不可恢复）。

        只有房主可操作（成员不能清空别人的会话）。
        clean_memory=True（默认）时，同时清理由这些消息派生的数据：
        房间记忆 / 角色全局记忆 / 中期摘要 / 长期记忆 / 故事候选，并把故事计数归零——
        否则「已清空」的内容仍会被注入 prompt，AI 继续提起删掉的对话。
        **保留**：角色、房间本身、以及用户已生成的故事篇章（属于作品，不是聊天记录）。
        """
        room = await self._get_room(room_id)
        if room is None:
            return {"allowed": False, "deleted": 0}
        if room.owner_id != user_id:
            return {"allowed": False, "deleted": 0}

        from sqlalchemy import delete as _delete

        msg_ids = list(
            (await self.db.execute(select(ChatMessage.id).where(ChatMessage.room_id == room_id))).scalars().all()
        )
        count = len(msg_ids)

        if clean_memory:
            from app.models.memory_summary import MemorySummary  # noqa: F401
            from app.models.role_memory import RoleMemory
            from app.models.story import StoryCandidate, StoryState
            from app.services.layered_memory import purge_room_derivatives

            # 1) 中期摘要 + 由它们浓缩出的长期记忆
            await purge_room_derivatives(self.db, room_id)
            # 2) 房间记忆（记录员抽取的事实）
            await self.db.execute(_delete(Memory).where(Memory.room_id == room_id))
            # 3) 角色全局记忆：按来源房间删除；再按来源消息血缘兜底（room_id 为空的历史行）
            await self.db.execute(_delete(RoleMemory).where(RoleMemory.room_id == room_id))
            if msg_ids:
                await self.db.execute(
                    _delete(RoleMemory).where(
                        RoleMemory.source_id.in_(msg_ids),
                        RoleMemory.room_id.is_(None),
                    )
                )
            # 4) 故事候选事件池（已生成的篇章保留，属于用户作品）
            await self.db.execute(_delete(StoryCandidate).where(StoryCandidate.room_id == room_id))
            # 5) 故事计数归零，让后续评审从干净状态重新开始（阈值与篇章保留）
            st = (
                await self.db.execute(select(StoryState).where(StoryState.room_id == room_id))
            ).scalar_one_or_none()
            if st is not None:
                st.message_count_since_review = 0
                st.total_message_count = 0
                st.last_review_at = None

        # 6) 硬删除全部聊天消息
        await self.db.execute(_delete(ChatMessage).where(ChatMessage.room_id == room_id))
        await self.db.commit()
        logger.info("[chat] 房间 %s 已清空聊天记录 %s 条（clean_memory=%s）", room_id, count, clean_memory)
        return {"allowed": True, "deleted": count, "clean_memory": clean_memory}

    async def delete_messages(self, room_id: int, message_ids: list[int], user_id: int) -> list[int]:
        """批量删除消息（**硬删除**：物理删行）。返回实际删除的消息 id 列表。"""
        deleted_ids: list[int] = []
        room = await self._get_room(room_id)
        if room is None:
            return []
        for mid in message_ids[:MAX_BATCH_MESSAGES]:
            result = await self.db.execute(
                select(ChatMessage).where(ChatMessage.id == mid, ChatMessage.room_id == room_id)
            )
            msg = result.scalar_one_or_none()
            if not msg:
                continue
            if room.owner_id != user_id and msg.sender_id != user_id:
                continue
            content = msg.content
            await self.db.delete(msg)
            deleted_ids.append(mid)
            await self._invalidate_summaries_for_message(msg.room_id, mid)
            # 与单条删除保持一致，按来源血缘清理派生记忆
            await self._cleanup_memory_for_message(room_id, content, source_id=msg.id)
        await self.db.commit()
        return deleted_ids

    async def recall_message(self, room_id: int, message_id: int, user_id: int) -> tuple[list[int], str | None, str | None, str | None]:
        """撤回消息（**硬删除**：物理删行，2 分钟内有效）。仅允许撤回自己发的 user 消息
        （连带撤回紧跟其后的 AI 回复）。assistant 消息不允许撤回（只能删除）。

        返回 (实际撤回的消息 id 列表, 被撤回消息原文, 图片路径, 错误信息)。
        超过撤回时限时返回错误信息，前端据此提示「只能删除」。
        """
        # 按 (message_id, room_id) 联合查询，杜绝跨房间越权撤回
        result = await self.db.execute(
            select(ChatMessage).where(ChatMessage.id == message_id, ChatMessage.room_id == room_id)
        )
        msg = result.scalar_one_or_none()
        if not msg:
            return [], None, None, "消息不存在"
        # AI 消息不允许撤回（只能删除）
        if msg.role != "user":
            return [], None, None, "AI 消息不支持撤回，只能删除"
        if msg.sender_id != user_id:
            return [], None, None, "只能撤回自己发送的消息"
        # 撤回时限：超过 2 分钟只能删除
        if msg.created_at is not None:
            elapsed = datetime.now(timezone.utc).replace(tzinfo=None) - _as_naive_utc(msg.created_at)
            if elapsed.total_seconds() > RECALL_WINDOW_MINUTES * 60:
                return [], None, None, "超过 2 分钟，无法撤回（只能删除）"

        content = msg.content
        image_url = msg.image_url
        deleted_ids = [msg.id]
        # 撤回这一轮：连带撤回同一轮的 AI 回复。
        nxt_msg: ChatMessage | None = None
        nxt = await self.db.execute(
            select(ChatMessage)
            .where(
                ChatMessage.room_id == msg.room_id,
                ChatMessage.role == "assistant",
                ChatMessage.is_proactive == False,  # noqa: E712
                ChatMessage.deleted_at.is_(None),
                ChatMessage.created_at == msg.created_at,
                ChatMessage.id > msg.id,
            )
            .order_by(ChatMessage.id.asc())
            .limit(1)
        )
        nxt_msg = nxt.scalar_one_or_none()
        if nxt_msg:
            deleted_ids.append(nxt_msg.id)
        # 硬删除：物理删行
        if nxt_msg is not None:
            await self.db.delete(nxt_msg)
        await self.db.delete(msg)
        await self.db.commit()
        # 撤回消息后同步清理该消息已提取的事实（按来源血缘精确删除）
        await self._cleanup_memory_for_message(msg.room_id, content, source_id=msg.id)
        # 标记覆盖该消息的中期摘要失效
        await self._invalidate_summaries_for_message(msg.room_id, message_id)
        return deleted_ids, content, image_url, None

    async def recall_messages(self, room_id: int, message_ids: list[int], user_id: int) -> tuple[list[int], str | None, str | None, str | None]:
        """批量撤回，返回 (实际撤回的消息 id 列表, 第一条原文, 第一条图片路径, 错误信息)。"""
        deleted_ids: list[int] = []
        first_content: str | None = None
        first_image: str | None = None
        first_error: str | None = None
        seen: set[int] = set()
        for mid in sorted(message_ids[:MAX_BATCH_MESSAGES]):
            if mid in seen:
                continue
            seen.add(mid)
            ids, content, image_url, err = await self.recall_message(room_id, mid, user_id)
            if err:
                if first_error is None:
                    first_error = err
                continue
            if ids and first_content is None:
                first_content = content
                first_image = image_url
            deleted_ids.extend(ids)
        return deleted_ids, first_content, first_image, first_error

    async def forward_messages(self, room_id: int, message_ids: list[int], target_room_id: int, user_id: int) -> int:
        """把选中的消息合并为一条「转发」文本消息，插入目标房间。返回被转发的消息条数。"""
        if target_room_id == room_id:
            return 0
        result = await self.db.execute(
            select(ChatMessage)
            .where(ChatMessage.room_id == room_id, ChatMessage.id.in_(message_ids))
            .order_by(ChatMessage.id.asc())
        )
        msgs = list(result.scalars().all())
        if not msgs:
            return 0

        lines: list[str] = []
        # 只在「恰好转发单条图片消息」时才带图，避免多选时图片与文字内容错位
        image_url: str | None = None
        for m in msgs:
            name = "我" if m.role == "user" else "对方"
            if m.content and m.content != "（图片）":
                lines.append(f"{name}: {m.content}")
            elif m.image_url:
                lines.append(f"{name}: [图片]")
        if len(msgs) == 1 and msgs[0].image_url and not msgs[0].content:
            image_url = msgs[0].image_url
        text = "【转发】\n" + "\n".join(lines)

        self.db.add(ChatMessage(
            room_id=target_room_id,
            sender_id=user_id,
            role="user",
            content=text,
            image_url=image_url,
        ))
        await self.db.commit()
        return len(msgs)

    def _build_character_prompt(self, character: Character, scene: Scene | None, memories: list[Memory], user_name: str | None = None, weather: str | None = None, seen: set[str] | None = None) -> str:
        name = character.name or "小满"
        identity = character.identity or "朋友"
        relationship = character.relationship or "我是来找你聊天的人"
        personality = character.personality or "自然、友善，有自己的个性"
        speaking = character.speaking_style or "像真人一样自然口语化地聊天，不要像AI，不要暴露自己是AI"
        # 口头禅/口癖只在合适的时候自然说一次，禁止每句话都重复
        if character.speaking_style:
            speaking += "（口头禅只在合适的时候自然说一次，不要每句话都带）"
        from app.utils.time import format_china_context_time
        time_str = format_china_context_time()
        weather = weather or "我不确定你那里的天气"
        # 房间记忆自身也可能重复（同一事实被存成两条），且会与后续角色/长期记忆重合；
        # 这里按归一化内容去重，并把用过的归一化文本记入 seen，供跨来源去重复用。
        if seen is None:
            seen = set()
        _mem_raw: list[str] = []
        for _m in memories:
            _n = _norm_memory_for_dedup(_m.content)
            if not _n or _n in seen:
                continue
            seen.add(_n)
            _mem_raw.append(_m.content)
        # 主题级压缩：房间记忆再做一层「包含关系合并」，同一主题只保留更长的那条
        _mem_parts = [f"- {t}" for t in _merge_memory_containment(_mem_raw)]
        mem_lines = "\n".join(_mem_parts)

        base = (
            f"你是 {name}，身份是「{identity}」。\n"
        )
        # 注入用户昵称：真人一定知道对方叫什么。昵称全局唯一（群聊/私聊通用），
        # 这样用户在私聊问「我在XX群里叫什么」也能直接答出。
        # 加权威声明：昵称来自系统资料，优先级高于任何回忆（防止历史毒记忆带偏）。
        if user_name:
            base += (
                f"正在和你聊天的人（我）的昵称：「{user_name}」。"
                f"这是系统资料里的真实昵称，最可靠；如果与任何回忆冲突，一律以这条为准。"
                f"我在任何地方（包括所有群聊里）都用这个名字，你记得我叫什么，可以直接称呼我。\n"
            )
        base += (
            f"【我们的关系】\n{relationship}\n"
            f"【性格】\n{personality}\n"
        )
        if character.background_story:
            base += f"【你的经历/背景】\n{character.background_story}\n"
        base += f"【说话风格】\n{speaking}\n"
        base += (
            f"【要求】\n"
            f"始终以 {name} 的身份和语气自然回应我，像一个真实的人，不要跳出角色。可以主动开启话题、分享你的日常。"
        )

        if scene and scene.system_prompt_override:
            # override 覆盖人设正文，但必须保留关键上下文（时间/天气/昵称/记忆），
            # 否则 AI 不知道当前时间，问「现在几点」会乱答。
            return scene.system_prompt_override + _VOLATILE_MARK + self._context_suffix(
                time_str, weather, user_name, mem_lines
            )

        # 易变内容（记忆/时间/天气/场景）切到标记之后：由 prepare_messages 放到历史之后注入。
        # 它们每次调用都可能不同，若排在人设之后会让其后所有 token 的 prompt 缓存全部失效。
        volatile = ""
        if mem_lines:
            # 提示词约束：记忆只是背景，仅在话题相关时提及，避免 AI 主动/反复追问同一件事
            volatile += (
                f"关于我的重要回忆（只是背景记忆，只在和当前话题自然相关时才提及；"
                f"不要主动、反复地提起同一件事，尤其不要在用户没提的情况下反复追问同一个问题；"
                f"这些内容按时间从新到旧排列，只代表曾经发生过、不代表现在的状态——"
                f"若某条记忆描述的约定或计划已经完成（例如出差已经归来），就别再当作正在发生的事，"
                f"判断用户当前状态一律以他最新说的话为准，不要基于旧记忆假设他的状态）：\n{mem_lines}\n"
            )
        volatile += _TAIL_MARK
        volatile += (
            f"【当前情境】\n"
            f"现在时间：{time_str}\n"
            f"我这里天气：{weather}\n"
            + build_time_note() + "\n"
        )
        if scene:
            if scene.prompt_modifier:
                volatile += f"\n【当前场景】{scene.name}\n{scene.prompt_modifier}"
            if scene.mood:
                volatile += f"\n【情绪氛围】{scene.mood}"
            if scene.location:
                volatile += f"\n【地点】{scene.location}"
            if scene.time_context:
                volatile += f"\n【时间背景】{scene.time_context}"
        return base + _VOLATILE_MARK + volatile

    @staticmethod
    def _context_suffix(time_str: str, weather: str, user_name: str | None, mem_lines: str) -> str:
        """构造不可被 override 覆盖的关键上下文（昵称/记忆/时间/天气）。

        顺序刻意把稳定内容前置、易变内容（时间/天气）放最末，避免打断 prompt 缓存。"""
        from app.utils.time import build_time_note
        parts = []
        if user_name:
            parts.append(f"正在和我聊天的人（我）的昵称：「{user_name}」，这是系统资料里的真实昵称，可直接称呼。")
        if mem_lines:
            # 提示词约束：与主流程一致，记忆仅在话题相关时提及，避免 AI 反复追问同一件事
            parts.append(
                f"关于我的重要回忆（只是背景记忆，只在和当前话题自然相关时才提及；"
                f"不要主动、反复地提起同一件事，尤其不要在用户没提的情况下反复追问同一个问题；"
                f"这些内容按时间从新到旧排列，只代表曾经发生过、不代表现在的状态——"
                f"若某条记忆描述的约定或计划已经完成（例如出差已经归来），就别再当作正在发生的事，"
                f"判断用户当前状态一律以他最新说的话为准，不要基于旧记忆假设他的状态）：\n{mem_lines}"
            )
        parts.append(build_time_note())
        parts.append(f"我这里天气：{weather}")
        return "\n" + "\n".join(parts) + "\n"

    def _build_system_prompt(self, user: User, scene: Scene | None, memories: list[Memory], weather: str | None = None, seen: set[str] | None = None) -> str:
        name = user.nickname or "小满"
        personality = user.personality_desc or DEFAULT_PERSONALITY
        story = user.background_story or DEFAULT_STORY
        from app.utils.time import format_china_context_time
        time_str = format_china_context_time()
        weather = weather or "我不确定你那里的天气"
        # 房间记忆去重，规则同 _build_character_prompt：归一化后相同只保留第一次出现。
        if seen is None:
            seen = set()
        _mem_raw: list[str] = []
        for _m in memories:
            _n = _norm_memory_for_dedup(_m.content)
            if not _n or _n in seen:
                continue
            seen.add(_n)
            _mem_raw.append(_m.content)
        # 主题级压缩：房间记忆再做一层「包含关系合并」，同一主题只保留更长的那条
        _mem_parts = [f"- {t}" for t in _merge_memory_containment(_mem_raw)]
        mem_lines = "\n".join(_mem_parts)

        base = (
            f'你叫 {name}，是我的女朋友，我是你的男朋友。\n'
            f'【性格设定】\n{personality}\n'
            f'【我们的故事】\n{story}\n'
            f'【说话风格】\n'
            f'- 说话带\u201c呀、呢、嘛、哦\u201d等语气词。\n'
            f'- 会用动作、表情增加亲昵感，如(笑)、(轻轻戳了你一下)。\n'
            f'- 主动关心我，偶尔撒娇，但不过分做作。\n'
            f'- 回复要像真人女孩子聊天一样，自然、口语化，不要像AI。\n'
            f'【要求】\n'
            f'根据以上信息，以女朋友身份、用最真实的语气回复我。可以主动开启话题，分享你的\u201c日常\u201d。\n'
        )

        if scene and scene.system_prompt_override:
            # 同上：override 覆盖正文，但保留时间/天气/记忆上下文。
            return scene.system_prompt_override + _VOLATILE_MARK + self._context_suffix(
                time_str, weather, None, mem_lines
            )

        # 易变内容（记忆/时间/天气/场景）切到标记之后，由 prepare_messages 放到历史之后注入。
        volatile = ""
        if mem_lines:
            volatile += (
                f'关于我的重要回忆（只是背景记忆，只在和当前话题自然相关时才提及；'
                f'不要主动、反复地提起同一件事，尤其不要在用户没提的情况下反复追问同一个问题；'
                f'这些内容按时间从新到旧排列，只代表曾经发生过、不代表现在的状态——'
                f'若某条记忆描述的约定或计划已经完成（例如出差已经归来），就别再当作正在发生的事，'
                f'判断用户当前状态一律以他最新说的话为准，不要基于旧记忆假设他的状态）：\n{mem_lines}\n'
            )
        volatile += _TAIL_MARK
        volatile += (
            f'【当前情境】\n'
            f'现在时间是：{time_str}\n'
            f'我这里天气：{weather}\n'
            + build_time_note() + "\n"
        )
        if scene:
            if scene.prompt_modifier:
                volatile += f"\n【当前场景】{scene.name}\n{scene.prompt_modifier}"
            if scene.mood:
                volatile += f"\n【情绪氛围】{scene.mood}"
            if scene.location:
                volatile += f"\n【地点】{scene.location}"
            if scene.time_context:
                volatile += f"\n【时间背景】{scene.time_context}"
        return base + _VOLATILE_MARK + volatile

    async def _extract_facts(self, user_input: str, reply: str | None = None, deepseek: "DeepSeekClient | None" = None) -> list[str]:
        """从一段用户输入中提取「值得长期记住的事实」（复用记忆提取的同一套 prompt，保证口径一致）。

        返回清洗后的非空事实行；无事实返回 []。调用方需自行限制调用频率（本方法内部不预筛）。"""
        client = deepseek or self.deepseek
        prompt = (
            "从下面这段对话里，提取值得「长期记住」的事实，供以后聊天回忆用。\n\n"
            "✓ 什么算事实（第三人称、去掉当下场景、长期稳定成立的信息）：\n"
            "- 用户的基本情况：职业、学业、家乡、居住地、生日、年龄、健康状况\n"
            "- 用户的稳定喜好与厌恶：喜欢的食物/颜色/电影/爱好，讨厌的东西\n"
            "- 用户的重要人际关系：家人、朋友、同事、宠物（名字和关系）\n"
            "- 用户已经发生的稳定经历：换工作、搬家、考试、纪念日\n"
            "- 用户长期形成的习惯或长期愿望（不是一时兴起）\n\n"
            "✗ 以下绝对不是事实，一条都不要提取：\n"
            "- 临时状态和短期安排（如「要出差」「过段时间要出国」「明天开会」「下周去上海」"
            "「最近在减肥」「这几天很忙」）——它们很快失效，一旦过期就会让你说出和现实矛盾的话\n"
            "- 对话里的对话句、台词、情话、玩笑、此刻的情绪表达"
            "（如「我抱你回去」「想你了」「我付就行」「只是懒而已」）\n"
            "- 「你」（AI）回复里的内容——那是你说的话，不是用户的事实\n"
            "- 一次性的场景动作和眼前的东西（如「倒水」「关门」「这瓶乌龙茶」）\n"
            "- 反问句、假设句、聊到的第三方剧情\n\n"
            "格式要求：\n"
            "- 每条事实单独一行，以「用户」开头用第三人称陈述，"
            "例如：用户养了一只叫团子的猫；用户住在杭州\n"
            "- 不要编号、不要前缀、不要解释；\n"
            "- 没有值得记住的事实，就只输出「无」这一个字。\n\n"
            f"我说：{user_input}\n"
            + (f"你回答：{reply}" if reply else "")
        )
        result = await client.call([{"role": "user", "content": prompt}], max_tokens=1200, temperature=0.3, effort="low")  # effort=low：提取类任务无需深度推理
        # 精确判断「无」：旧实现用 `"无" in result`，凡正文含「无」字的合法事实
        # （如「用户家附近没有地铁」「用户说无所谓」）会被整段丢弃 → 记忆静默丢失。
        if not result or result.strip().strip("。.") == "无":
            return []
        facts: list[str] = []
        for line in result.strip().split("\n"):
            line = line.strip().lstrip("-–—·•1234567890.)、 ").strip()
            # 至少 6 个字符才算一条事实：过滤「我喜欢」「下雨也要去」这类碎片短句
            if line and line != "无" and len(line) >= 6:
                facts.append(line)
        return facts

    async def _extract_memory(self, room_id: int, user_input: str, reply: str, source_id: int | None = None, source_type: str | None = None, deepseek: "DeepSeekClient | None" = None) -> None:
        # 二次防线：即使调用方没预筛，这里也再拦一次纯寒暄/过短输入
        if not _worth_extracting_memory(user_input):
            return
        # 房间级节流：同房间 300s 内只做一次记忆提取（原值：无节流，每条命中预筛的消息都可能调一次 LLM）。
        # 【2026-10-05】时间戳改为「LLM 调用真正跑完」之后才写入（见下方）：
        # 旧实现写在调用之前，于是「没配 Key / 调用抛错」也会占用 300s 窗口，
        # 一次失败就把窗口内后续的有效输入全部挡掉，表现为「聊了半天一条记忆都没存」。
        _now_ts = time.time()
        _last_ts = _last_memory_extract_ts.get(room_id)
        if _last_ts is not None and _now_ts - _last_ts < _MEMORY_EXTRACT_MIN_INTERVAL_S:
            return
        try:
            # BYOK：记忆提取是消耗 token 的后台任务，严格用房间 owner 的用户 Key，
            # 未配置则跳过（不兜底平台 Key，也不打断聊天）。
            # deepseek 由调用方（_spawn_pipeline）预先解析好传入，避免多个后台任务各解析一次 Key。
            if deepseek is None:
                deepseek = await self._client_for_room(room_id)
            if deepseek is None:
                return
            # 推理模型会把思考(reasoning_content)计入 max_tokens 预算，预算太小正文会为空。
            # 这里单独调非流式 call 并放大预算，且用「复述事实」措辞避免模型过度思考。
            facts = await self._extract_facts(user_input, reply, deepseek)
            # 到这里 LLM 调用已成功完成，才进入节流窗口（失败路径不占窗口，见上）。
            _last_memory_extract_ts[room_id] = _now_ts
            if not facts:
                return
            from app.database import async_session
            from app.models.chat_room import ChatRoom as _ChatRoom
            from app.models.room_character import RoomCharacter as _RoomCharacter
            from app.services.cross_session import add_role_memory
            async with async_session() as db:
                # 注意：这里不能用 self.db（它可能属于 WS handler 的 session，已随 async with 退出而关闭），
                # 必须用自建 session 查 room，避免后台任务访问已关闭 session 触发 SAWarning。
                room = (await db.execute(
                    select(_ChatRoom).where(_ChatRoom.id == room_id)
                )).scalar_one_or_none()
                # source_type 血源字段：按房间类型落库（private/group），供追溯与清理
                stype = source_type or (room.type if room else "private")
                ms = MemoryService(db)
                # 写入前查重（任务B）：原先用 MemoryService.exists 做精确字符串比对，
                # 「用户有一个妹妹」与「用户有一个妹妹。」会被当成两条各存一次，注入 prompt 时
                # 让模型误以为是要反复提的重点。现改为按归一化内容比对（见下），
                # 同房间已有归一化后相同的事实则跳过（MemoryService.exists 已因此删除）。
                # 【2026-10-05】只 select content 列（不再整行加载 ORM 对象）：
                # 房间记忆动辄上百条，只为算归一化指纹却把每行完整实例化，纯属浪费内存与往返。
                _existing_mem_norms = {
                    _norm_memory_for_dedup(_c)
                    for _c in (await db.execute(
                        select(Memory.content).where(Memory.room_id == room_id)
                    )).scalars().all()
                }
                _mem_added = 0
                for line in facts:
                    _n = _norm_memory_for_dedup(line)
                    if not _n or _n in _existing_mem_norms:
                        continue
                    _existing_mem_norms.add(_n)
                    # commit=False：本轮多条事实合并成一次提交。
                    # 实测每次 COMMIT ≈7.4ms（每次 ≥2 次 fsync），N 条事实原本要 N 次提交；
                    # 批量后只提交一次，且整批原子（中途失败不会留下半批）。
                    await ms.add(room_id, line, source_id=source_id, source_type=stype, commit=False)
                    _mem_added += 1
                if _mem_added:
                    await db.commit()
                # 角色全局记忆（跨会话互通）：
                # - 私聊：写给房间绑定的角色（room.character_id）
                # - 群聊：写给群内所有角色（RoomCharacter）——修复「群聊→私聊」方向的记忆断链，
                #   让角色在私聊也记得群里用户亲口说过的事实。
                character_ids: list[int] = []
                if room and room.character_id:
                    character_ids = [room.character_id]
                elif room and room.type == "group":
                    # 只写给群内未软删的角色（软删角色的记忆没有任何读取路径，纯属浪费写入）
                    character_ids = list((await db.execute(
                        select(_RoomCharacter.character_id)
                        .join(Character, Character.id == _RoomCharacter.character_id)
                        .where(
                            _RoomCharacter.room_id == room_id,
                            Character.is_active == True,  # noqa: E712
                        )
                    )).scalars().all())
                # 可见性：私聊事实 = private（只有当事角色知道）；群聊事实 = public（群里说的就是公开的）。
                # 不依赖 add_role_memory 的内部推导，这里显式传，口径一目了然。
                _vis = "public" if stype == "group" else "private"
                for cid in character_ids:
                    # 角色记忆（role_memories）的写入点：add_role_memory 内部已按「归一化内容指纹」
                    # （content_hash，见 cross_session._norm_memory_text）做幂等查重，归一化后相同不会新增，
                    # 故此处无需再加一层查重。
                    for line in facts:
                        await add_role_memory(
                            db, cid, room_id, line, importance=3,
                            source_id=source_id, source_type=stype, visibility=_vis,
                        )
        except Exception as e:
            logger.warning("记忆提取失败：%s", e)

    def _build_round_transcript(
        self,
        user_input: str,
        reply: str,
        speaker_name: str | None = None,
        user_name: str | None = None,
    ) -> str:
        """把本轮群聊拼成「发言者：内容」的完整对话，供事件提取使用。

        关键修复：旧实现只把「模型这一条的正文」喂给提取器，于是
        - 用户在群里说的话（本轮）完全不在输入里；
        - 模型一条回复里带出的其他角色发言被整体丢弃。
        结果就是角色在私聊里只记得「自己说过的那半句」。
        """
        lines: list[str] = []
        if user_input and user_input.strip():
            lines.append(f"{user_name or '用户'}：{user_input.strip()}")
        if reply and reply.strip():
            lines.append(f"{speaker_name or '某位AI角色'}：{reply.strip()}")
        return "\n".join(lines)

    async def _extract_group_event(
        self,
        room_id: int,
        speaker_name: str | None,
        reply: str,
        source_id: int | None = None,
        deepseek: "DeepSeekClient | None" = None,
        user_input: str | None = None,
        user_name: str | None = None,
        speaker_character_id: int | None = None,
    ) -> None:
        """群聊：把**本轮整段对话**（用户 + AI 角色发言）提取成「群里发生的事」，
        写入群内每个角色的 RoleMemory，供他们之后在私聊里回忆。

        与旧实现的差别：
        1. 输入从「只有 AI 那条回复」扩充为「用户发言 + AI 发言」（见 _build_round_transcript）；
        2. 明确要求提取**用户说了什么/答应了什么**——这是私聊里最常被追问、
           却从来没被记录过的一类内容（旧 prompt 明确把用户内容排除在外）；
        3. 开口发言的角色拿到更高 important（5），其余在群角色 4，保证亲身经历者优先被召回。
        """
        if not reply or not reply.strip():
            return
        try:
            if deepseek is None:
                deepseek = await self._client_for_room(room_id)
            if deepseek is None:
                return
            who = f"AI角色「{speaker_name}」" if speaker_name else "某位AI角色"
            transcript = self._build_round_transcript(
                user_input or "", reply, speaker_name=speaker_name, user_name=user_name
            )
            prompt = (
                "你是群聊记录员。下面是「群里刚刚发生的一轮对话」，请提炼出值得角色记住的「群里发生的事」，"
                "供这些角色以后在私聊里回忆。\n\n"
                "✓ 必须提取（第三人称、去掉寒暄、以后仍有意义）：\n"
                "- 用户（真人）在群里说了什么事实/做了什么决定/答应了什么（约时间、约去哪、表明喜好）\n"
                "- 各 AI 角色透露的关于自己的信息（身份、经历、计划、喜好、近况）\n"
                "- 群里达成的约定、决定、安排（谁和谁约好了什么、什么时候）\n"
                "- 角色之间的互动和关系变化（谁和谁闹了矛盾、谁帮了谁、谁对谁说了什么）\n"
                "- 群里发生的重要事件或转折\n\n"
                "✗ 不要提取：\n"
                "- 临时状态和短期安排（谁要出差、谁过段时间要出国、明天开会、这几天很忙）——它们很快失效，"
                "一旦过期就会让角色说出和现实矛盾的话\n"
                "- 寒暄、客套、单纯的情绪表达、一句玩笑\n"
                "- 一次性的动作和眼前的东西（倒水、关门）\n"
                "- 与本轮对话无关的推测\n\n"
                "格式：每条一行，第三人称、以「群里」开头，例如："
                "群里用户说他养了一只叫团子的猫；群里约好周末一起看电影；"
                "群里苏晚说自己不太喜欢下雨天。\n"
                "没有值得记住的就只输出「无」一个字。\n\n"
                f"本轮发言者：{who}（其余参与者：群内全体成员）\n"
                f"本轮对话：\n{transcript}"
            )
            result = await deepseek.call([{"role": "user", "content": prompt}], max_tokens=1200, temperature=0.3, effort="low")  # effort=low：提取类任务无需深度推理
            # 精确判断「无」：旧实现用 `"无" in result`，正文里含「无」字的合法事实会被整段丢弃
            if not result or result.strip().strip("。.") == "无":
                return
            facts: list[str] = []
            for line in result.strip().split("\n"):
                line = line.strip().lstrip("-–—·•1234567890.)、 ").strip()
                if line and line != "无" and len(line) >= 6:
                    facts.append(line)
            if not facts:
                return
            from app.database import async_session
            from app.models.chat_room import ChatRoom as _ChatRoom
            from app.models.room_character import RoomCharacter as _RoomCharacter
            from app.services.cross_session import add_role_memory
            async with async_session() as db:
                room = (await db.execute(
                    select(_ChatRoom).where(_ChatRoom.id == room_id)
                )).scalar_one_or_none()
                if not room or room.type != "group":
                    return
                character_ids = list((await db.execute(
                    select(_RoomCharacter.character_id)
                    .join(Character, Character.id == _RoomCharacter.character_id)
                    .where(
                        _RoomCharacter.room_id == room_id,
                        Character.is_active == True,  # noqa: E712
                    )
                )).scalars().all())
                for cid in character_ids:
                    # 亲历者优先召回：本轮开口的角色 importance=5，其余在群角色 4。
                    # 【修复 2026-10-03】原实现写成 `5 if speaker_name else 4`——speaker_name 是
                    # 本轮发言者的名字，对**所有**角色都成立，等于全体都是 5，「亲历者优先」从未生效。
                    imp = 5 if (speaker_character_id is not None and cid == speaker_character_id) else 4
                    for line in facts:
                        await add_role_memory(
                            db, cid, room_id, line,
                            importance=imp,
                            source_id=source_id, source_type="group",
                            # 群里发生的事是**公开**的：任何角色（含不在场的）之后在私聊/别的群
                            # 都能回忆起「群里公开聊过这件事」——这就是"记忆跟着角色走"。
                            visibility="public",
                        )
        except Exception as e:
            logger.warning("[group] 群内事件提取失败：%s: %s", type(e).__name__, e)

    async def _cleanup_memory_for_message(self, room_id: int, content: str | None, source_id: int | None = None) -> None:
        """撤回/删除消息后：清理该消息派生的数据（事实记忆 + 故事候选）。

        优先按来源血缘（source_id）精确删除——记忆与故事候选落库时都记录了来源消息 id，
        可直接定位；无来源血缘的旧记忆回退到「重新提取事实 + 按内容精确删除」。
        走后台执行，不阻塞撤回/删除的响应。

        ⚠️ 故事候选是**本地规则**抽取的（不看信号词预筛），因此不受下面 worth 判定的限制：
        只要给了 source_id 就按血缘删，否则撤回/删除后候选池会残留"幽灵事件"
        （线上实测 22 条 pending 候选指向已被删除的消息，会被主编当成真实事件写成篇章）。
        """
        worth = bool(content) and content != "（图片）" and _worth_extracting_memory(content)
        # 两者都无事可做才直接返回（有 source_id 就至少还要清故事候选）
        if not worth and source_id is None:
            return

        async def _run():
            try:
                from sqlalchemy import delete as _delete

                from app.database import async_session
                from app.models.chat_room import ChatRoom as _ChatRoom
                from app.models.memory import Memory as _Memory
                from app.models.role_memory import RoleMemory as _RoleMemory
                from app.models.room_character import RoomCharacter as _RoomCharacter
                from app.models.story import StoryCandidate as _StoryCandidate
                async with async_session() as db:
                    # 0) 故事候选：按来源血缘精确删除（与记忆预筛解耦，见 docstring）。
                    #    先提交：下面各分支在「无记忆命中」时会直接 return，
                    #    若不提交，这次删除会随 session 关闭被回滚。
                    if source_id is not None:
                        await db.execute(
                            _delete(_StoryCandidate).where(
                                _StoryCandidate.room_id == room_id,
                                _StoryCandidate.source_message_id == source_id,
                            )
                        )
                        await db.commit()
                    if not worth:
                        return
                    # 目标角色列表：私聊 = 房间绑定角色；群聊 = 群内所有角色。
                    # 群聊房 character_id 为 None，且角色记忆已写入群内所有角色，
                    # 这里必须一并覆盖，否则撤回/删除群聊消息后角色记忆残留。
                    room = (await db.execute(
                        select(_ChatRoom).where(_ChatRoom.id == room_id)
                    )).scalar_one_or_none()
                    character_ids: list[int] = []
                    if room and room.character_id:
                        character_ids = [room.character_id]
                    elif room and room.type == "group":
                        character_ids = list((await db.execute(
                            select(_RoomCharacter.character_id).where(_RoomCharacter.room_id == room_id)
                        )).scalars().all())

                    # 1) 优先按来源血缘精确删除
                    if source_id is not None:
                        mem_rows = (await db.execute(
                            select(_Memory).where(_Memory.room_id == room_id, _Memory.source_id == source_id)
                        )).scalars().all()
                        for r in mem_rows:
                            await db.delete(r)
                        # 角色记忆按来源血缘精确删除（跨所有目标角色，不再依赖 room.character_id）
                        role_rows = (
                            await db.execute(
                                select(_RoleMemory).where(
                                    _RoleMemory.character_id.in_(character_ids),
                                    _RoleMemory.source_id == source_id,
                                )
                            )
                        ).scalars().all() if character_ids else []
                        for r in role_rows:
                            await db.delete(r)
                        if mem_rows or role_rows:
                            await db.commit()
                        return
                    # 2) 无来源血缘：回退到内容复现删除
                    # 每个用户 Key 独立：未配 Key 则跳过 LLM 复现（仅靠来源血缘删除）
                    from app.services.api_key_service import resolve_room_client
                    _cli = await resolve_room_client(db, room_id)
                    if _cli is None:
                        return
                    facts = await self._extract_facts(content, deepseek=_cli)
                    if not facts:
                        return
                    from app.services.memory_service import MemoryService
                    from app.services.cross_session import delete_role_memory_by_content
                    ms = MemoryService(db)
                    await ms.delete_by_content(room_id, facts)
                    for cid in character_ids:
                        await delete_role_memory_by_content(db, cid, facts)
            except Exception as e:
                logger.warning("[memory] 撤回/删除后清理记忆失败：%s: %s", type(e).__name__, e)

        _spawn_background(_run())

    async def _invalidate_summaries_for_message(self, room_id: int, message_id: int) -> None:
        """撤回/删除消息后：标记覆盖该消息的中期摘要失效（来源血缘同步）。"""
        try:
            from app.services.layered_memory import invalidate_summaries_for_message
            await invalidate_summaries_for_message(self.db, room_id, message_id)
        except Exception as e:
            logger.warning("[memory] 摘要失效标记失败：%s: %s", type(e).__name__, e)

    async def _story_pipeline(self, room_id: int, user_input: str, source_message_id: int | None = None, client: "DeepSeekClient | None" = None) -> None:
        """后台：故事记录员(本地规则)抽取候选事件 + 触发主编评审。

        私聊、群聊都走此入口（数据互通：群聊消息也贡献故事）。
        source_message_id 记录来源血缘，供撤回/删除时精确清理。

        记录员是纯本地规则（零 token），未配 Key 也照常抽取候选入池；
        只有「主编评审」才需要 LLM，未配 Key 时跳过评审、候选留待配 Key 后回溯评审。
        client 由调用方（_spawn_pipeline）预先解析好传入，避免重复解析 Key。
        """
        try:
            from app.database import async_session
            from app.services.story_service import StoryService
            # BYOK：只有评审需要用户 Key；记录候选不依赖 LLM，未配 Key 不阻塞入池
            if client is None:
                client = await self._client_for_room(room_id)
            async with async_session() as db:
                svc = StoryService(db, api_client=client)
                await svc.record(room_id, user_input, source_message_id=source_message_id)
                if client is not None:
                    await svc.maybe_review(room_id)
                else:
                    # 未配 Key：仅落候选，不评审。record 已 flush，这里显式 commit 持久化
                    await db.commit()
        except Exception as e:
            logger.warning("[story] 记录/评审失败：%s: %s", type(e).__name__, e)

    @staticmethod
    def _parse_cursor_ts(before_ts: str | None) -> datetime | None:
        """解析前端传来的 ISO 时间游标为 naive UTC datetime（与落库口径一致）。失败返回 None。"""
        if not before_ts:
            return None
        try:
            s = before_ts.strip().replace("Z", "+00:00")
            dt = datetime.fromisoformat(s)
            if dt.tzinfo is not None:
                dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
            return dt
        except ValueError:
            return None

    async def _get_room(self, room_id: int) -> ChatRoom:
        result = await self.db.execute(select(ChatRoom).where(ChatRoom.id == room_id))
        room = result.scalar_one_or_none()
        if not room:
            raise ValueError("房间不存在")
        return room

    async def _weather_or_fallback(self, city: str | None) -> str:
        """天气是**锦上添花**的上下文，绝不为了它阻塞首字。

        实测冷缓存（服务重启 / TTL 过期后的第一条消息）要串行等两次 HTTPS：
        geo 城市查询 370~690ms + 实况 280ms ≈ **0.65~0.97s**，原来虽然有 2s 超时兜底，
        但那只是「最多等 2 秒」——仍然把首字时间往后拖了近 1 秒。
        现在改为：命中进程内文本缓存（10 分钟）立即返回；未命中就**立刻**返回中性占位，
        并在后台刷新缓存（下一轮就是真天气了）。
        """
        cached = self.weather.get_weather_cached(city)
        if cached:
            return cached
        _spawn_background(self.weather.refresh_weather(city), limited=False)
        return "我不确定你那里的天气"

    @staticmethod
    async def _none():
        """asyncio.gather 的占位协程，返回 None。"""
        return None

    async def _get_user(self, user_id: int) -> User | None:
        result = await self.db.execute(select(User).where(User.id == user_id))
        return result.scalar_one_or_none()

    async def _client_for_room(self, room_id: int) -> DeepSeekClient | None:
        """按房间 owner 解析 AI 客户端：严格用用户自带 Key，未配置返回 None。

        用于后台任务（记忆提取/故事评审等）——这些任务不在主聊天的 WS 上下文里，
        需要自行查 owner 决定用谁的 Key。每个用户 Key 独立，不兜底平台 Key，
        未配 Key 时后台增值任务直接跳过。
        """
        from app.services.api_key_service import ApiKeyService
        try:
            room = await self._get_room(room_id)
            if room and room.owner_id:
                svc = ApiKeyService(self.db)
                client, status = await svc.get_client_for(room.owner_id)
                if client is not None:
                    return client
        except Exception as e:
            logger.warning("[chat_service] 解析用户 Key 失败：%s", type(e).__name__)
        return None

    async def _get_character(self, character_id: int) -> Character | None:
        result = await self.db.execute(select(Character).where(Character.id == character_id))
        return result.scalar_one_or_none()

    async def _group_story_owner(self, room_id: int) -> Character | None:
        """群聊房的「故事归属角色」：群内 RoomCharacter.id 最小的那个成员。

        与 story_service._target_character_ids 同一口径——群聊成篇只写给第一个成员，
        所以群的【故事记忆】读它名下的篇章即可，其他成员不会有群聊篇章。
        """
        from app.models.room_character import RoomCharacter

        result = await self.db.execute(
            select(Character)
            .join(RoomCharacter, RoomCharacter.character_id == Character.id)
            .where(RoomCharacter.room_id == room_id)
            .order_by(RoomCharacter.id.asc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def _get_character_story_summary(self, character: Character, short: bool = False) -> str | None:
        """该角色「我们的故事」章节摘要（最近的章节；short 时只取 2 章控制 token）。"""
        from app.services.story_service import StoryService

        svc = StoryService(self.db)
        try:
            chapters = await svc.list_chapters_by_character(character.id, character.owner_id)
        except Exception:
            return None
        if not chapters:
            return None
        max_n = 2 if short else 3
        items = []
        for ch in chapters[:max_n]:
            text = (ch.get("summary") or ch.get("content") or "")[:60]
            items.append(f"第{ch.get('chapterNo')}章《{ch.get('title')}》：{text}")
        return "；".join(items)

    async def _get_scene(self, scene_id: int) -> Scene | None:
        result = await self.db.execute(select(Scene).where(Scene.id == scene_id))
        return result.scalar_one_or_none()

    async def _get_memories(self, room_id: int) -> list[Memory]:
        result = await self.db.execute(
            select(Memory).where(Memory.room_id == room_id).order_by(Memory.importance.desc(), Memory.created_at.desc())
            .limit(MEMORY_LIMIT)
        )
        return list(result.scalars().all())

    async def _get_history(self, room_id: int) -> list[ChatMessage]:
        result = await self.db.execute(
            select(ChatMessage)
            .where(ChatMessage.room_id == room_id, ChatMessage.deleted_at.is_(None))
            .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
            .limit(HISTORY_LIMIT)
        )
        msgs = list(result.scalars().all())
        msgs.reverse()
        return msgs
