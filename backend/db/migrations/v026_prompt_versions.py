from __future__ import annotations

VERSION = 26
NAME = "prompt_versions"


def load_sql() -> str:
    return """
    CREATE TABLE IF NOT EXISTS sys_prompt_versions (
        id TEXT PRIMARY KEY,
        prompt_id TEXT NOT NULL,
        version INTEGER NOT NULL,
        content TEXT NOT NULL,
        note TEXT NOT NULL DEFAULT '',
        source TEXT NOT NULL DEFAULT 'user' CHECK (source IN ('user','migrated','import','legacy_default')),
        default_hash TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        UNIQUE(prompt_id, version)
    );
    CREATE TABLE IF NOT EXISTS sys_prompt_state (
        prompt_id TEXT PRIMARY KEY,
        active_version_id TEXT REFERENCES sys_prompt_versions(id) ON DELETE SET NULL,
        updated_at TEXT NOT NULL
    );
    """
