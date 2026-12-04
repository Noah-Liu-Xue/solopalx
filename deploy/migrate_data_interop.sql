-- 数据互通/角色改名同步/分层记忆/撤回删除落库 迁移脚本
-- 原始表只加字段不改语义，回滚 = DROP 新列/新表即可，不影响旧数据。

-- 1) chat_messages：受控状态变更 + 归属角色 id
ALTER TABLE chat_messages
  ADD COLUMN status VARCHAR(16) NOT NULL DEFAULT 'normal',
  ADD COLUMN recalled_at DATETIME NULL,
  ADD COLUMN recalled_by INT NULL,
  ADD COLUMN deleted_by INT NULL,
  ADD COLUMN content_cleared_at DATETIME NULL,
  ADD COLUMN character_id INT NULL;

-- 2) memories：来源血缘
ALTER TABLE memories
  ADD COLUMN source_type VARCHAR(16) NULL,
  ADD COLUMN source_id INT NULL;

-- 3) role_memories：来源血缘
ALTER TABLE role_memories
  ADD COLUMN source_type VARCHAR(16) NULL,
  ADD COLUMN source_id INT NULL;

-- 4) story_candidates：来源血缘
ALTER TABLE story_candidates
  ADD COLUMN source_type VARCHAR(16) NULL;

-- 5) conversation_summaries：来源范围
ALTER TABLE conversation_summaries
  ADD COLUMN source_start_id INT NULL,
  ADD COLUMN source_end_id INT NULL;

-- 6) 中期摘要表
CREATE TABLE IF NOT EXISTS memory_summaries (
  id INT AUTO_INCREMENT PRIMARY KEY,
  room_id INT NOT NULL,
  character_id INT NULL,
  content TEXT NOT NULL,
  source_type VARCHAR(16) NULL,
  window_start_id INT NULL,
  window_end_id INT NULL,
  msg_count INT DEFAULT 0,
  invalidated TINYINT(1) NOT NULL DEFAULT 0,
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  KEY idx_msummary_room (room_id, window_end_id),
  KEY idx_msummary_character (character_id, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 7) 长期记忆表
CREATE TABLE IF NOT EXISTS long_term_memories (
  id INT AUTO_INCREMENT PRIMARY KEY,
  character_id INT NOT NULL,
  room_id INT NULL,
  mem_type VARCHAR(20) NOT NULL DEFAULT 'fact',
  content TEXT NOT NULL,
  importance INT DEFAULT 3,
  source_summary_ids VARCHAR(500) NULL,
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  KEY idx_ltm_character (character_id, mem_type),
  KEY idx_ltm_room (room_id, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
