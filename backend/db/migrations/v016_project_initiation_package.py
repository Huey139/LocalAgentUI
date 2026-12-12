from __future__ import annotations

VERSION = 16
NAME = "project_initiation_package_and_baseline"


def load_sql() -> str:
    return """
    CREATE TABLE IF NOT EXISTS sys_project_initiation_packages (
        id TEXT PRIMARY KEY,
        proposal_id TEXT NOT NULL REFERENCES sys_project_proposals(id) ON DELETE CASCADE,
        version INTEGER NOT NULL CHECK (version > 0),
        status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','ready_for_approval','pending_approval','approved','changes_requested','rejected','superseded')),
        package_json TEXT NOT NULL CHECK (json_valid(package_json)),
        validation_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(validation_json)),
        approval_request_id TEXT REFERENCES sys_approval_requests(id) ON DELETE SET NULL,
        created_by TEXT NOT NULL DEFAULT 'main_agent',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        submitted_at TEXT,
        approved_at TEXT,
        approved_by TEXT,
        UNIQUE(proposal_id, version)
    );
    CREATE INDEX IF NOT EXISTS idx_initiation_packages_proposal
      ON sys_project_initiation_packages(proposal_id, version DESC);
    CREATE INDEX IF NOT EXISTS idx_initiation_packages_status
      ON sys_project_initiation_packages(status, updated_at);

    CREATE TABLE IF NOT EXISTS sys_project_baselines (
        id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES sys_projects(id) ON DELETE CASCADE,
        version INTEGER NOT NULL CHECK (version > 0),
        initiation_package_id TEXT NOT NULL REFERENCES sys_project_initiation_packages(id) ON DELETE RESTRICT,
        baseline_json TEXT NOT NULL CHECK (json_valid(baseline_json)),
        status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','superseded')),
        approved_by TEXT NOT NULL,
        approved_at TEXT NOT NULL,
        created_at TEXT NOT NULL,
        UNIQUE(project_id, version)
    );
    CREATE UNIQUE INDEX IF NOT EXISTS idx_project_baseline_one_active
      ON sys_project_baselines(project_id) WHERE status='active';
    CREATE INDEX IF NOT EXISTS idx_project_baselines_package
      ON sys_project_baselines(initiation_package_id);

    CREATE TABLE IF NOT EXISTS sys_project_baseline_items (
        id TEXT PRIMARY KEY,
        baseline_id TEXT NOT NULL REFERENCES sys_project_baselines(id) ON DELETE CASCADE,
        object_type TEXT NOT NULL CHECK (object_type IN ('scope','readiness','plan','resource_analysis','team_plan','deliverables','risks','acceptance_criteria')),
        object_key TEXT NOT NULL,
        object_id TEXT,
        object_version TEXT,
        snapshot_json TEXT NOT NULL CHECK (json_valid(snapshot_json)),
        created_at TEXT NOT NULL,
        UNIQUE(baseline_id, object_type, object_key)
    );
    CREATE INDEX IF NOT EXISTS idx_project_baseline_items_lookup
      ON sys_project_baseline_items(baseline_id, object_type);

    CREATE TRIGGER IF NOT EXISTS trg_approved_initiation_package_immutable
    BEFORE UPDATE OF proposal_id, version, package_json, validation_json, created_by, created_at
    ON sys_project_initiation_packages
    WHEN OLD.status IN ('approved','superseded')
    BEGIN
      SELECT RAISE(ABORT, 'Approved initiation package is immutable; create a new package version.');
    END;

    CREATE TRIGGER IF NOT EXISTS trg_approved_initiation_package_delete_forbidden
    BEFORE DELETE ON sys_project_initiation_packages
    WHEN OLD.status IN ('approved','superseded')
    BEGIN
      SELECT RAISE(ABORT, 'Approved initiation package history cannot be deleted.');
    END;

    CREATE TRIGGER IF NOT EXISTS trg_initiation_package_status_guard
    BEFORE UPDATE OF status ON sys_project_initiation_packages
    WHEN NOT (
      NEW.status = OLD.status OR
      (OLD.status = 'draft' AND NEW.status IN ('ready_for_approval','pending_approval')) OR
      (OLD.status = 'ready_for_approval' AND NEW.status IN ('draft','pending_approval')) OR
      (OLD.status = 'pending_approval' AND NEW.status IN ('approved','changes_requested','rejected')) OR
      (OLD.status = 'changes_requested' AND NEW.status IN ('draft','ready_for_approval','pending_approval')) OR
      (OLD.status = 'approved' AND NEW.status = 'superseded')
    )
    BEGIN
      SELECT RAISE(ABORT, 'Invalid Project Initiation Package status transition.');
    END;

    CREATE TRIGGER IF NOT EXISTS trg_project_baseline_immutable
    BEFORE UPDATE OF project_id, version, initiation_package_id, baseline_json, approved_by, approved_at, created_at
    ON sys_project_baselines
    BEGIN
      SELECT RAISE(ABORT, 'Project Baselines are immutable; create a new baseline through an approved change.');
    END;

    CREATE TRIGGER IF NOT EXISTS trg_project_baseline_delete_forbidden
    BEFORE DELETE ON sys_project_baselines
    BEGIN
      SELECT RAISE(ABORT, 'Project Baseline history cannot be deleted.');
    END;
    """
