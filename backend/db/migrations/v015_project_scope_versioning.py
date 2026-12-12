from __future__ import annotations

VERSION = 15
NAME = "project_scope_versioning"


def load_sql() -> str:
    return """
    CREATE TABLE IF NOT EXISTS sys_project_scope_versions (
        id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES sys_projects(id) ON DELETE CASCADE,
        scope_type TEXT NOT NULL CHECK (scope_type IN ('business','data','technical')),
        version INTEGER NOT NULL CHECK (version > 0),
        status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','pending_approval','approved','changes_requested','superseded')),
        snapshot_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(snapshot_json)),
        change_summary TEXT NOT NULL DEFAULT '',
        created_by TEXT NOT NULL DEFAULT 'user',
        created_at TEXT NOT NULL,
        submitted_at TEXT,
        approved_by TEXT,
        approved_at TEXT,
        UNIQUE(project_id, scope_type, version)
    );
    CREATE INDEX IF NOT EXISTS idx_project_scope_versions_lookup
      ON sys_project_scope_versions(project_id, scope_type, version DESC);
    CREATE INDEX IF NOT EXISTS idx_project_scope_versions_status
      ON sys_project_scope_versions(project_id, status);

    ALTER TABLE sys_project_resource_requirements
      ADD COLUMN scope_version_id TEXT REFERENCES sys_project_scope_versions(id) ON DELETE RESTRICT;
    ALTER TABLE sys_project_resource_requirements
      ADD COLUMN priority TEXT NOT NULL DEFAULT 'required' CHECK (priority IN ('required','optional'));
    ALTER TABLE sys_project_resource_requirements
      ADD COLUMN validated_at TEXT;
    ALTER TABLE sys_project_resource_requirements
      ADD COLUMN validation_result_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(validation_result_json));
    CREATE INDEX IF NOT EXISTS idx_resource_requirements_scope_version
      ON sys_project_resource_requirements(scope_version_id);

    CREATE TRIGGER IF NOT EXISTS trg_scope_approved_snapshot_immutable
    BEFORE UPDATE OF project_id, scope_type, version, snapshot_json, change_summary, created_by, created_at
    ON sys_project_scope_versions
    WHEN OLD.status IN ('approved','superseded')
    BEGIN
      SELECT RAISE(ABORT, 'Approved project scope snapshots are immutable; create a new version.');
    END;

    CREATE TRIGGER IF NOT EXISTS trg_scope_approved_delete_forbidden
    BEFORE DELETE ON sys_project_scope_versions
    WHEN OLD.status IN ('approved','superseded')
    BEGIN
      SELECT RAISE(ABORT, 'Approved project scope history cannot be deleted.');
    END;

    CREATE TRIGGER IF NOT EXISTS trg_scope_status_transition_guard
    BEFORE UPDATE OF status ON sys_project_scope_versions
    WHEN NOT (
      NEW.status = OLD.status OR
      (OLD.status = 'draft' AND NEW.status = 'pending_approval') OR
      (OLD.status = 'pending_approval' AND NEW.status IN ('approved','changes_requested')) OR
      (OLD.status = 'changes_requested' AND NEW.status = 'pending_approval') OR
      (OLD.status = 'approved' AND NEW.status = 'superseded')
    )
    BEGIN
      SELECT RAISE(ABORT, 'Invalid Project Scope status transition.');
    END;
    """
