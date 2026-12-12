from __future__ import annotations

VERSION = 20
NAME = "proposal_optional_project_initiation"


def load_sql() -> str:
    return """
    ALTER TABLE sys_project_discoveries
      ADD COLUMN project_id TEXT REFERENCES sys_projects(id) ON DELETE SET NULL;
    CREATE INDEX IF NOT EXISTS idx_project_discoveries_project
      ON sys_project_discoveries(project_id);
    """
