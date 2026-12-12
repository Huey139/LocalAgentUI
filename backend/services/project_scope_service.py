from __future__ import annotations

import json
from typing import Any

from ..database import connect, new_id, now_iso

SCOPE_TYPES = {"business", "data", "technical"}


def _decode(row: Any) -> dict[str, Any]:
    item = dict(row)
    item["snapshot"] = json.loads(item.pop("snapshot_json") or "{}")
    return item


def create_scope_version(
    project_id: str,
    scope_type: str,
    snapshot: dict[str, Any],
    change_summary: str = "",
    created_by: str = "user",
) -> dict[str, Any]:
    """Create a new immutable-after-approval project scope version."""
    if scope_type not in SCOPE_TYPES:
        raise ValueError("scope_type must be business, data, or technical.")
    if not isinstance(snapshot, dict):
        raise ValueError("snapshot must be a JSON object.")
    now = now_iso()
    scope_id = new_id()
    with connect() as conn:
        if not conn.execute("SELECT 1 FROM sys_projects WHERE id=?", (project_id,)).fetchone():
            raise ValueError("Project not found.")
        version = int(conn.execute(
            "SELECT COALESCE(MAX(version),0)+1 FROM sys_project_scope_versions WHERE project_id=? AND scope_type=?",
            (project_id, scope_type),
        ).fetchone()[0])
        conn.execute(
            """INSERT INTO sys_project_scope_versions
            (id,project_id,scope_type,version,status,snapshot_json,change_summary,created_by,created_at)
            VALUES(?,?,?,?,'draft',?,?,?,?)""",
            (scope_id, project_id, scope_type, version,
             json.dumps(snapshot, ensure_ascii=False, sort_keys=True), change_summary, created_by, now),
        )
        row = conn.execute("SELECT * FROM sys_project_scope_versions WHERE id=?", (scope_id,)).fetchone()
    return _decode(row)


def list_scope_versions(project_id: str, scope_type: str | None = None) -> list[dict[str, Any]]:
    with connect() as conn:
        if scope_type and scope_type not in SCOPE_TYPES:
            raise ValueError("Invalid scope_type.")
        if scope_type:
            rows = conn.execute(
                "SELECT * FROM sys_project_scope_versions WHERE project_id=? AND scope_type=? ORDER BY version DESC",
                (project_id, scope_type),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM sys_project_scope_versions WHERE project_id=? ORDER BY scope_type,version DESC",
                (project_id,),
            ).fetchall()
    return [_decode(row) for row in rows]


def get_scope_version(scope_version_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM sys_project_scope_versions WHERE id=?", (scope_version_id,)).fetchone()
    return _decode(row) if row else None


def submit_scope_version(scope_version_id: str) -> dict[str, Any]:
    now = now_iso()
    with connect() as conn:
        row = conn.execute("SELECT status FROM sys_project_scope_versions WHERE id=?", (scope_version_id,)).fetchone()
        if not row:
            raise ValueError("Scope version not found.")
        if row["status"] not in {"draft", "changes_requested"}:
            raise ValueError("Only draft or changes-requested scope versions can be submitted.")
        conn.execute(
            "UPDATE sys_project_scope_versions SET status='pending_approval',submitted_at=? WHERE id=?",
            (now, scope_version_id),
        )
        result = conn.execute("SELECT * FROM sys_project_scope_versions WHERE id=?", (scope_version_id,)).fetchone()
    return _decode(result)


def approve_scope_version(scope_version_id: str, approved_by: str = "user") -> dict[str, Any]:
    now = now_iso()
    with connect() as conn:
        row = conn.execute("SELECT * FROM sys_project_scope_versions WHERE id=?", (scope_version_id,)).fetchone()
        if not row:
            raise ValueError("Scope version not found.")
        if row["status"] != "pending_approval":
            raise ValueError("Only pending-approval scope versions can be approved.")
        # The previous approved version remains active until this approval succeeds.
        conn.execute(
            "UPDATE sys_project_scope_versions SET status='superseded' WHERE project_id=? AND scope_type=? AND status='approved'",
            (row["project_id"], row["scope_type"]),
        )
        conn.execute(
            "UPDATE sys_project_scope_versions SET status='approved',approved_by=?,approved_at=? WHERE id=?",
            (approved_by, now, scope_version_id),
        )
        result = conn.execute("SELECT * FROM sys_project_scope_versions WHERE id=?", (scope_version_id,)).fetchone()
    return _decode(result)


def request_scope_changes(scope_version_id: str) -> dict[str, Any]:
    with connect() as conn:
        row = conn.execute("SELECT status FROM sys_project_scope_versions WHERE id=?", (scope_version_id,)).fetchone()
        if not row:
            raise ValueError("Scope version not found.")
        if row["status"] != "pending_approval":
            raise ValueError("Only pending-approval scope versions can be returned for changes.")
        conn.execute("UPDATE sys_project_scope_versions SET status='changes_requested' WHERE id=?", (scope_version_id,))
        result = conn.execute("SELECT * FROM sys_project_scope_versions WHERE id=?", (scope_version_id,)).fetchone()
    return _decode(result)
