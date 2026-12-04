-- 合规改造迁移 SQL（MySQL）
-- 1) 用户实名认证 / 未成年人保护字段
-- 2) 故事章节隐式标识字段
-- 3) 用户设置「使用时长提醒」开关
-- 4) 内容审核日志 / 违规记录 / 投诉申诉 三张新表

-- 1. users 表加实名认证字段（手机号/认证状态/未成年人标记）
ALTER TABLE users
    ADD COLUMN phone_number VARCHAR(20) NULL COMMENT '手机号（预留，未接短信服务商）',
    ADD COLUMN is_verified BOOLEAN NOT NULL DEFAULT FALSE COMMENT '是否完成实名认证',
    ADD COLUMN is_minor BOOLEAN NOT NULL DEFAULT FALSE COMMENT '是否未成年人（<18岁）';

-- 2. story_chapters 表加 AI 生成隐式标识字段
ALTER TABLE story_chapters
    ADD COLUMN ai_metadata VARCHAR(500) NULL COMMENT 'AI 生成隐式标识（JSON：ai_generated/service_provider/content_id/generated_at）';

-- 3. user_prefs 表加「使用时长提醒」开关
ALTER TABLE user_prefs
    ADD COLUMN usage_reminder BOOLEAN NOT NULL DEFAULT TRUE COMMENT '是否开启使用时长提醒';

-- 4. 内容审核日志表（留存 ≥ 6 个月，用户不可删）
CREATE TABLE IF NOT EXISTS moderation_logs (
    id BIGINT PRIMARY KEY AUTO_INCREMENT,
    user_id BIGINT NOT NULL,
    direction VARCHAR(10) NOT NULL COMMENT 'input / output',
    content TEXT NOT NULL,
    violation_type VARCHAR(50) NULL,
    action_taken VARCHAR(30) NULL COMMENT 'pass / block / warn / care',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_modlog_user_created (user_id, created_at),
    INDEX idx_modlog_direction (direction, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 5. 用户违规累计表（阈值封禁）
CREATE TABLE IF NOT EXISTS violation_records (
    id BIGINT PRIMARY KEY AUTO_INCREMENT,
    user_id BIGINT NOT NULL UNIQUE,
    total_violations INT NOT NULL DEFAULT 0,
    last_violation_at DATETIME NULL,
    is_banned BOOLEAN NOT NULL DEFAULT FALSE,
    banned_until DATETIME NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_violation_user (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 6. 投诉申诉表
CREATE TABLE IF NOT EXISTS complaints (
    id BIGINT PRIMARY KEY AUTO_INCREMENT,
    user_id BIGINT NOT NULL,
    type VARCHAR(30) NOT NULL COMMENT 'ai_content / account / privacy / other',
    description TEXT NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'pending' COMMENT 'pending / processing / resolved / rejected',
    admin_reply TEXT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    resolved_at DATETIME NULL,
    INDEX idx_complaint_user (user_id, created_at),
    INDEX idx_complaint_status (status, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
