-- ===========================================================================
-- role_memories（角色跨会话记忆）索引 + 内容指纹去重迁移 —— SQL 留档
-- ===========================================================================
-- 目标：
--   1) 加 content_hash 列（归一化内容 MD5，32 位十六进制）；
--   2) 回填存量 content_hash（近似口径）；
--   3) 按 (character_id, content_hash) 去重：保留每组 importance 最大、id 最小的一行，
--      其余先备份到 role_memories_dup_backup_YYYYMMDD 再删除；
--   4) 建 idx_role_mem_char_id / idx_role_mem_char_room_id / uk_role_mem_char_hash。
--
-- ⚠️ 正式迁移路径是 backend/migrate.py::ensure_memory_indexes()
--    （`cd /opt/solopalx/backend && venv/bin/python migrate.py`），本文件只是留档 /
--    应急手工兜底。原因：严格归一化需要 Python 实现（cross_session._norm_memory_text：
--    去全部标点/空白 + 去开头的 群里/用户/角色/AI角色 前缀），SQL 侧只能做近似。
--    若手工执行过本文件，请务必再跑一次 `python migrate.py`：脚本会检测到
--    hash 与应用层口径不一致，自动 DROP 唯一索引 → 用 Python 严格口径重算 → 去重 →
--    重建唯一索引（幂等，可重复执行）。
--
-- 兼容性：MySQL 5.7 不支持 `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`，
--    因此统一用 information_schema + PREPARE/EXECUTE 做幂等判断。
--
-- 执行前请先备份：mysqldump -u<User> -p <DB> role_memories > role_memories_before.sql
-- ===========================================================================

SET @db  := DATABASE();
SET @tbl := 'role_memories';

-- ---------------------------------------------------------------------------
-- 1. 加列 content_hash（已存在则跳过）
-- ---------------------------------------------------------------------------
SET @sql := (
    SELECT IF(COUNT(*) = 0,
              'ALTER TABLE role_memories ADD COLUMN content_hash VARCHAR(32) NULL COMMENT ''归一化内容 MD5（应用层 _norm_memory_text 口径）；NULL=存量未回填或归一化后为空''',
              'SELECT ''content_hash 已存在，跳过''')
    FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = @db AND TABLE_NAME = @tbl AND COLUMN_NAME = 'content_hash'
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

-- ---------------------------------------------------------------------------
-- 2. 回填 content_hash（近似口径，只填 NULL 行）
--    ⚠️ 这里只去掉了「，」「。」「空格」，属于大致归一化；
--    真正严格的口径见 migrate.py（Python：_norm_memory_text + md5），
--    应用层写入时用 Python 计算，库存量的最终对齐也以 migrate.py 为准。
-- ---------------------------------------------------------------------------
UPDATE role_memories
SET content_hash = MD5(TRIM(REPLACE(REPLACE(REPLACE(content, '，', ''), '。', ''), ' ', '')))
WHERE content_hash IS NULL;

-- ---------------------------------------------------------------------------
-- 3. 去重：备份 → 删除（保留 importance 最大、id 最小的一行）
--    备份方案：只备份「将被删除的行」到 role_memories_dup_backup_YYYYMMDD
--    （体积小、恢复精确；未做全表备份）。
--    备份条件与 DELETE 条件完全一致，保证 备份 ⊇ 删除。
-- ---------------------------------------------------------------------------
SET @bak := CONCAT('role_memories_dup_backup_', DATE_FORMAT(NOW(), '%Y%m%d'));

SET @sql := CONCAT(
    'CREATE TABLE IF NOT EXISTS ', @bak,
    ' AS SELECT r1.* FROM role_memories r1 WHERE ',
    'r1.content_hash IS NOT NULL AND EXISTS (',
    'SELECT 1 FROM role_memories r2 WHERE r2.character_id = r1.character_id ',
    'AND r2.content_hash = r1.content_hash AND r2.id <> r1.id ',
    'AND (r1.importance < r2.importance ',
    'OR (r1.importance = r2.importance AND r1.id > r2.id)))'
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

-- 安全校验（应为 0；不为 0 说明备份表已存在但未覆盖全部待删行，
-- 请勿继续 DELETE，先补齐备份或改用 migrate.py）：
SET @sql := CONCAT(
    'SELECT COUNT(*) AS unbacked_rows FROM role_memories r1 ',
    'LEFT JOIN ', @bak, ' b ON b.id = r1.id WHERE ',
    'r1.content_hash IS NOT NULL AND EXISTS (',
    'SELECT 1 FROM role_memories r2 WHERE r2.character_id = r1.character_id ',
    'AND r2.content_hash = r1.content_hash AND r2.id <> r1.id ',
    'AND (r1.importance < r2.importance ',
    'OR (r1.importance = r2.importance AND r1.id > r2.id))) ',
    'AND b.id IS NULL'
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

-- 删除重复行（保留 importance 最大、id 最小的一行；自连接不会删掉自己）
DELETE r1
FROM role_memories r1
JOIN role_memories r2
  ON r1.character_id = r2.character_id
 AND r1.content_hash = r2.content_hash
 AND r1.content_hash IS NOT NULL
 AND (r1.importance < r2.importance
      OR (r1.importance = r2.importance AND r1.id > r2.id));

-- ---------------------------------------------------------------------------
-- 4. 建索引（已存在则跳过）
-- ---------------------------------------------------------------------------
-- 4.1 召回主路径：(character_id, id) 覆盖 WHERE + ORDER BY id DESC LIMIT 60
SET @sql := (
    SELECT IF(COUNT(*) = 0,
              'CREATE INDEX idx_role_mem_char_id ON role_memories (character_id, id)',
              'SELECT ''idx_role_mem_char_id 已存在，跳过''')
    FROM information_schema.STATISTICS
    WHERE TABLE_SCHEMA = @db AND TABLE_NAME = @tbl AND INDEX_NAME = 'idx_role_mem_char_id'
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

-- 4.2 房间维度：(character_id, room_id, id)
SET @sql := (
    SELECT IF(COUNT(*) = 0,
              'CREATE INDEX idx_role_mem_char_room_id ON role_memories (character_id, room_id, id)',
              'SELECT ''idx_role_mem_char_room_id 已存在，跳过''')
    FROM information_schema.STATISTICS
    WHERE TABLE_SCHEMA = @db AND TABLE_NAME = @tbl AND INDEX_NAME = 'idx_role_mem_char_room_id'
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

-- 4.3 内容指纹唯一索引：必须等第 2、3 步（回填 + 去重）完成后才能建。
--     原因：content_hash 允许 NULL，MySQL 唯一索引对 NULL 不生效
--     （多行 NULL 互不冲突）；若存量行还是 NULL 就建索引，重复记忆不会被拦住，
--     索引形同虚设，重复行依旧会挤占召回注入窗口。
SET @sql := (
    SELECT IF(COUNT(*) = 0,
              'CREATE UNIQUE INDEX uk_role_mem_char_hash ON role_memories (character_id, content_hash)',
              'SELECT ''uk_role_mem_char_hash 已存在，跳过''')
    FROM information_schema.STATISTICS
    WHERE TABLE_SCHEMA = @db AND TABLE_NAME = @tbl AND INDEX_NAME = 'uk_role_mem_char_hash'
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

-- ===========================================================================
-- 回滚（任一步出问题）：
--   1) 恢复被删的重复行：
--        INSERT INTO role_memories SELECT * FROM role_memories_dup_backup_YYYYMMDD
--        WHERE id NOT IN (SELECT id FROM role_memories);
--   2) 删索引/列：
--        DROP INDEX uk_role_mem_char_hash ON role_memories;
--        DROP INDEX idx_role_mem_char_room_id ON role_memories;
--        DROP INDEX idx_role_mem_char_id ON role_memories;
--        ALTER TABLE role_memories DROP COLUMN content_hash;
-- ===========================================================================
