-- ============================================================
-- 管理员方案 + 软删除 迁移 SQL（MySQL）
-- 适用：自建 FastAPI + MySQL（自增 int 主键，非 UUID）
-- 执行前请先备份数据库。
-- 说明：新库由 create_all 自动建表，本文件仅供「已有库」增量迁移。
-- ============================================================

-- 1. users 表加 role 与 is_banned 列
ALTER TABLE users
  ADD COLUMN role VARCHAR(16) NOT NULL DEFAULT 'user' COMMENT '角色：user/admin',
  ADD COLUMN is_banned TINYINT(1) NOT NULL DEFAULT 0 COMMENT '封禁标记';

-- 2. chat_messages 表加 deleted_at 软删除列（加索引便于过滤）
ALTER TABLE chat_messages
  ADD COLUMN deleted_at DATETIME NULL COMMENT '软删除时间，非空表示已删除';

CREATE INDEX idx_msg_deleted ON chat_messages (deleted_at);

-- 3. 管理员审计日志表
CREATE TABLE IF NOT EXISTS admin_audit_logs (
  id INT AUTO_INCREMENT PRIMARY KEY,
  admin_id INT NOT NULL,
  admin_username VARCHAR(50) NOT NULL,
  action VARCHAR(50) NOT NULL COMMENT 'login/view_user/ban/unban/delete_user/change_role/view_stats',
  target_type VARCHAR(50) NULL,
  target_id INT NULL,
  detail JSON NULL,
  ip VARCHAR(64) NULL,
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  INDEX idx_audit_admin (admin_id, created_at),
  INDEX idx_audit_target (target_type, target_id),
  CONSTRAINT fk_audit_admin FOREIGN KEY (admin_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 4. 常用查询索引（性能优化）
CREATE INDEX idx_users_role ON users (role);
CREATE INDEX idx_characters_owner_active ON characters (owner_id, is_active, created_at);
CREATE INDEX idx_messages_room_created ON chat_messages (room_id, created_at);

-- ============================================================
-- 注意：
-- 1) 管理员账号由后端启动时自动创建（用户名/密码来自 .env 的
--    ADMIN_USERNAME / ADMIN_PASSWORD），无需在此 INSERT。
-- 2) 密码用 bcrypt 哈希存储，绝不在 SQL 中写明文。
-- 3) 若你希望手动创建，可用后端 venv 执行：
--    python -c "from app.utils.security import hash_password; print(hash_password('你的强密码'))"
--    再把哈希值 INSERT 到 users 表（role='admin'）。
-- ============================================================
