from __future__ import annotations

VERSION = 25
NAME = "requirements_and_playbooks"


def load_sql() -> str:
    return """
    CREATE TABLE IF NOT EXISTS sys_project_requirements (
        id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES sys_projects(id) ON DELETE CASCADE,
        code TEXT NOT NULL,
        text TEXT NOT NULL,
        position INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','removed')),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE(project_id, code)
    );
    CREATE INDEX IF NOT EXISTS idx_project_requirements_project ON sys_project_requirements(project_id, position);

    CREATE TABLE IF NOT EXISTS sys_task_requirements (
        task_id TEXT NOT NULL REFERENCES sys_tasks(id) ON DELETE CASCADE,
        requirement_id TEXT NOT NULL REFERENCES sys_project_requirements(id) ON DELETE CASCADE,
        source TEXT NOT NULL DEFAULT 'plan' CHECK (source IN ('plan','system','playbook')),
        created_at TEXT NOT NULL,
        PRIMARY KEY (task_id, requirement_id)
    );
    CREATE INDEX IF NOT EXISTS idx_task_requirements_requirement ON sys_task_requirements(requirement_id);

    CREATE TABLE IF NOT EXISTS sys_playbooks (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        objective TEXT NOT NULL DEFAULT '',
        requirements_json TEXT NOT NULL DEFAULT '[]',
        plan_json TEXT NOT NULL DEFAULT '{}',
        source_project_id TEXT REFERENCES sys_projects(id) ON DELETE SET NULL,
        status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','archived')),
        use_count INTEGER NOT NULL DEFAULT 0,
        success_count INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS sys_project_playbook_links (
        project_id TEXT PRIMARY KEY REFERENCES sys_projects(id) ON DELETE CASCADE,
        playbook_id TEXT NOT NULL REFERENCES sys_playbooks(id) ON DELETE CASCADE,
        task_map_json TEXT NOT NULL DEFAULT '{}',
        applied_at TEXT NOT NULL
    );
    """
