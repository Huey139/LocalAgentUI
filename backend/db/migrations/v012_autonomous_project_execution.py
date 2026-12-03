from __future__ import annotations

VERSION = 12
NAME = "autonomous_project_execution"


def load_sql() -> str:
    return """
    CREATE TABLE IF NOT EXISTS sys_project_execution_runs (
        id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES sys_projects(id) ON DELETE CASCADE,
        status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','paused','completed','failed','cancelled')),
        started_at TEXT NOT NULL,
        completed_at TEXT,
        initiated_by TEXT NOT NULL DEFAULT 'main_agent',
        summary TEXT NOT NULL DEFAULT '',
        metadata_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(metadata_json))
    );
    CREATE INDEX IF NOT EXISTS idx_project_execution_runs_project ON sys_project_execution_runs(project_id, started_at DESC);

    CREATE TABLE IF NOT EXISTS sys_task_execution_results (
        id TEXT PRIMARY KEY,
        execution_id TEXT NOT NULL REFERENCES sys_task_executions(id) ON DELETE CASCADE,
        task_id TEXT NOT NULL REFERENCES sys_tasks(id) ON DELETE CASCADE,
        project_id TEXT NOT NULL REFERENCES sys_projects(id) ON DELETE CASCADE,
        agent_id TEXT REFERENCES sys_agents(id) ON DELETE SET NULL,
        dispatch_id TEXT NOT NULL DEFAULT '',
        result_text TEXT NOT NULL DEFAULT '',
        result_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(result_json)),
        review_status TEXT NOT NULL DEFAULT 'pending' CHECK (review_status IN ('pending','accepted','revision_requested','rejected')),
        review_comment TEXT NOT NULL DEFAULT '',
        reviewed_at TEXT,
        created_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_task_execution_results_task ON sys_task_execution_results(task_id, created_at DESC);
    """
