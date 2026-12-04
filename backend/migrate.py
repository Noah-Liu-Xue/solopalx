"""
数据库迁移脚本（幂等，可重复执行）。

用法（在 backend 目录下）：
    python migrate.py

作用：
    1. 若 characters 表不存在则创建（与 models/character.py 保持一致）。
    2. 若 chat_rooms 表缺少 character_id 列，则补充该列并建立外键。

说明：
    应用启动时的 Base.metadata.create_all 只会「新建缺失的表」，
    不会给已存在的 chat_rooms 表加新列，因此需要本脚本完成增量迁移。
"""

import asyncio
import hashlib
import json
import re
import sys
from datetime import datetime

from sqlalchemy import text

from app.database import engine

CREATE_CHARACTERS = """
CREATE TABLE IF NOT EXISTS characters (
    id INT AUTO_INCREMENT PRIMARY KEY,
    owner_id INT NOT NULL,
    name VARCHAR(100) NOT NULL,
    identity VARCHAR(50) NOT NULL DEFAULT '朋友',
    relationship VARCHAR(255) NULL,
    personality VARCHAR(255) NULL,
    background_story TEXT NULL,
    speaking_style TEXT NULL,
    greeting VARCHAR(255) NULL,
    avatar_url VARCHAR(255) NULL,
    background_image VARCHAR(255) NULL,
    story_group_title VARCHAR(100) NULL,
    is_active BOOLEAN DEFAULT TRUE,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    CONSTRAINT fk_characters_owner FOREIGN KEY (owner_id) REFERENCES users(id) ON DELETE CASCADE
) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci
"""

CREATE_STORY_TABLES = """
CREATE TABLE IF NOT EXISTS story_candidates (
    id INT AUTO_INCREMENT PRIMARY KEY,
    room_id INT NOT NULL,
    character_id INT NULL,
    source_message_id INT NULL,
    source_type VARCHAR(16) NULL,
    event_type VARCHAR(30) NOT NULL DEFAULT '日常',
    summary TEXT NOT NULL,
    keywords VARCHAR(500) NULL,
    emotion VARCHAR(50) NULL,
    relation_advance BOOLEAN DEFAULT FALSE,
    first_time BOOLEAN DEFAULT FALSE,
    conflict BOOLEAN DEFAULT FALSE,
    promise BOOLEAN DEFAULT FALSE,
    future_plan BOOLEAN DEFAULT FALSE,
    status VARCHAR(20) NOT NULL DEFAULT 'pending',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_candidate_room_status (room_id, status, created_at),
    INDEX idx_candidate_srcmsg (room_id, source_message_id),
    CONSTRAINT fk_candidate_room FOREIGN KEY (room_id) REFERENCES chat_rooms(id) ON DELETE CASCADE,
    CONSTRAINT fk_candidate_character FOREIGN KEY (character_id) REFERENCES characters(id) ON DELETE SET NULL
) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS story_chapters (
    id INT AUTO_INCREMENT PRIMARY KEY,
    room_id INT NOT NULL,
    character_id INT NULL,
    chapter_no INT NOT NULL DEFAULT 1,
    title VARCHAR(200) NOT NULL,
    summary VARCHAR(500) NULL,
    content TEXT NOT NULL,
    keywords VARCHAR(500) NULL,
    emotion VARCHAR(50) NULL,
    event_type VARCHAR(30) NULL,
    importance INT DEFAULT 0,
    novelty INT DEFAULT 0,
    source_candidate_ids VARCHAR(500) NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_chapter_room (room_id, chapter_no),
    CONSTRAINT fk_chapter_room FOREIGN KEY (room_id) REFERENCES chat_rooms(id) ON DELETE CASCADE,
    CONSTRAINT fk_chapter_character FOREIGN KEY (character_id) REFERENCES characters(id) ON DELETE SET NULL
) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS story_states (
    id INT AUTO_INCREMENT PRIMARY KEY,
    room_id INT NOT NULL UNIQUE,
    message_count_since_review INT DEFAULT 0,
    total_message_count INT DEFAULT 0,
    last_review_at DATETIME NULL,
    last_chapter_at DATETIME NULL,
    week_start DATETIME NULL,
    week_chapter_count INT DEFAULT 0,
    review_date DATE NULL,
    daily_review_count INT DEFAULT 0,
    threshold INT DEFAULT 6,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    CONSTRAINT fk_state_room FOREIGN KEY (room_id) REFERENCES chat_rooms(id) ON DELETE CASCADE
) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS story_feedback (
    id INT AUTO_INCREMENT PRIMARY KEY,
    room_id INT NOT NULL,
    chapter_id INT NULL,
    action VARCHAR(20) NOT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_feedback_room FOREIGN KEY (room_id) REFERENCES chat_rooms(id) ON DELETE CASCADE
) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
"""


async def _column_exists(conn, table: str, column: str) -> bool:
    result = await conn.execute(
        text(
            "SELECT COUNT(*) FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :t AND COLUMN_NAME = :c"
        ),
        {"t": table, "c": column},
    )
    return result.scalar() > 0


async def migrate() -> None:
    async with engine.begin() as conn:
        # 1. 建 characters 表（若不存在）
        await conn.execute(text(CREATE_CHARACTERS))

        # 2. 给 chat_rooms 补 character_id 列与外键（若缺失）
        if not await _column_exists(conn, "chat_rooms", "character_id"):
            await conn.execute(
                text(
                    "ALTER TABLE chat_rooms "
                    "ADD COLUMN character_id INT NULL, "
                    "ADD CONSTRAINT fk_chat_rooms_character "
                    "FOREIGN KEY (character_id) REFERENCES characters(id) ON DELETE SET NULL"
                )
            )
            print("已为 chat_rooms 添加 character_id 列及外键")

        # 3. 给 chat_messages 补 image_url 列（若缺失，图片消息用）
        if not await _column_exists(conn, "chat_messages", "image_url"):
            await conn.execute(
                text("ALTER TABLE chat_messages ADD COLUMN image_url VARCHAR(255) NULL")
            )
            print("已为 chat_messages 添加 image_url 列")

        # 3.0.1 群聊置顶字段（幂等补列）：pinned_at 非空即置顶，群聊列表置顶在前
        if not await _column_exists(conn, "chat_rooms", "pinned_at"):
            await conn.execute(text("ALTER TABLE chat_rooms ADD COLUMN pinned_at DATETIME NULL"))
            print("已为 chat_rooms 添加 pinned_at 列")

        # 3.1 语音消息字段（幂等补列）：msg_type(text/voice/image)、audio_url、duration(秒)
        if not await _column_exists(conn, "chat_messages", "msg_type"):
            await conn.execute(
                text("ALTER TABLE chat_messages ADD COLUMN msg_type VARCHAR(16) NOT NULL DEFAULT 'text'")
            )
            print("已为 chat_messages 添加 msg_type 列")
        if not await _column_exists(conn, "chat_messages", "audio_url"):
            await conn.execute(
                text("ALTER TABLE chat_messages ADD COLUMN audio_url VARCHAR(255) NULL")
            )
            print("已为 chat_messages 添加 audio_url 列")
        if not await _column_exists(conn, "chat_messages", "duration"):
            await conn.execute(
                text("ALTER TABLE chat_messages ADD COLUMN duration DOUBLE NULL")
            )
            print("已为 chat_messages 添加 duration 列")

        # 4. 给 characters 补 story_group_title 列（「我们的故事」分组标题，可自定义）
        if not await _column_exists(conn, "characters", "story_group_title"):
            await conn.execute(
                text("ALTER TABLE characters ADD COLUMN story_group_title VARCHAR(100) NULL")
            )
            print("已为 characters 添加 story_group_title 列")

        # 4b. 给 characters 补 voice 列（TTS 音色，见 speech_service.VOICE_PRESETS）
        if not await _column_exists(conn, "characters", "voice"):
            await conn.execute(
                text("ALTER TABLE characters ADD COLUMN voice VARCHAR(64) NULL")
            )
            print("已为 characters 添加 voice 列")

        # 5. 建故事模块四张表（若不存在）
        await conn.execute(text(CREATE_STORY_TABLES))

        # 5b. 给 story_candidates 补 source_type 列（存量库早期建表时缺该列）
        if await _table_exists(conn, "story_candidates") and not await _column_exists(
            conn, "story_candidates", "source_type"
        ):
            await conn.execute(
                text("ALTER TABLE story_candidates ADD COLUMN source_type VARCHAR(16) NULL")
            )
            print("已为 story_candidates 添加 source_type 列")

        # 6. 角色跨会话记忆：content_hash 内容指纹 + 索引 + 唯一约束（幂等，见 ensure_memory_indexes）
        await ensure_memory_indexes(conn)

        # 6b. 记忆可见性（拟真隔离）+ 最近提起时间（幂等，见 ensure_memory_visibility）
        await ensure_memory_visibility(conn)

        # 7. 故事表按角色维度索引（幂等）：故事首页分组/按角色删除走 character_id，老表缺该索引会全表扫描
        await _ensure_story_char_indexes(conn)

        # 8. 性能索引（幂等，2026-10-06 线上实测后新增，详见 docs/性能优化报告.md）
        await _ensure_perf_indexes(conn)

        # 9. users.email（幂等）：邮箱验证码（找回密码/验证码登录/绑定邮箱）的凭据
        await _ensure_user_email(conn)

    print("迁移完成：characters(含 story_group_title)、chat_rooms.character_id、chat_messages.image_url、story 四表、记忆可见性已就绪")


# ===========================================================================
# 角色跨会话记忆（role_memories）：内容指纹 + 去重 + 索引 + 唯一约束
# ===========================================================================
#
# 背景：召回查询是 `WHERE character_id = ? ORDER BY id DESC LIMIT 60`，
# 旧索引只有 idx_character(character_id, created_at)（不覆盖排序）；
# 且同一条记忆换个说法/多个标点就会重复入库，重复行会把重要内容挤出注入窗口。
#
# 本段做三件事（全部幂等，每一步都先查 information_schema）：
#   1) 补 content_hash 指纹列（md5(归一化内容)）；
#   2) 回填存量 content_hash，并按 (character_id, content_hash) 去重
#      —— 保留每组 importance 最大、id 最小的一行，其余「先备份再删除」；
#   3) 建 idx_role_mem_char_id / idx_role_mem_char_room_id / uk_role_mem_char_hash。
#
# 失败处理：任何一步异常都不捕获、直接抛出，让运维看到真实错误并停机（保持事务前的
# 已提交 DDL 由幂等逻辑续跑），不静默继续。
#
# 手工执行 SQL 留档见 migrations/memory_indexes.sql（那份是近似口径的应急兜底；
# 正式路径是本脚本，因为严格归一化必须用 Python 实现）。

MEMORY_TABLE = "role_memories"
MEMORY_HASH = "content_hash"
UK_MEMORY_HASH = "uk_role_mem_char_hash"
IDX_MEMORY_CHAR_ID = "idx_role_mem_char_id"
IDX_MEMORY_CHAR_ROOM_ID = "idx_role_mem_char_room_id"
DUP_BACKUP_PREFIX = "role_memories_dup_backup_"
_MEM_BATCH = 500

# 归一化口径：必须与 app/services/cross_session.py::_norm_memory_text 完全一致
# （去标点/空白 + 去开头的 群里/用户/角色/AI角色 前缀）。
# 这里刻意不 import 应用层服务模块，避免迁移脚本被业务依赖拖累；
# 应用层一旦调整归一化规则，必须同步修改这里，否则唯一索引拦不住重复记忆。
_PUNCT_RE = re.compile(r"[\s，。、；：！？…～·,.!?;:\"'“”‘’（）()\[\]【】—\-]+")
_MEMORY_PREFIXES = ("群里", "用户", "角色", "AI角色")

# 重复判定（备份与删除必须用同一口径，保证备份 ⊇ 删除）：
# 同一 character_id、同一 content_hash 为一组，保留 importance 最大、id 最小的一行。
_DUP_EXISTS_PREDICATE = (
    "r1.{h} IS NOT NULL AND EXISTS ("
    "SELECT 1 FROM {t} r2 "
    "WHERE r2.character_id = r1.character_id AND r2.{h} = r1.{h} AND r2.id <> r1.id "
    "AND (r1.importance < r2.importance "
    "OR (r1.importance = r2.importance AND r1.id > r2.id)))"
).format(t=MEMORY_TABLE, h=MEMORY_HASH)

# 与上面 EXISTS 判定等价的删除语句（多表 DELETE，自连接不会删掉自己：
# importance 相等且 id 相等的行不满足任一淘汰条件）。
_DELETE_DUP_SQL = (
    "DELETE r1 FROM {t} r1 JOIN {t} r2 "
    "ON r1.character_id = r2.character_id AND r1.{h} = r2.{h} "
    "AND r1.{h} IS NOT NULL "
    "AND (r1.importance < r2.importance "
    "OR (r1.importance = r2.importance AND r1.id > r2.id))"
).format(t=MEMORY_TABLE, h=MEMORY_HASH)


def norm_memory_text(content: str) -> str:
    """归一化记忆文本（与 cross_session._norm_memory_text 等价）。"""
    s = _PUNCT_RE.sub("", (content or "").strip())
    for prefix in _MEMORY_PREFIXES:
        if s.startswith(prefix):
            s = s[len(prefix):]
    return s


def memory_content_hash(content: str) -> "str | None":
    """content_hash 口径：md5(归一化文本) 的 32 位小写十六进制。

    归一化后为空（纯标点/空白）返回 None：该行不参与唯一约束
    （MySQL 唯一索引对 NULL 不生效），避免把「无意义内容」判成同一行。
    """
    norm = norm_memory_text(content)
    if not norm:
        return None
    return hashlib.md5(norm.encode("utf-8")).hexdigest()


async def _table_exists(conn, table: str) -> bool:
    result = await conn.execute(
        text(
            "SELECT COUNT(*) FROM information_schema.TABLES "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :t"
        ),
        {"t": table},
    )
    return result.scalar() > 0


async def _index_exists(conn, table: str, index: str) -> bool:
    result = await conn.execute(
        text(
            "SELECT COUNT(*) FROM information_schema.STATISTICS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :t AND INDEX_NAME = :i"
        ),
        {"t": table, "i": index},
    )
    return result.scalar() > 0


async def _index_is_unique(conn, table: str, index: str) -> bool:
    """NON_UNIQUE=0 表示唯一索引。"""
    result = await conn.execute(
        text(
            "SELECT MAX(NON_UNIQUE) FROM information_schema.STATISTICS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :t AND INDEX_NAME = :i"
        ),
        {"t": table, "i": index},
    )
    return result.scalar() == 0


async def _iter_memory_rows(conn):
    """按主键分批流式读取 role_memories（避免大表一次性 load 进内存）。"""
    last_id = 0
    while True:
        rows = (
            await conn.execute(
                text(
                    f"SELECT id, content, {MEMORY_HASH} FROM {MEMORY_TABLE} "
                    "WHERE id > :last ORDER BY id ASC LIMIT :lim"
                ),
                {"last": last_id, "lim": _MEM_BATCH},
            )
        ).fetchall()
        if not rows:
            return
        for row in rows:
            last_id = int(row[0])
            yield row


async def _backup_and_delete_duplicates(conn, label: str) -> int:
    """按 (character_id, content_hash) 去重：保留 importance 最大、id 最小的一行。

    备份方案选择：**只备份将被删除的行**（role_memories_dup_backup_YYYYMMDD），
    不做全表备份 —— 体积小、恢复精确，且与 DELETE 使用同一判定条件，
    删除前会校验「所有待删行都已在备份表中」，否则抛错且不执行 DELETE。
    返回本次删除行数。
    """
    total = (await conn.execute(text(f"SELECT COUNT(*) FROM {MEMORY_TABLE}"))).scalar() or 0
    print(f"[{label}] 去重前总行数：{total}")

    dup_rows = (
        await conn.execute(
            text(f"SELECT COUNT(*) FROM {MEMORY_TABLE} r1 WHERE {_DUP_EXISTS_PREDICATE}")
        )
    ).scalar() or 0
    if not dup_rows:
        print(f"[{label}] 没有重复记忆，跳过去重")
        return 0

    backup = DUP_BACKUP_PREFIX + datetime.now().strftime("%Y%m%d")
    if not re.fullmatch(r"[A-Za-z0-9_]+", backup):
        raise RuntimeError(f"备份表名非法：{backup!r}")

    if not await _table_exists(conn, backup):
        await conn.execute(
            text(
                f"CREATE TABLE {backup} AS "
                f"SELECT r1.* FROM {MEMORY_TABLE} r1 WHERE {_DUP_EXISTS_PREDICATE}"
            )
        )
        print(f"[{label}] 已创建备份表 {backup}（只备份将被删除的 {dup_rows} 行）")
    else:
        # 当天重复执行 / 上次中断：把尚未备份的待删行补进备份表。
        # 先 SELECT 出 id 再 INSERT（不读正在写入的备份表本身，避免自表读写限制）。
        missing = (
            await conn.execute(
                text(
                    f"SELECT r1.id FROM {MEMORY_TABLE} r1 "
                    f"LEFT JOIN {backup} b ON b.id = r1.id "
                    f"WHERE {_DUP_EXISTS_PREDICATE} AND b.id IS NULL"
                )
            )
        ).scalars().all()
        for i in range(0, len(missing), _MEM_BATCH):
            # id 来自本表主键（整数），拼接安全；不用绑定变量是为了 IN 列表批量展开
            id_list = ",".join(str(int(x)) for x in missing[i:i + _MEM_BATCH])
            await conn.execute(
                text(f"INSERT INTO {backup} SELECT r1.* FROM {MEMORY_TABLE} r1 WHERE r1.id IN ({id_list})")
            )
        print(f"[{label}] 备份表 {backup} 已存在（当天重复执行），补充备份 {len(missing)} 行")

    # 删除前强校验：所有待删行必须已在备份表里，否则中止（不执行 DELETE）
    unbacked = (
        await conn.execute(
            text(
                f"SELECT COUNT(*) FROM {MEMORY_TABLE} r1 "
                f"LEFT JOIN {backup} b ON b.id = r1.id "
                f"WHERE {_DUP_EXISTS_PREDICATE} AND b.id IS NULL"
            )
        )
    ).scalar() or 0
    if unbacked:
        raise RuntimeError(
            f"[{label}] 仍有 {unbacked} 行待删除记忆未成功备份到 {backup}，已中止去重（未执行 DELETE）"
        )

    deleted = (await conn.execute(text(_DELETE_DUP_SQL))).rowcount or 0
    print(f"[{label}] 删除重复行数：{deleted}（备份表 {backup}，回滚用 INSERT INTO {MEMORY_TABLE} SELECT * FROM {backup}）")

    after = (await conn.execute(text(f"SELECT COUNT(*) FROM {MEMORY_TABLE}"))).scalar() or 0
    print(f"[{label}] 去重后总行数：{after}")
    return deleted


async def _assert_no_memory_duplicates(conn) -> None:
    """建唯一索引前的兜底检查：仍有重复则打印样例并抛错（不静默跳过）。"""
    rows = (
        await conn.execute(
            text(
                f"SELECT character_id, {MEMORY_HASH}, COUNT(*) AS c FROM {MEMORY_TABLE} "
                f"WHERE {MEMORY_HASH} IS NOT NULL "
                f"GROUP BY character_id, {MEMORY_HASH} HAVING c > 1 LIMIT 5"
            )
        )
    ).fetchall()
    if rows:
        sample = "; ".join(f"character_id={r[0]} hash={r[1]} count={r[2]}" for r in rows)
        raise RuntimeError(
            f"仍存在重复记忆，唯一索引无法创建：{sample}（请排查后重跑 migrate.py）"
        )


async def ensure_memory_indexes(conn) -> None:
    """幂等迁移：role_memories 的 content_hash 指纹列 + 去重 + 索引 + 唯一约束。

    步骤（每步都先查 information_schema，重复执行打印「已存在，跳过」而非报错）：
      1. 加列 content_hash VARCHAR(32) NULL（MySQL 5.7 不支持
         `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`，因此先查 COLUMNS）；
      2. 回填：先做一次 SQL 近似回填（仅首次加列时），再用 Python
         md5(_norm_memory_text) 严格对齐应用层口径；
      3. 去重：保留每组 (character_id, content_hash) 中 importance 最大、id 最小的一行，
         其余先备份到 role_memories_dup_backup_YYYYMMDD 再删除；
      4. 建 idx_role_mem_char_id、idx_role_mem_char_room_id、uk_role_mem_char_hash
         （唯一索引必须先等第 2/3 步完成，否则 NULL 不参与唯一性，索引形同虚设）。

    任何一步失败都直接抛出（不 try/except 吞掉），运维可修复后重跑。
    """
    if not await _table_exists(conn, MEMORY_TABLE):
        print(
            f"{MEMORY_TABLE} 表不存在：跳过记忆索引迁移"
            "（应用首次启动 Base.metadata.create_all 会按新模型直接建好这些索引；"
            "若该表是之后才创建的，请再运行一次本脚本）"
        )
        return

    # ---- 1. content_hash 列 ----
    column_added = not await _column_exists(conn, MEMORY_TABLE, MEMORY_HASH)
    if column_added:
        await conn.execute(
            text(
                f"ALTER TABLE {MEMORY_TABLE} ADD COLUMN {MEMORY_HASH} VARCHAR(32) NULL "
                "COMMENT '归一化内容 MD5（应用层 _norm_memory_text 口径）；NULL=存量未回填或归一化后为空'"
            )
        )
        print(f"已为 {MEMORY_TABLE} 添加 {MEMORY_HASH} 列")
    else:
        print(f"{MEMORY_TABLE}.{MEMORY_HASH} 已存在，跳过加列")

    # ---- 2a. SQL 近似回填（只做一次，仅首次加列时）----
    if column_added:
        # 注意：SQL 里只能做「大致归一化」（这里只去掉「，」「。」「空格」），
        # 真正的严格归一化在应用层：cross_session._norm_memory_text
        # （去全部标点/空白 + 去开头的 群里/用户/角色/AI角色 前缀）。
        # 这条 UPDATE 只为存量数据做一次近似填充，口径以应用层为准；
        # 紧接着的第 2b 步会用 Python 严格口径重算覆盖，保证与新写入的记忆一致。
        approx = (
            await conn.execute(
                text(
                    f"UPDATE {MEMORY_TABLE} "
                    "SET content_hash = MD5(TRIM(REPLACE(REPLACE(REPLACE(content,'，',''),'。',''),' ',''))) "
                    "WHERE content_hash IS NULL"
                )
            )
        ).rowcount or 0
        print(f"SQL 近似回填 content_hash：{approx} 行（SQL 侧为近似口径，最终以应用层为准）")

    # ---- 2b. Python 严格回填（对齐应用层 _norm_memory_text + md5）----
    if await _index_exists(conn, MEMORY_TABLE, UK_MEMORY_HASH):
        # 唯一索引已在位（全新库由 create_all 建好，或上次迁移已完成）。
        # 先校验存量 hash 是否已是应用层口径：不一致说明之前用过近似口径
        # （例如手工执行过 migrations/memory_indexes.sql），此时先删唯一索引，
        # 重算 → 去重 → 最后重建，避免 UPDATE 撞唯一键。
        mismatched = 0
        async for row in _iter_memory_rows(conn):
            if row[2] != memory_content_hash(row[1]):
                mismatched += 1
        if mismatched:
            print(
                f"检测到 {mismatched} 行 content_hash 与应用层口径不一致（唯一索引已在位）："
                f"先 DROP INDEX {UK_MEMORY_HASH} → 重算 → 去重 → 重建"
            )
            # 兜底：character_id 上有外键，MySQL 要求外键列始终有可用索引；
            # 若历史库里连 idx_character 都被删了，先补一个再 DROP，避免
            # "Cannot drop index needed in a foreign key constraint"。
            if not await _index_exists(conn, MEMORY_TABLE, IDX_MEMORY_CHAR_ID):
                await conn.execute(
                    text(f"CREATE INDEX {IDX_MEMORY_CHAR_ID} ON {MEMORY_TABLE} (character_id, id)")
                )
                print(f"已先创建索引 {IDX_MEMORY_CHAR_ID}（保证 DROP 唯一索引外键仍有可用索引）")
            await conn.execute(text(f"DROP INDEX {UK_MEMORY_HASH} ON {MEMORY_TABLE}"))
        else:
            print("content_hash 已与应用层口径一致（唯一索引在位），跳过重算")

    if not await _index_exists(conn, MEMORY_TABLE, UK_MEMORY_HASH):
        changed = 0
        pending: list[dict] = []
        async for row in _iter_memory_rows(conn):
            target = memory_content_hash(row[1])
            if row[2] == target:
                continue
            pending.append({"h": target, "i": int(row[0])})
            if len(pending) >= _MEM_BATCH:
                await conn.execute(
                    text(f"UPDATE {MEMORY_TABLE} SET {MEMORY_HASH} = :h WHERE id = :i"), pending
                )
                changed += len(pending)
                pending = []
        if pending:
            await conn.execute(
                text(f"UPDATE {MEMORY_TABLE} SET {MEMORY_HASH} = :h WHERE id = :i"), pending
            )
            changed += len(pending)
        print(
            "严格归一化回填（md5(cross_session._norm_memory_text 口径)，"
            f"归一化后为空写 NULL）：更新 {changed} 行"
        )

    # ---- 3. 去重（先备份再删除）----
    deleted = await _backup_and_delete_duplicates(conn, "content_hash 口径")

    # ---- 4. 索引 ----
    for name, ddl in (
        (IDX_MEMORY_CHAR_ID, f"CREATE INDEX {IDX_MEMORY_CHAR_ID} ON {MEMORY_TABLE} (character_id, id)"),
        (
            IDX_MEMORY_CHAR_ROOM_ID,
            f"CREATE INDEX {IDX_MEMORY_CHAR_ROOM_ID} ON {MEMORY_TABLE} (character_id, room_id, id)",
        ),
    ):
        if await _index_exists(conn, MEMORY_TABLE, name):
            print(f"{name} 已存在，跳过")
        else:
            await conn.execute(text(ddl))
            print(f"已创建索引 {name}")

    if await _index_exists(conn, MEMORY_TABLE, UK_MEMORY_HASH):
        if not await _index_is_unique(conn, MEMORY_TABLE, UK_MEMORY_HASH):
            raise RuntimeError(
                f"{UK_MEMORY_HASH} 已存在但不是唯一索引（NON_UNIQUE=1）："
                f"请先执行 DROP INDEX {UK_MEMORY_HASH} ON {MEMORY_TABLE} 后重跑本脚本"
            )
        print(f"唯一索引 {UK_MEMORY_HASH} 已存在，跳过")
    else:
        # 唯一索引必须等 content_hash 回填 + 去重完成后才能建：
        # NULL 不参与唯一性，若带 NULL 建索引，重复记忆不会被拦。
        await _assert_no_memory_duplicates(conn)
        await conn.execute(
            text(f"CREATE UNIQUE INDEX {UK_MEMORY_HASH} ON {MEMORY_TABLE} (character_id, {MEMORY_HASH})")
        )
        print(f"已创建唯一索引 {UK_MEMORY_HASH} (character_id, {MEMORY_HASH})")

    print(
        f"记忆索引迁移完成：{MEMORY_TABLE}.{MEMORY_HASH} + {IDX_MEMORY_CHAR_ID} + "
        f"{IDX_MEMORY_CHAR_ROOM_ID} + {UK_MEMORY_HASH} 已就绪（本次删除重复行 {deleted} 行）"
    )


async def migrate_memory_indexes() -> None:
    """只运行 role_memories 记忆索引迁移（用法：`python migrate.py memory`）。"""
    async with engine.begin() as conn:
        await ensure_memory_indexes(conn)
        await ensure_memory_visibility(conn)


# ===========================================================================
# 记忆可见性（拟真隔离）+ 最近提起时间
# ===========================================================================
#
# 背景：原有的「跨会话互通」是**单向**的 —— 私聊读记忆时不看房间，群聊却硬过滤
# `room_id == 本群`，而写入端又按 (character_id, content_hash) 全局去重、room_id 只是
# 「首次来源房间」。于是「私聊说过的在群里想不起」「A 群的事在 B 群想不起」。
#
# 但直接去掉过滤会让私聊内容串台到群里。正确做法是按**场合**区分可见性：
#   private —— 私聊里发生的事，只有当事角色知道，绝不进群聊 prompt；
#   public  —— 群里公开说过/发生过的事，跟着角色走，到哪都记得。
#
# 本段做三件事（幂等，每步先查 information_schema）：
#   1) role_memories 补 visibility（NOT NULL DEFAULT 'private'）+ last_seen_at；
#   2) long_term_memories 补 visibility；
#   3) 按 source_type 回填存量：'group' → public，其余保持 private；
#      last_seen_at 用 created_at 回填（时间衰减的基线）。
#      长期记忆的 visibility 由它引用的中期摘要的 source_type 反查决定。
#   4) 补 idx_role_mem_char_vis_id / idx_ltm_char_vis。

VIS_ROLE_TABLE = "role_memories"
VIS_LTM_TABLE = "long_term_memories"
IDX_ROLE_VIS = "idx_role_mem_char_vis_id"
IDX_LTM_VIS = "idx_ltm_char_vis"


async def ensure_memory_visibility(conn) -> None:
    """幂等：记忆可见性字段 + 最近提起时间 + 存量回填 + 索引。"""
    if not await _table_exists(conn, VIS_ROLE_TABLE):
        print(f"{VIS_ROLE_TABLE} 表不存在：跳过记忆可见性迁移")
        return

    # ---- 1. role_memories：visibility + last_seen_at ----
    if not await _column_exists(conn, VIS_ROLE_TABLE, "visibility"):
        await conn.execute(
            text(
                f"ALTER TABLE {VIS_ROLE_TABLE} ADD COLUMN visibility VARCHAR(16) NOT NULL "
                "DEFAULT 'private' "
                "COMMENT 'public=群里公开说过的事(跨会话都记得); private=私聊专属(绝不进群聊)'"
            )
        )
        print(f"已为 {VIS_ROLE_TABLE} 添加 visibility 列")
    else:
        print(f"{VIS_ROLE_TABLE}.visibility 已存在，跳过加列")

    if not await _column_exists(conn, VIS_ROLE_TABLE, "last_seen_at"):
        await conn.execute(
            text(
                f"ALTER TABLE {VIS_ROLE_TABLE} ADD COLUMN last_seen_at DATETIME NULL "
                "COMMENT '最近一次被提起的时间(含命中重复时的刷新)；召回时间衰减用它而不是 created_at'"
            )
        )
        print(f"已为 {VIS_ROLE_TABLE} 添加 last_seen_at 列")
    else:
        print(f"{VIS_ROLE_TABLE}.last_seen_at 已存在，跳过加列")

    # ---- 2. long_term_memories：visibility ----
    if await _table_exists(conn, VIS_LTM_TABLE):
        if not await _column_exists(conn, VIS_LTM_TABLE, "visibility"):
            await conn.execute(
                text(
                    f"ALTER TABLE {VIS_LTM_TABLE} ADD COLUMN visibility VARCHAR(16) NOT NULL "
                    "DEFAULT 'private' COMMENT 'public=源自私聊以外(群聊)摘要; private=源自私聊摘要'"
                )
            )
            print(f"已为 {VIS_LTM_TABLE} 添加 visibility 列")
        else:
            print(f"{VIS_LTM_TABLE}.visibility 已存在，跳过加列")
    else:
        print(f"{VIS_LTM_TABLE} 表不存在：跳过长期记忆可见性迁移")

    # ---- 3. 存量回填 ----
    # role_memories：source_type='group' 的一律是群里公开发生的事。
    # ⚠️ 只在「全是默认值」时整表扫一次，避免每次 migrate 都全表 UPDATE
    #（重复执行时条件不命中，UPDATE 影响 0 行，代价极低）。
    roles_public = (
        await conn.execute(
            text(
                f"UPDATE {VIS_ROLE_TABLE} SET visibility = 'public' "
                "WHERE source_type = 'group' AND visibility <> 'public'"
            )
        )
    ).rowcount or 0
    print(f"role_memories 可见性回填：{roles_public} 行升级为 public（source_type='group'）")

    roles_seen = (
        await conn.execute(
            text(
                f"UPDATE {VIS_ROLE_TABLE} SET last_seen_at = created_at "
                "WHERE last_seen_at IS NULL AND created_at IS NOT NULL"
            )
        )
    ).rowcount or 0
    print(f"role_memories last_seen_at 回填：{roles_seen} 行（用 created_at 作基线）")

    # long_term_memories：通过 source_summary_ids 反查来源摘要的 source_type。
    # 一条长期记忆可能同时引用私聊与群摘要：只要有任一来源是群聊就视为 public
    # （更公开的口径胜出，与 role_memories 的升级规则一致）。
    if await _table_exists(conn, VIS_LTM_TABLE) and await _table_exists(conn, "memory_summaries"):
        ltm_rows = (
            await conn.execute(
                text(
                    f"SELECT id, source_summary_ids FROM {VIS_LTM_TABLE} "
                    "WHERE visibility <> 'public' AND source_summary_ids IS NOT NULL"
                )
            )
        ).fetchall()
        if ltm_rows:
            group_sum_ids = set(
                (
                    await conn.execute(
                        text(
                            "SELECT id FROM memory_summaries "
                            "WHERE source_type = 'group' AND id IS NOT NULL"
                        )
                    )
                ).scalars().all()
            )
            promote: list[int] = []
            for ltm_id, raw in ltm_rows:
                try:
                    ids = json.loads(raw) if raw else []
                except (json.JSONDecodeError, TypeError):
                    continue
                if isinstance(ids, list) and any(i in group_sum_ids for i in ids):
                    promote.append(int(ltm_id))
            for i in range(0, len(promote), _MEM_BATCH):
                chunk = ",".join(str(x) for x in promote[i:i + _MEM_BATCH])
                await conn.execute(
                    text(f"UPDATE {VIS_LTM_TABLE} SET visibility = 'public' WHERE id IN ({chunk})")
                )
            print(f"long_term_memories 可见性回填：{len(promote)} 行升级为 public（来源含群聊摘要）")
        else:
            print("long_term_memories 无需回填可见性")

    # ---- 4. 索引 ----
    for table, name, cols in (
        (VIS_ROLE_TABLE, IDX_ROLE_VIS, "character_id, visibility, id"),
        (VIS_LTM_TABLE, IDX_LTM_VIS, "character_id, visibility, id"),
    ):
        if not await _table_exists(conn, table):
            continue
        if await _index_exists(conn, table, name):
            print(f"{table}.{name} 已存在，跳过")
            continue
        await conn.execute(text(f"CREATE INDEX {name} ON {table} ({cols})"))
        print(f"已创建索引 {table}.{name} ({cols})")

    print(
        "记忆可见性迁移完成：role_memories.visibility/last_seen_at + "
        "long_term_memories.visibility + 可见性索引已就绪"
    )


async def _ensure_story_char_indexes(conn) -> None:
    """幂等补建故事表的角色维度索引（新库由 create_all 直接建好，存量库靠这里补）。"""
    for table, name, cols in (
        ("story_chapters", "idx_chapter_char", "character_id, chapter_no"),
        ("story_candidates", "idx_candidate_char", "character_id, created_at"),
        # 撤回/删除消息时按 (room_id, source_message_id) 精确清理派生候选
        ("story_candidates", "idx_candidate_srcmsg", "room_id, source_message_id"),
    ):
        if not await _table_exists(conn, table):
            print(f"{table} 不存在，跳过索引 {name}")
            continue
        if await _index_exists(conn, table, name):
            print(f"{table}.{name} 已存在，跳过")
            continue
        await conn.execute(text(f"CREATE INDEX {name} ON {table} ({cols})"))
        print(f"已创建索引 {table}.{name} ({cols})")


async def _ensure_user_email(conn) -> None:
    """users 加 email 列 + 唯一索引（幂等）。

    用于邮箱验证码（找回密码 / 验证码登录 / 绑定邮箱）。老用户 email 为 NULL：
    MySQL 唯一索引对 NULL 不生效（多行 NULL 互不冲突），所以可以放心加唯一索引。
    """
    if not await _table_exists(conn, "users"):
        print("users 表不存在，跳过 email 迁移")
        return
    cols = await conn.execute(text(
        "SELECT COUNT(*) FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='users' AND COLUMN_NAME='email'"))
    if cols.scalar() == 0:
        await conn.execute(text("ALTER TABLE users ADD COLUMN email VARCHAR(255) NULL AFTER phone_number"))
        print("users.email 列已添加")
    else:
        print("users.email 列已存在，跳过")
    idx = await conn.execute(text(
        "SELECT COUNT(*) FROM information_schema.STATISTICS "
        "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='users' AND INDEX_NAME='uk_users_email'"))
    if idx.scalar() == 0:
        await conn.execute(text("CREATE UNIQUE INDEX uk_users_email ON users (email)"))
        print("users.uk_users_email 唯一索引已创建")
    else:
        print("users.uk_users_email 已存在，跳过")


async def _ensure_perf_indexes(conn) -> None:
    """性能索引（幂等）。2026-10-06 线上实测后新增，依据见 docs/性能优化报告.md。

    `delay_tasks` 原来只有 `idx_delay_run(run_at, status)`，但实际查询是：
      · 调度器领任务：`WHERE status='pending' AND run_at <= NOW() ORDER BY run_at`（每 2 秒一次）
      · 排期/幂等：`WHERE kind=? AND scope_key=?`（每次主动消息规划/时间约定都要查）
    两列组合都与旧索引不匹配（`scope_key`/`kind` 压根没索引）→ 实测：
      · `kind + scope_key` 全表扫 4.3 万行，**平均 289ms**
      · 领任务 `run_at<=NOW()` 扫 2.2 万条索引项，**平均 74ms**
    稳态把 MySQL 压在 `Innodb_rows_read ≈ 4.5 万行/秒`，并连带抬高所有查询的基础开销。
    """
    specs = (
        ("delay_tasks", "idx_delay_status_run", "status, run_at",
         "领任务：status 高选择性（pending 仅数行）+ run_at 范围"),
        ("delay_tasks", "idx_delay_kind_scope", "kind, scope_key",
         "排期/幂等按 scope_key 精确查（task_queue/promise_service 多处）"),
        ("chat_messages", "idx_room_id", "room_id, id",
         "取历史/游标分页：WHERE room_id=? ORDER BY id DESC（原来反向扫主键）"),
    )
    for table, name, cols, why in specs:
        if not await _table_exists(conn, table):
            print(f"{table} 不存在，跳过索引 {name}")
            continue
        if await _index_exists(conn, table, name):
            print(f"{table}.{name} 已存在，跳过")
            continue
        await conn.execute(text(f"CREATE INDEX {name} ON {table} ({cols})"))
        print(f"已创建索引 {table}.{name} ({cols}) —— {why}")

    # 旧索引 idx_delay_run(run_at,status) 与 idx_delay_status_run(status,run_at) 列相同、顺序相反，
    # 领任务查询只需要后者；留着只增加写入成本与优化器选择成本。
    if await _table_exists(conn, "delay_tasks") and await _index_exists(conn, "delay_tasks", "idx_delay_run"):
        await conn.execute(text("DROP INDEX idx_delay_run ON delay_tasks"))
        print("已删除被覆盖的旧索引 delay_tasks.idx_delay_run")


if __name__ == "__main__":
    # 用法（在 backend 目录下）：
    #   python migrate.py          # 全量迁移（已包含记忆索引迁移）
    #   python migrate.py memory   # 只跑 role_memories 内容指纹/去重/索引迁移
    if "memory" in sys.argv[1:]:
        asyncio.run(migrate_memory_indexes())
    else:
        asyncio.run(migrate())
