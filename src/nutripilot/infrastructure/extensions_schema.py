"""Idempotent PostgreSQL DDL for custom read-only MCP servers, subagents, and run options."""

EXTENSIONS_TABLES_PG_SCHEMA: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS user_mcp_servers (
      id UUID PRIMARY KEY,
      user_id BIGINT NOT NULL CHECK (user_id > 0),
      name VARCHAR(64) NOT NULL,
      display_name VARCHAR(80) NOT NULL,
      endpoint VARCHAR(512) NOT NULL,
      auth_header_name VARCHAR(128),
      auth_token_ciphertext TEXT,
      auth_token_masked VARCHAR(32),
      access_mode VARCHAR(32) NOT NULL DEFAULT 'read_only'
        CHECK (access_mode IN ('read_only')),
      timeout_seconds NUMERIC(5,2) NOT NULL DEFAULT 8.0
        CHECK (timeout_seconds >= 1.0 AND timeout_seconds <= 20.0),
      enabled BOOLEAN NOT NULL DEFAULT TRUE,
      discovered_tools JSONB NOT NULL DEFAULT '[]'::jsonb
        CHECK (jsonb_typeof(discovered_tools) = 'array'),
      enabled_tool_names JSONB NOT NULL DEFAULT '[]'::jsonb
        CHECK (jsonb_typeof(enabled_tool_names) = 'array'),
      last_tested_at TIMESTAMPTZ,
      last_test_status VARCHAR(32),
      last_test_error VARCHAR(300),
      version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
      created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
      updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
      deleted_at TIMESTAMPTZ,
      UNIQUE (user_id, id),
      CHECK ((auth_header_name IS NULL) = (auth_token_ciphertext IS NULL))
    )
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS user_mcp_servers_owner_active_name
      ON user_mcp_servers(user_id, name)
      WHERE deleted_at IS NULL
    """,
    """
    CREATE INDEX IF NOT EXISTS user_mcp_servers_owner_updated
      ON user_mcp_servers(user_id, deleted_at, updated_at DESC, id)
    """,
    """
    CREATE TABLE IF NOT EXISTS user_subagents (
      id UUID PRIMARY KEY,
      user_id BIGINT NOT NULL CHECK (user_id > 0),
      name VARCHAR(48) NOT NULL,
      display_name VARCHAR(64) NOT NULL,
      description VARCHAR(400) NOT NULL,
      system_prompt VARCHAR(4000) NOT NULL,
      allowed_tools JSONB NOT NULL DEFAULT '[]'::jsonb
        CHECK (jsonb_typeof(allowed_tools) = 'array'),
      max_steps INTEGER NOT NULL DEFAULT 4 CHECK (max_steps BETWEEN 1 AND 6),
      enabled BOOLEAN NOT NULL DEFAULT TRUE,
      is_builtin_override BOOLEAN NOT NULL DEFAULT FALSE,
      version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
      created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
      updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
      deleted_at TIMESTAMPTZ,
      UNIQUE (user_id, id)
    )
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS user_subagents_owner_active_name
      ON user_subagents(user_id, name)
      WHERE deleted_at IS NULL
    """,
    """
    CREATE INDEX IF NOT EXISTS user_subagents_owner_updated
      ON user_subagents(user_id, deleted_at, updated_at DESC, id)
    """,
)

CHAT_RUNS_OPTIONS_PG_SCHEMA: tuple[str, ...] = (
    """
    ALTER TABLE chat_runs
      ADD COLUMN IF NOT EXISTS run_options TEXT
    """,
)

EXTENSIONS_PG_SCHEMA: tuple[str, ...] = (
    *EXTENSIONS_TABLES_PG_SCHEMA,
    *CHAT_RUNS_OPTIONS_PG_SCHEMA,
)
