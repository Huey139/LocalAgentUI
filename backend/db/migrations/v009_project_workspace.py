from __future__ import annotations

VERSION = 9
NAME = "project_workspace_navigation"


def load_sql() -> str:
    return """
    CREATE TABLE IF NOT EXISTS sys_project_workspace_state (
        project_id TEXT PRIMARY KEY REFERENCES sys_projects(id) ON DELETE CASCADE,
        last_opened_chat_id TEXT,
        updated_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_sys_chats_project_updated
        ON sys_chats(project_id, updated_at DESC);
    """
