from __future__ import annotations

VERSION = 11
NAME = "project_knowledge"


def load_sql() -> str:
    return """
    CREATE TABLE IF NOT EXISTS sys_project_knowledge (
        id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES sys_projects(id) ON DELETE CASCADE,
        knowledge_type TEXT NOT NULL DEFAULT 'technical' CHECK (knowledge_type IN ('business','technical','data','decision','process','other')),
        title TEXT NOT NULL,
        content TEXT NOT NULL,
        source_chat_id TEXT REFERENCES sys_chats(id) ON DELETE SET NULL,
        source_message_id TEXT REFERENCES sys_chat_messages(id) ON DELETE SET NULL,
        status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('proposed','active','superseded','archived')),
        created_by TEXT NOT NULL DEFAULT 'user',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_project_knowledge_project ON sys_project_knowledge(project_id,status,updated_at DESC);
    """
