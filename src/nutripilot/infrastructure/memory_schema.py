"""Idempotent PostgreSQL DDL for profile governance, user memories, and chat memory epochs."""

PROFILE_MEMORY_PG_SCHEMA: tuple[str, ...] = (
    """
    ALTER TABLE user_profiles
      ADD COLUMN IF NOT EXISTS profile_version BIGINT NOT NULL DEFAULT 1,
      ADD COLUMN IF NOT EXISTS safety_version BIGINT NOT NULL DEFAULT 1
    """,
    """
    DO $$
    BEGIN
      IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'user_profiles_profile_version_check'
      ) THEN
        ALTER TABLE user_profiles
          ADD CONSTRAINT user_profiles_profile_version_check CHECK (profile_version >= 1);
      END IF;
      IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'user_profiles_safety_version_check'
      ) THEN
        ALTER TABLE user_profiles
          ADD CONSTRAINT user_profiles_safety_version_check CHECK (safety_version >= 1);
      END IF;
    END
    $$
    """,
    """
    ALTER TABLE user_feedback
      ADD COLUMN IF NOT EXISTS revoked_at TIMESTAMPTZ,
      ADD COLUMN IF NOT EXISTS revoked_reason TEXT
    """,
    """
    CREATE TABLE IF NOT EXISTS user_memories (
      id UUID PRIMARY KEY,
      user_id BIGINT NOT NULL CHECK (user_id > 0),
      category TEXT NOT NULL CHECK (
        category IN ('cooking_habit','kitchen_equipment','household','routine','taste_note')
      ),
      content TEXT NOT NULL CHECK (length(trim(content)) BETWEEN 1 AND 200),
      status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','superseded','deleted')),
      supersedes_id UUID,
      source_kind TEXT NOT NULL CHECK (source_kind IN ('ui_manual','chat_confirmed')),
      source_thread_id TEXT,
      source_message_id TEXT,
      version BIGINT NOT NULL DEFAULT 1 CHECK (version >= 1),
      created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
      updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
      deleted_at TIMESTAMPTZ,
      UNIQUE (user_id, id)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS user_memories_owner_status
      ON user_memories(user_id, status, updated_at DESC)
    """,
)

CHAT_MEMORY_PG_SCHEMA: tuple[str, ...] = (
    """
    ALTER TABLE chat_threads
      ADD COLUMN IF NOT EXISTS memory_epoch BIGINT NOT NULL DEFAULT 1,
      ADD COLUMN IF NOT EXISTS rebuild_required BOOLEAN NOT NULL DEFAULT FALSE
    """,
    """
    DO $$
    BEGIN
      IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'chat_threads_memory_epoch_check'
      ) THEN
        ALTER TABLE chat_threads
          ADD CONSTRAINT chat_threads_memory_epoch_check CHECK (memory_epoch >= 1);
      END IF;
    END
    $$
    """,
    """
    CREATE TABLE IF NOT EXISTS chat_forgotten_messages (
      thread_id TEXT NOT NULL REFERENCES chat_threads(thread_id) ON DELETE CASCADE,
      message_id TEXT NOT NULL,
      turn_id TEXT NOT NULL,
      forgotten_at DOUBLE PRECISION NOT NULL,
      reason TEXT,
      PRIMARY KEY (thread_id, message_id)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS chat_forgotten_messages_turn
      ON chat_forgotten_messages(thread_id, turn_id)
    """,
    """
    ALTER TABLE chat_messages
      ADD COLUMN IF NOT EXISTS created_at_ts DOUBLE PRECISION,
      ADD COLUMN IF NOT EXISTS meal_names TEXT
    """,
    """
    CREATE INDEX IF NOT EXISTS chat_messages_thread_created
      ON chat_messages(thread_id, created_at_ts DESC)
    """,
)
