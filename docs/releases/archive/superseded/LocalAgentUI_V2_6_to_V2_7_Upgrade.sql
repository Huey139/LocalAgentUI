-- LocalAgentUI database upgrade: V2.6.1 (Schema V4) -> V2.7.4 (Schema V6)
-- SQLite only. Preserves all existing rows.
--
-- Usage:
--   1. Stop LocalAgentUI.
--   2. Back up the database file.
--   3. Run: sqlite3 local_agent.db < LocalAgentUI_V2_6_to_V2_7_Upgrade.sql
--   4. Start LocalAgentUI V2.7.4 and verify the application starts normally.
--
-- This script is intentionally restricted to databases at schema V4.
-- It creates the V5 data-import table and V6 chat/memory tables.
-- Migration checksums match the V2.7.4 Python migration modules.

PRAGMA foreign_keys = ON;
BEGIN IMMEDIATE;

CREATE TEMP TABLE _localagentui_upgrade_guard (
    ok INTEGER NOT NULL CHECK (ok = 1)
);
INSERT INTO _localagentui_upgrade_guard(ok)
SELECT CASE
    WHEN (SELECT COALESCE(MAX(version), 0) FROM sys_schema_migrations) = 4
    THEN 1 ELSE 0
END;

-- V5: database_file_imports
CREATE TABLE IF NOT EXISTS sys_data_imports (
    import_id TEXT PRIMARY KEY,
    source_filename TEXT NOT NULL,
    source_format TEXT NOT NULL,
    table_name TEXT NOT NULL UNIQUE,
    row_count INTEGER NOT NULL DEFAULT 0 CHECK (row_count >= 0),
    column_schema_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(column_schema_json)),
    import_mode TEXT NOT NULL CHECK (import_mode IN ('create','append','replace')),
    status TEXT NOT NULL CHECK (status IN ('completed','failed')),
    error_message TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sys_data_imports_created
    ON sys_data_imports(created_at DESC);

INSERT INTO sys_schema_migrations(version, name, checksum, applied_at, execution_time_ms)
VALUES (
    5,
    'database_file_imports',
    '235e22a99cf225092133bf093e3385a17cd83d768d33dcb2559eeb03ab1deff1',
    strftime('%Y-%m-%dT%H:%M:%fZ','now'),
    0
);

-- V6: conversation_history_and_memory
CREATE TABLE IF NOT EXISTS sys_chats (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT 'New Chat',
    category TEXT NOT NULL DEFAULT 'Uncategorised',
    project_id TEXT REFERENCES sys_projects(id) ON DELETE SET NULL,
    project_name TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(metadata_json)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sys_chats_updated ON sys_chats(updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_sys_chats_project ON sys_chats(project_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS sys_chat_messages (
    id TEXT PRIMARY KEY,
    chat_id TEXT NOT NULL REFERENCES sys_chats(id) ON DELETE CASCADE,
    sequence INTEGER NOT NULL CHECK (sequence > 0),
    role TEXT NOT NULL CHECK (role IN ('system','user','assistant','tool')),
    content TEXT NOT NULL DEFAULT '',
    tool_calls_json TEXT CHECK (tool_calls_json IS NULL OR json_valid(tool_calls_json)),
    tool_call_id TEXT,
    name TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(metadata_json)),
    created_at TEXT NOT NULL,
    UNIQUE(chat_id, sequence)
);
CREATE INDEX IF NOT EXISTS idx_sys_chat_messages_chat_sequence
    ON sys_chat_messages(chat_id, sequence);
CREATE INDEX IF NOT EXISTS idx_sys_chat_messages_created
    ON sys_chat_messages(chat_id, created_at);

CREATE TABLE IF NOT EXISTS sys_chat_summaries (
    chat_id TEXT PRIMARY KEY REFERENCES sys_chats(id) ON DELETE CASCADE,
    project_id TEXT REFERENCES sys_projects(id) ON DELETE SET NULL,
    summary_text TEXT NOT NULL DEFAULT '',
    covered_through_sequence INTEGER NOT NULL DEFAULT 0 CHECK (covered_through_sequence >= 0),
    summary_version INTEGER NOT NULL DEFAULT 1 CHECK (summary_version > 0),
    model_used TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sys_chat_summaries_project
    ON sys_chat_summaries(project_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS sys_memory_items (
    id TEXT PRIMARY KEY,
    scope_type TEXT NOT NULL CHECK (scope_type IN ('global','project')),
    project_id TEXT REFERENCES sys_projects(id) ON DELETE CASCADE,
    source_chat_id TEXT REFERENCES sys_chats(id) ON DELETE SET NULL,
    source_message_id TEXT REFERENCES sys_chat_messages(id) ON DELETE SET NULL,
    memory_type TEXT NOT NULL DEFAULT 'fact',
    title TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL,
    keywords_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(keywords_json)),
    importance INTEGER NOT NULL DEFAULT 3 CHECK (importance BETWEEN 1 AND 5),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','superseded','archived')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK ((scope_type='global' AND project_id IS NULL) OR (scope_type='project' AND project_id IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS idx_sys_memory_items_scope
    ON sys_memory_items(scope_type, project_id, status, importance DESC);
CREATE INDEX IF NOT EXISTS idx_sys_memory_items_source_chat
    ON sys_memory_items(source_chat_id);

INSERT INTO sys_schema_migrations(version, name, checksum, applied_at, execution_time_ms)
VALUES (
    6,
    'conversation_history_and_memory',
    '04a269455eddbe159e162380408104292cba25ea77b402b6df54831a4aa91004',
    strftime('%Y-%m-%dT%H:%M:%fZ','now'),
    0
);

DROP TABLE _localagentui_upgrade_guard;

COMMIT;

-- Validation (expected: integrity_check = 'ok'; foreign_key_check returns no rows)
PRAGMA integrity_check;
PRAGMA foreign_key_check;
