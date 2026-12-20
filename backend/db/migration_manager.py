from __future__ import annotations

import hashlib
import sqlite3
import time

from .migrations import v001_initial_schema, v002_project_lifecycle, v003_independent_team_plans, v004_context_workspaces_artifacts, v005_data_imports, v006_conversation_memory, v007_context_memory_management, v008_chat_turn_idempotency, v009_project_workspace, v010_task_first_project_management, v011_project_knowledge, v012_autonomous_project_execution, v013_persistent_workflow_orchestration, v014_global_resource_registry, v015_project_scope_versioning, v016_project_initiation_package, v017_conversation_discovery, v018_business_decision_registry, v019_discovery_workflow_controller, v020_proposal_optional_project_initiation, v021_backfill_parent_task_dependencies, v022_isolated_task_execution_contexts, v023_task_quality_assurance, v024_unbounded_task_execution_attempts, v025_requirements_and_playbooks, v026_prompt_versions, v027_task_specifications, v028_task_contracts_and_checks
from ..database import now_iso

MIGRATIONS = [v001_initial_schema, v002_project_lifecycle, v003_independent_team_plans, v004_context_workspaces_artifacts, v005_data_imports, v006_conversation_memory, v007_context_memory_management, v008_chat_turn_idempotency, v009_project_workspace, v010_task_first_project_management, v011_project_knowledge, v012_autonomous_project_execution, v013_persistent_workflow_orchestration, v014_global_resource_registry, v015_project_scope_versioning, v016_project_initiation_package, v017_conversation_discovery, v018_business_decision_registry, v019_discovery_workflow_controller, v020_proposal_optional_project_initiation, v021_backfill_parent_task_dependencies, v022_isolated_task_execution_contexts, v023_task_quality_assurance, v024_unbounded_task_execution_attempts, v025_requirements_and_playbooks, v026_prompt_versions, v027_task_specifications, v028_task_contracts_and_checks]


def _execute_script_transactionally(conn: sqlite3.Connection, script: str) -> None:
    """Execute a SQL script statement-by-statement without executescript's implicit COMMIT."""
    statement = ""
    for line in script.splitlines():
        statement += line + "\n"
        if sqlite3.complete_statement(statement):
            sql = statement.strip()
            if sql:
                conn.execute(sql)
            statement = ""
    if statement.strip():
        raise RuntimeError("Incomplete SQL statement in migration script.")


def ensure_migration_table(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS sys_schema_migrations (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            checksum TEXT NOT NULL,
            applied_at TEXT NOT NULL,
            execution_time_ms INTEGER NOT NULL DEFAULT 0 CHECK (execution_time_ms >= 0)
        )
    """)


def current_version(conn: sqlite3.Connection) -> int:
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sys_schema_migrations'"
    ).fetchone()
    if not exists:
        return 0
    row = conn.execute("SELECT COALESCE(MAX(version), 0) FROM sys_schema_migrations").fetchone()
    return int(row[0])


def apply_pending_migrations(conn: sqlite3.Connection) -> int:
    ensure_migration_table(conn)
    applied_version = current_version(conn)
    latest_supported = max((migration.VERSION for migration in MIGRATIONS), default=0)
    if applied_version > latest_supported:
        raise RuntimeError(
            f"Database schema version {applied_version} is newer than this application supports."
        )
    for migration in MIGRATIONS:
        if migration.VERSION <= applied_version:
            recorded = conn.execute(
                "SELECT checksum FROM sys_schema_migrations WHERE version=?",
                (migration.VERSION,),
            ).fetchone()
            expected = hashlib.sha256(migration.load_sql().encode("utf-8")).hexdigest()
            if not recorded or recorded["checksum"] != expected:
                raise RuntimeError(
                    f"Migration checksum mismatch for schema version {migration.VERSION}. "
                    "Do not edit an applied migration; create a new migration version."
                )
            continue
        sql = migration.load_sql()
        checksum = hashlib.sha256(sql.encode("utf-8")).hexdigest()
        started = time.perf_counter()
        # Table rebuilds must not fire ON DELETE actions of tables that reference
        # the rebuilt table. PRAGMA foreign_keys only takes effect outside a
        # transaction, so it is switched before BEGIN and restored afterwards.
        foreign_keys_off = bool(getattr(migration, "FOREIGN_KEYS_OFF", False))
        previous_fk = None
        if foreign_keys_off:
            previous_fk = int(conn.execute("PRAGMA foreign_keys").fetchone()[0])
            conn.execute("PRAGMA foreign_keys=OFF")
        conn.execute("BEGIN IMMEDIATE")
        try:
            _execute_script_transactionally(conn, sql)
            if foreign_keys_off:
                violations = conn.execute("PRAGMA foreign_key_check").fetchall()
                rebuilt = [row for row in violations if str(row[2]) in {"sys_task_executions"} or str(row[0]) in {"sys_task_executions"}]
                if rebuilt:
                    raise RuntimeError(f"Migration {migration.VERSION} left foreign key violations: {[tuple(r) for r in rebuilt][:5]}")
            elapsed_ms = max(0, int((time.perf_counter() - started) * 1000))
            conn.execute(
                "INSERT INTO sys_schema_migrations(version,name,checksum,applied_at,execution_time_ms) VALUES(?,?,?,?,?)",
                (migration.VERSION, migration.NAME, checksum, now_iso(), elapsed_ms),
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            if foreign_keys_off and previous_fk:
                conn.execute("PRAGMA foreign_keys=ON")
        applied_version = migration.VERSION
    return applied_version
