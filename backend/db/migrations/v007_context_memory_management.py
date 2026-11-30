from __future__ import annotations

VERSION = 7
NAME = "context_and_memory_management"


def load_sql() -> str:
    return """
    CREATE TABLE IF NOT EXISTS sys_context_usage (
        id TEXT PRIMARY KEY,
        chat_id TEXT REFERENCES sys_chats(id) ON DELETE SET NULL,
        model TEXT NOT NULL DEFAULT '',
        input_tokens INTEGER NOT NULL DEFAULT 0 CHECK(input_tokens >= 0),
        output_tokens INTEGER NOT NULL DEFAULT 0 CHECK(output_tokens >= 0),
        total_tokens INTEGER NOT NULL DEFAULT 0 CHECK(total_tokens >= 0),
        context_window INTEGER NOT NULL DEFAULT 0 CHECK(context_window >= 0),
        input_is_estimated INTEGER NOT NULL DEFAULT 1 CHECK(input_is_estimated IN (0,1)),
        created_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_sys_context_usage_chat_created
        ON sys_context_usage(chat_id, created_at DESC);

    CREATE TABLE IF NOT EXISTS sys_chat_memory_items (
        id TEXT PRIMARY KEY,
        chat_id TEXT NOT NULL REFERENCES sys_chats(id) ON DELETE CASCADE,
        source_message_id TEXT REFERENCES sys_chat_messages(id) ON DELETE SET NULL,
        memory_type TEXT NOT NULL DEFAULT 'fact',
        title TEXT NOT NULL DEFAULT '',
        content TEXT NOT NULL,
        keywords_json TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(keywords_json)),
        importance INTEGER NOT NULL DEFAULT 3 CHECK(importance BETWEEN 1 AND 5),
        status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','superseded','archived')),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_sys_chat_memory_items_chat_status
        ON sys_chat_memory_items(chat_id, status, importance DESC);

    CREATE TABLE IF NOT EXISTS sys_memory_versions (
        id TEXT PRIMARY KEY,
        memory_id TEXT NOT NULL,
        version INTEGER NOT NULL CHECK(version > 0),
        title TEXT NOT NULL DEFAULT '',
        content TEXT NOT NULL,
        source_json TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(source_json)),
        created_at TEXT NOT NULL,
        UNIQUE(memory_id, version)
    );

    CREATE TABLE IF NOT EXISTS sys_memory_consolidation_jobs (
        id TEXT PRIMARY KEY,
        scope_type TEXT NOT NULL CHECK(scope_type IN ('global','project','chat')),
        scope_id TEXT,
        status TEXT NOT NULL CHECK(status IN ('pending','running','completed','failed')),
        trigger_reason TEXT NOT NULL DEFAULT '',
        details_json TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(details_json)),
        created_at TEXT NOT NULL,
        completed_at TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_sys_memory_consolidation_status
        ON sys_memory_consolidation_jobs(status, created_at DESC);

    CREATE TABLE IF NOT EXISTS sys_chat_compactions (
        id TEXT PRIMARY KEY,
        chat_id TEXT NOT NULL REFERENCES sys_chats(id) ON DELETE CASCADE,
        summary_version INTEGER NOT NULL DEFAULT 1,
        trigger_type TEXT NOT NULL CHECK(trigger_type IN ('manual','automatic')),
        tokens_before INTEGER NOT NULL DEFAULT 0,
        tokens_after INTEGER NOT NULL DEFAULT 0,
        covered_through_sequence INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL CHECK(status IN ('completed','failed')),
        created_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_sys_chat_compactions_chat
        ON sys_chat_compactions(chat_id, created_at DESC);
    """
