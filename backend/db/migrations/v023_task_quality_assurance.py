from __future__ import annotations

VERSION = 23
NAME = "task_quality_assurance"


def load_sql() -> str:
    return """
    ALTER TABLE sys_tasks ADD COLUMN qa_required INTEGER NOT NULL DEFAULT 1 CHECK (qa_required IN (0,1));
    ALTER TABLE sys_tasks ADD COLUMN qa_status TEXT NOT NULL DEFAULT 'not_tested' CHECK (qa_status IN ('not_tested','pending','in_progress','passed','failed','not_required'));
    UPDATE sys_tasks
    SET qa_required = CASE WHEN EXISTS (SELECT 1 FROM sys_task_executions e WHERE e.task_id=sys_tasks.id) THEN 1 ELSE 0 END,
        qa_status = CASE
          WHEN EXISTS (SELECT 1 FROM sys_task_executions e WHERE e.task_id=sys_tasks.id) THEN
            CASE WHEN EXISTS (
              SELECT 1 FROM sys_task_executions e
              JOIN sys_task_execution_jobs j ON j.id=e.execution_job_id
              WHERE e.task_id=sys_tasks.id
                AND e.id=(SELECT e2.id FROM sys_task_executions e2 WHERE e2.task_id=sys_tasks.id ORDER BY e2.started_at DESC LIMIT 1)
                AND e.execution_status='succeeded' AND j.status='succeeded'
            ) THEN 'pending' ELSE 'not_tested' END
          ELSE 'not_required' END,
        status = CASE WHEN status='completed' AND EXISTS (SELECT 1 FROM sys_task_executions e WHERE e.task_id=sys_tasks.id) THEN
          CASE WHEN EXISTS (
            SELECT 1 FROM sys_task_executions e
            JOIN sys_task_execution_jobs j ON j.id=e.execution_job_id
            WHERE e.task_id=sys_tasks.id
              AND e.id=(SELECT e2.id FROM sys_task_executions e2 WHERE e2.task_id=sys_tasks.id ORDER BY e2.started_at DESC LIMIT 1)
              AND e.execution_status='succeeded' AND j.status='succeeded'
          ) THEN 'under_review' ELSE 'rework_required' END
        ELSE status END;
    CREATE TABLE IF NOT EXISTS sys_task_quality_reviews (
        id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES sys_projects(id) ON DELETE CASCADE,
        task_id TEXT REFERENCES sys_tasks(id) ON DELETE CASCADE,
        execution_id TEXT REFERENCES sys_task_executions(id) ON DELETE SET NULL,
        execution_job_id TEXT REFERENCES sys_task_execution_jobs(id) ON DELETE SET NULL,
        reviewer_agent_id TEXT REFERENCES sys_agents(id) ON DELETE SET NULL,
        test_level TEXT NOT NULL CHECK (test_level IN ('task','integration','system','regression','delivery')),
        status TEXT NOT NULL CHECK (status IN ('passed','failed','blocked')),
        summary TEXT NOT NULL DEFAULT '',
        findings_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(findings_json)),
        evidence_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(evidence_json)),
        created_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_task_quality_reviews_task ON sys_task_quality_reviews(task_id, created_at DESC);
    CREATE INDEX IF NOT EXISTS idx_task_quality_reviews_project ON sys_task_quality_reviews(project_id, created_at DESC);
    """
