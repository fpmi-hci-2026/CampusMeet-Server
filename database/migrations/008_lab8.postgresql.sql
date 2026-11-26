-- CampusMeet / ЛР8. Миграция поверх схемы ЛР4 (schema.postgresql.sql). Идемпотентна.
-- SQLite-вариант применяется автоматически в campusmeet/services.py (Lab8Services.migrate).
BEGIN;
ALTER TABLE events ADD COLUMN IF NOT EXISTS description text NOT NULL DEFAULT '';
ALTER TABLE events ADD COLUMN IF NOT EXISTS tags text NOT NULL DEFAULT '';
ALTER TABLE events ADD COLUMN IF NOT EXISTS cover varchar(40) NOT NULL DEFAULT '';

-- Refresh-сессии: хранится только SHA-256 хэш refresh-токена; JWT access-токен содержит sid.
CREATE TABLE IF NOT EXISTS user_sessions (
    id varchar(36) PRIMARY KEY,
    user_id varchar(36) NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    refresh_token_hash varchar(64) NOT NULL UNIQUE,
    user_agent varchar(200) NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now(),
    last_used_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    CHECK (expires_at > created_at)
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON user_sessions(user_id);
COMMIT;
