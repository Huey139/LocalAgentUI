from __future__ import annotations

VERSION = 19
NAME = "discovery_workflow_controller_and_context_governance"


def load_sql() -> str:
    return """
    CREATE TABLE IF NOT EXISTS sys_discovery_workflow_runs (
        workflow_id TEXT PRIMARY KEY,
        discovery_id TEXT NOT NULL UNIQUE REFERENCES sys_project_discoveries(discovery_id) ON DELETE CASCADE,
        workflow_type TEXT NOT NULL DEFAULT 'project_initiation',
        current_stage TEXT NOT NULL DEFAULT 'request_understanding',
        status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','paused','waiting_user','waiting_approval','completed','failed','cancelled')),
        state_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(state_json)),
        last_error TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        completed_at TEXT
    );
    ALTER TABLE sys_business_decision_registry ADD COLUMN semantic_status TEXT NOT NULL DEFAULT '';
    ALTER TABLE sys_project_discoveries ADD COLUMN planning_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(planning_json));
    ALTER TABLE sys_project_discoveries ADD COLUMN team_recommendation_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(team_recommendation_json));
    CREATE INDEX IF NOT EXISTS idx_discovery_workflow_status ON sys_discovery_workflow_runs(status, updated_at DESC);

    CREATE TABLE IF NOT EXISTS sys_discovery_workflow_stages (
        id TEXT PRIMARY KEY,
        workflow_id TEXT NOT NULL REFERENCES sys_discovery_workflow_runs(workflow_id) ON DELETE CASCADE,
        stage_key TEXT NOT NULL,
        stage_order INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','ready','running','completed','blocked','failed','skipped')),
        input_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(input_json)),
        output_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(output_json)),
        attempt_count INTEGER NOT NULL DEFAULT 0,
        error_message TEXT NOT NULL DEFAULT '',
        started_at TEXT,
        completed_at TEXT,
        updated_at TEXT NOT NULL,
        UNIQUE(workflow_id, stage_key)
    );
    CREATE INDEX IF NOT EXISTS idx_discovery_workflow_stages ON sys_discovery_workflow_stages(workflow_id, stage_order);

    CREATE TABLE IF NOT EXISTS sys_discovery_workflow_events (
        id TEXT PRIMARY KEY,
        workflow_id TEXT NOT NULL REFERENCES sys_discovery_workflow_runs(workflow_id) ON DELETE CASCADE,
        stage_key TEXT NOT NULL,
        event_type TEXT NOT NULL,
        actor_type TEXT NOT NULL DEFAULT 'system',
        details_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(details_json)),
        created_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_discovery_workflow_events ON sys_discovery_workflow_events(workflow_id, created_at);
    """
