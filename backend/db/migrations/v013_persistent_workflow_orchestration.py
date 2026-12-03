from __future__ import annotations

VERSION = 13
NAME = "persistent_workflow_orchestration"


def load_sql() -> str:
    return """
    CREATE TABLE IF NOT EXISTS sys_workflow_runs (
        id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES sys_projects(id) ON DELETE CASCADE,
        conversation_id TEXT,
        execution_run_id TEXT REFERENCES sys_project_execution_runs(id) ON DELETE SET NULL,
        workflow_type TEXT NOT NULL DEFAULT 'project_execution',
        status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','paused','waiting_approval','waiting_review','completed','failed','cancelled')),
        current_step TEXT NOT NULL DEFAULT 'initialise',
        initiated_by TEXT NOT NULL DEFAULT 'main_agent',
        request_summary TEXT NOT NULL DEFAULT '',
        state_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(state_json)),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        completed_at TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_workflow_runs_project ON sys_workflow_runs(project_id, created_at DESC);
    CREATE UNIQUE INDEX IF NOT EXISTS idx_workflow_runs_one_active_project
      ON sys_workflow_runs(project_id) WHERE status IN ('active','waiting_approval','waiting_review');

    CREATE TABLE IF NOT EXISTS sys_workflow_steps (
        id TEXT PRIMARY KEY,
        workflow_run_id TEXT NOT NULL REFERENCES sys_workflow_runs(id) ON DELETE CASCADE,
        step_key TEXT NOT NULL,
        step_order INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','running','completed','skipped','blocked','failed')),
        input_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(input_json)),
        output_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(output_json)),
        started_at TEXT,
        completed_at TEXT,
        error_message TEXT NOT NULL DEFAULT '',
        UNIQUE(workflow_run_id, step_key)
    );
    CREATE INDEX IF NOT EXISTS idx_workflow_steps_run ON sys_workflow_steps(workflow_run_id, step_order);

    CREATE TABLE IF NOT EXISTS sys_workflow_events (
        id TEXT PRIMARY KEY,
        workflow_run_id TEXT NOT NULL REFERENCES sys_workflow_runs(id) ON DELETE CASCADE,
        event_type TEXT NOT NULL,
        actor_type TEXT NOT NULL DEFAULT 'system',
        details_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(details_json)),
        created_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_workflow_events_run ON sys_workflow_events(workflow_run_id, created_at);
    """
