from __future__ import annotations

VERSION = 6
NAME = "conversation_history_and_memory"


def load_sql() -> str:
    return """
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
    """
