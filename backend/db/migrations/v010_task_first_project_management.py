from __future__ import annotations

VERSION = 10
NAME = "task_first_project_management"


def load_sql() -> str:
    return """
    ALTER TABLE sys_tasks ADD COLUMN deliverables_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(deliverables_json));
    ALTER TABLE sys_tasks ADD COLUMN required_capabilities_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(required_capabilities_json));
    ALTER TABLE sys_tasks ADD COLUMN required_tools_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(required_tools_json));
    ALTER TABLE sys_task_assignments ADD COLUMN team_member_id TEXT REFERENCES sys_team_members(id) ON DELETE SET NULL;

    CREATE TABLE IF NOT EXISTS sys_project_plan_versions (
        id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES sys_projects(id) ON DELETE CASCADE,
        version INTEGER NOT NULL CHECK (version > 0),
        plan_type TEXT NOT NULL DEFAULT 'task_plan' CHECK (plan_type IN ('task_plan','execution_plan')),
        status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','pending_approval','approved','changes_requested','superseded')),
        snapshot_json TEXT NOT NULL CHECK (json_valid(snapshot_json)),
        change_summary TEXT NOT NULL DEFAULT '',
        created_by TEXT NOT NULL DEFAULT 'main_agent',
        created_at TEXT NOT NULL,
        approved_at TEXT,
        UNIQUE(project_id, plan_type, version)
    );
    CREATE INDEX IF NOT EXISTS idx_project_plan_versions_project ON sys_project_plan_versions(project_id, plan_type, version DESC);

    CREATE TABLE IF NOT EXISTS sys_plan_change_logs (
        id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES sys_projects(id) ON DELETE CASCADE,
        plan_version_id TEXT REFERENCES sys_project_plan_versions(id) ON DELETE SET NULL,
        change_type TEXT NOT NULL,
        reason TEXT NOT NULL DEFAULT '',
        before_json TEXT CHECK (before_json IS NULL OR json_valid(before_json)),
        after_json TEXT CHECK (after_json IS NULL OR json_valid(after_json)),
        impacted_task_ids_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(impacted_task_ids_json)),
        approval_status TEXT NOT NULL DEFAULT 'not_required' CHECK (approval_status IN ('not_required','pending','approved','rejected')),
        actor TEXT NOT NULL DEFAULT 'main_agent',
        created_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_plan_change_logs_project ON sys_plan_change_logs(project_id, created_at DESC);

    CREATE TABLE IF NOT EXISTS sys_teams (
        id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL UNIQUE REFERENCES sys_projects(id) ON DELETE CASCADE,
        name TEXT NOT NULL,
        team_lead_agent_id TEXT REFERENCES sys_agents(id) ON DELETE SET NULL,
        source_team_plan_id TEXT REFERENCES sys_team_plans(id) ON DELETE SET NULL,
        status TEXT NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed','active','archived')),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS sys_team_members (
        id TEXT PRIMARY KEY,
        team_id TEXT NOT NULL REFERENCES sys_teams(id) ON DELETE CASCADE,
        agent_id TEXT NOT NULL REFERENCES sys_agents(id) ON DELETE RESTRICT,
        role TEXT NOT NULL DEFAULT 'specialist',
        responsibilities TEXT NOT NULL DEFAULT '',
        selection_rationale TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','inactive','replaced')),
        joined_at TEXT NOT NULL,
        left_at TEXT,
        CHECK (left_at IS NULL OR left_at >= joined_at)
    );
    CREATE UNIQUE INDEX IF NOT EXISTS idx_team_member_active_unique ON sys_team_members(team_id, agent_id) WHERE status='active';
    CREATE INDEX IF NOT EXISTS idx_team_members_team ON sys_team_members(team_id, status);
    CREATE INDEX IF NOT EXISTS idx_task_assignments_member ON sys_task_assignments(team_member_id);
    """
