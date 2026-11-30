from __future__ import annotations

VERSION = 8
NAME = "chat_turn_idempotency"


def load_sql() -> str:
    return """
    CREATE TABLE IF NOT EXISTS sys_chat_turn_requests (
        chat_id TEXT NOT NULL REFERENCES sys_chats(id) ON DELETE CASCADE,
        request_id TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('in_progress','completed','failed')),
        response_json TEXT CHECK (response_json IS NULL OR json_valid(response_json)),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        PRIMARY KEY(chat_id, request_id)
    );
    CREATE INDEX IF NOT EXISTS idx_sys_chat_turn_requests_status
        ON sys_chat_turn_requests(chat_id, status, updated_at);
    """
