-- BYOK：用户自带 API Key 表（MySQL，与现有 ai_gf 库一致）
-- 注意：项目用 SQLAlchemy create_all 建表，此 SQL 供已有库手动迁移/核对用。

CREATE TABLE IF NOT EXISTS user_api_keys (
    user_id       INT          NOT NULL PRIMARY KEY,  -- 每用户一行，关联 users.id
    provider      VARCHAR(20)  NOT NULL DEFAULT 'deepseek',  -- deepseek / glm
    key_encrypted TEXT         NOT NULL,               -- AES-256-GCM 密文（base64）
    key_hint      VARCHAR(32)  NULL,                   -- 仅后四位，如 sk-...abc1
    is_active     TINYINT(1)   NOT NULL DEFAULT 1,
    created_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    CONSTRAINT fk_user_api_keys_user
        FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
