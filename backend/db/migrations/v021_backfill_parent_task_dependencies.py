from __future__ import annotations

VERSION = 21
NAME = "backfill_parent_task_execution_dependencies"


def load_sql() -> str:
    return """
    -- Older local-model plans sometimes persisted parent_task_id hierarchy but
    -- omitted the separate finish-to-start dependency edges. Backfill only
    -- projects with no dependency edges at all; an explicit existing graph is
    -- never modified or supplemented by inference.
    INSERT INTO sys_task_dependencies(id, task_id, depends_on_task_id, created_at)
    SELECT lower(hex(randomblob(16))), child.id, parent.id, child.created_at
    FROM sys_tasks child
    JOIN sys_tasks parent
      ON parent.id = child.parent_task_id
     AND parent.project_id = child.project_id
    WHERE child.parent_task_id IS NOT NULL
      AND child.parent_task_id != child.id
      AND NOT EXISTS (
          SELECT 1
          FROM sys_task_dependencies existing_edge
          JOIN sys_tasks project_task ON project_task.id = existing_edge.task_id
          WHERE project_task.project_id = child.project_id
      );
    """
