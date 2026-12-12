from __future__ import annotations

VERSION = 22
NAME = "isolated_task_execution_contexts"


def load_sql() -> str:
    return """
    CREATE TABLE IF NOT EXISTS sys_project_orchestration_contexts (
        id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES sys_projects(id) ON DELETE CASCADE,
        workflow_run_id TEXT REFERENCES sys_workflow_runs(id) ON DELETE SET NULL,
        context_version INTEGER NOT NULL DEFAULT 1,
        context_summary_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(context_summary_json)),
        decisions_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(decisions_json)),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE(project_id, context_version)
    );
    CREATE INDEX IF NOT EXISTS idx_project_orchestration_context_project
      ON sys_project_orchestration_contexts(project_id, context_version DESC);

    CREATE TABLE IF NOT EXISTS sys_task_execution_contexts (
        id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES sys_projects(id) ON DELETE CASCADE,
        task_id TEXT NOT NULL REFERENCES sys_tasks(id) ON DELETE CASCADE,
        execution_id TEXT,
        context_version INTEGER NOT NULL DEFAULT 1,
        context_payload_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(context_payload_json)),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE(task_id, context_version)
    );
    CREATE INDEX IF NOT EXISTS idx_task_execution_context_task
      ON sys_task_execution_contexts(task_id, context_version DESC);

    CREATE TABLE IF NOT EXISTS sys_task_execution_jobs (
        id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES sys_projects(id) ON DELETE CASCADE,
        task_id TEXT NOT NULL REFERENCES sys_tasks(id) ON DELETE CASCADE,
        execution_id TEXT,
        context_id TEXT NOT NULL REFERENCES sys_task_execution_contexts(id) ON DELETE RESTRICT,
        assigned_agent_id TEXT REFERENCES sys_agents(id) ON DELETE SET NULL,
        status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','succeeded','failed','cancelled','interrupted')),
        execution_mode TEXT NOT NULL DEFAULT 'serial' CHECK (execution_mode IN ('serial','parallel')),
        attempt_number INTEGER NOT NULL DEFAULT 1,
        input_artifacts_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(input_artifacts_json)),
        output_artifacts_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(output_artifacts_json)),
        result_summary TEXT NOT NULL DEFAULT '',
        error_message TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        started_at TEXT,
        completed_at TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_task_execution_jobs_project
      ON sys_task_execution_jobs(project_id, status, created_at);
    CREATE INDEX IF NOT EXISTS idx_task_execution_jobs_task
      ON sys_task_execution_jobs(task_id, created_at DESC);

    CREATE TABLE IF NOT EXISTS sys_task_execution_messages (
        id TEXT PRIMARY KEY,
        execution_job_id TEXT NOT NULL REFERENCES sys_task_execution_jobs(id) ON DELETE CASCADE,
        sequence_no INTEGER NOT NULL,
        role TEXT NOT NULL CHECK (role IN ('system','user','assistant','tool')),
        content TEXT NOT NULL DEFAULT '',
        tool_call_json TEXT CHECK (tool_call_json IS NULL OR json_valid(tool_call_json)),
        metadata_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(metadata_json)),
        created_at TEXT NOT NULL,
        UNIQUE(execution_job_id, sequence_no)
    );
    CREATE INDEX IF NOT EXISTS idx_task_execution_messages_job
      ON sys_task_execution_messages(execution_job_id, sequence_no);

    CREATE TABLE IF NOT EXISTS sys_task_execution_checkpoints (
        id TEXT PRIMARY KEY,
        execution_job_id TEXT NOT NULL REFERENCES sys_task_execution_jobs(id) ON DELETE CASCADE,
        checkpoint_type TEXT NOT NULL,
        state_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(state_json)),
        created_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_task_execution_checkpoints_job
      ON sys_task_execution_checkpoints(execution_job_id, created_at DESC);

    ALTER TABLE sys_task_executions ADD COLUMN execution_job_id TEXT;
    ALTER TABLE sys_task_executions ADD COLUMN context_id TEXT;
    CREATE INDEX IF NOT EXISTS idx_task_executions_job ON sys_task_executions(execution_job_id);
    CREATE INDEX IF NOT EXISTS idx_task_executions_context ON sys_task_executions(context_id);
    """
