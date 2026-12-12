from __future__ import annotations

VERSION = 18
NAME = "persistent_business_decision_registry"


def load_sql() -> str:
    return """
    CREATE TABLE IF NOT EXISTS sys_business_decision_registry (
        id TEXT PRIMARY KEY,
        discovery_id TEXT NOT NULL REFERENCES sys_project_discoveries(discovery_id) ON DELETE CASCADE,
        decision_key TEXT NOT NULL,
        decision_value_json TEXT NOT NULL DEFAULT '{}',
        decision_status TEXT NOT NULL CHECK (decision_status IN ('proposed','confirmed','delegated','superseded')),
        authority TEXT NOT NULL DEFAULT 'main_agent',
        evidence_text TEXT NOT NULL DEFAULT '',
        source_chat_id TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE(discovery_id, decision_key)
    );
    CREATE INDEX IF NOT EXISTS idx_business_decisions_discovery
      ON sys_business_decision_registry(discovery_id, decision_status);
    """
