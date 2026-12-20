from __future__ import annotations

# The original schema capped sys_task_executions.attempt_number at 1..3, so a
# Task could only ever run three times. Main Agent self-recovery legitimately
# starts a fresh retry window after fixing a Task, which needs attempt 4, 5, ...
# The retry *window* limit (3 per window) is enforced in the orchestrator via
# sys_tasks.retry_count; the execution history keeps every attempt.
#
# SQLite cannot drop a CHECK constraint in place, so the table is rebuilt.
# Other tables reference it (results, QA reviews), so this migration runs with
# foreign key enforcement switched off (see migration_manager).

VERSION = 24
NAME = "unbounded_task_execution_attempts"
FOREIGN_KEYS_OFF = True


def load_sql() -> str:
    return """
    CREATE TABLE sys_task_executions_v024 (
        id TEXT PRIMARY KEY,
        task_id TEXT NOT NULL REFERENCES sys_tasks(id) ON DELETE CASCADE,
        agent_id TEXT REFERENCES sys_agents(id) ON DELETE SET NULL,
        attempt_number INTEGER NOT NULL CHECK (attempt_number >= 1),
        execution_status TEXT NOT NULL DEFAULT 'running' CHECK (execution_status IN ('running','succeeded','failed','cancelled','interrupted')),
        started_at TEXT NOT NULL,
        completed_at TEXT,
        duration_minutes INTEGER CHECK (duration_minutes IS NULL OR duration_minutes >= 0),
        error_message TEXT NOT NULL DEFAULT '',
        result_summary TEXT NOT NULL DEFAULT '',
        execution_job_id TEXT,
        context_id TEXT,
        UNIQUE (task_id, attempt_number)
    );
    INSERT INTO sys_task_executions_v024(id,task_id,agent_id,attempt_number,execution_status,started_at,completed_at,duration_minutes,error_message,result_summary,execution_job_id,context_id)
        SELECT id,task_id,agent_id,attempt_number,execution_status,started_at,completed_at,duration_minutes,error_message,result_summary,execution_job_id,context_id FROM sys_task_executions;
    DROP TABLE sys_task_executions;
    ALTER TABLE sys_task_executions_v024 RENAME TO sys_task_executions;
    CREATE INDEX IF NOT EXISTS idx_sys_executions_task ON sys_task_executions(task_id, attempt_number);
    CREATE INDEX IF NOT EXISTS idx_task_executions_job ON sys_task_executions(execution_job_id);
    CREATE INDEX IF NOT EXISTS idx_task_executions_context ON sys_task_executions(context_id);
    """
