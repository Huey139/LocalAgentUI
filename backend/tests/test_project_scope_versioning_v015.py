from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from .. import database
from ..database import connect, now_iso
from ..db.bootstrap import initialize_database
from ..services.project_scope_service import (
    approve_scope_version,
    create_scope_version,
    get_scope_version,
    list_scope_versions,
    request_scope_changes,
    submit_scope_version,
)


class ProjectScopeVersioningV015Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_patch = patch.object(database, "DB_PATH", Path(self.temp.name) / "test.db")
        self.db_patch.start()
        initialize_database()
        stamp = now_iso()
        with connect() as conn:
            conn.execute(
                "INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('p1','Project 1',?,?)",
                (stamp, stamp),
            )

    def tearDown(self):
        self.db_patch.stop()
        self.temp.cleanup()

    def test_scope_versions_increment_independently_by_type(self):
        b1 = create_scope_version("p1", "business", {"objectives": ["Forecast"]})
        b2 = create_scope_version("p1", "business", {"objectives": ["Forecast and optimise"]})
        d1 = create_scope_version("p1", "data", {"data_sources": []})
        self.assertEqual((b1["version"], b2["version"], d1["version"]), (1, 2, 1))
        self.assertEqual(len(list_scope_versions("p1")), 3)

    def test_approved_scope_is_immutable_and_history_cannot_be_deleted(self):
        scope = create_scope_version("p1", "data", {"unknowns": ["source"]})
        submit_scope_version(scope["id"])
        approve_scope_version(scope["id"], "owner")
        with connect() as conn:
            with self.assertRaisesRegex(Exception, "immutable"):
                conn.execute("UPDATE sys_project_scope_versions SET snapshot_json='{}' WHERE id=?", (scope["id"],))
            with self.assertRaisesRegex(Exception, "cannot be deleted"):
                conn.execute("DELETE FROM sys_project_scope_versions WHERE id=?", (scope["id"],))

    def test_previous_approved_scope_remains_current_until_replacement_approval(self):
        first = create_scope_version("p1", "business", {"objective": "A"})
        submit_scope_version(first["id"])
        approve_scope_version(first["id"])
        second = create_scope_version("p1", "business", {"objective": "B"})
        self.assertEqual(get_scope_version(first["id"])["status"], "approved")
        submit_scope_version(second["id"])
        self.assertEqual(get_scope_version(first["id"])["status"], "approved")
        approve_scope_version(second["id"])
        self.assertEqual(get_scope_version(first["id"])["status"], "superseded")
        self.assertEqual(get_scope_version(second["id"])["status"], "approved")

    def test_scope_requirement_link_and_validation_metadata(self):
        scope = create_scope_version("p1", "data", {"time_coverage": "unknown"})
        stamp = now_iso()
        with connect() as conn:
            conn.execute(
                """INSERT INTO sys_project_resource_requirements
                (requirement_id,project_id,requirement_name,requirement_type,requirement_json,status,created_at,updated_at,scope_version_id,priority,validation_result_json)
                VALUES('r1','p1','Sales data','dataset','{}','defined',?,?,?,'optional','{}')""",
                (stamp, stamp, scope["id"]),
            )
            row = conn.execute("SELECT scope_version_id,priority,validated_at,validation_result_json FROM sys_project_resource_requirements WHERE requirement_id='r1'").fetchone()
        self.assertEqual(row["scope_version_id"], scope["id"])
        self.assertEqual(row["priority"], "optional")
        self.assertIsNone(row["validated_at"])
        self.assertEqual(row["validation_result_json"], "{}")

    def test_database_rejects_invalid_scope_status_transition(self):
        scope = create_scope_version("p1", "technical", {"platform": "unknown"})
        with connect() as conn:
            with self.assertRaisesRegex(Exception, "Invalid Project Scope status transition"):
                conn.execute("UPDATE sys_project_scope_versions SET status='approved' WHERE id=?", (scope["id"],))

    def test_scope_state_transitions_reject_invalid_actions(self):
        scope = create_scope_version("p1", "technical", {"platform": "unknown"})
        with self.assertRaisesRegex(ValueError, "Only pending-approval"):
            approve_scope_version(scope["id"])
        submit_scope_version(scope["id"])
        returned = request_scope_changes(scope["id"])
        self.assertEqual(returned["status"], "changes_requested")
        resubmitted = submit_scope_version(scope["id"])
        self.assertEqual(resubmitted["status"], "pending_approval")


if __name__ == "__main__":
    unittest.main()
