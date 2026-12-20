from __future__ import annotations

VERSION = 28
NAME = "task_contracts_and_checks"


def load_sql() -> str:
    # V2.22.0.0: the system runs each Task's structured checks and keeps every run;
    # every QA review records what kind of failure it was, so a system fault is never
    # shown or counted as a defect in the work.
    return """
    CREATE TABLE IF NOT EXISTS sys_task_check_results (
        id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL,
        task_id TEXT NOT NULL REFERENCES sys_tasks(id) ON DELETE CASCADE,
        execution_id TEXT,
        stage TEXT NOT NULL CHECK (stage IN ('self_check', 'system')),
        passed INTEGER NOT NULL DEFAULT 0,
        failed INTEGER NOT NULL DEFAULT 0,
        unverified INTEGER NOT NULL DEFAULT 0,
        results_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(results_json)),
        created_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_task_check_results_task ON sys_task_check_results(task_id, created_at);
    ALTER TABLE sys_task_quality_reviews ADD COLUMN failure_kind TEXT NOT NULL DEFAULT '';
    """
