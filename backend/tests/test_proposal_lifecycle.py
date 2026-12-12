from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from fastapi import HTTPException

from .. import database, project_prompts, team_orchestration_api
from ..database import connect, initialize_database
from .. import proposal_api
from ..main import _active_discussion_proposal_id, _is_explicit_natural_formal_approval
from ..services.project_initiation_service import create_or_update_initiation_package, validate_and_mark_initiation_package_ready, submit_initiation_package
from ..proposal_api import (
    LifecycleComment,
    ProposalCreate,
    ProposalUpdate,
    create_proposal,
    formally_approve_proposal,
    update_proposal,
)


class ProposalLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        root = Path(self.temp_dir.name)
        self.original_db_path = database.DB_PATH
        self.original_prompt_root = project_prompts.PROMPT_ROOT
        self.original_plans_path = team_orchestration_api.PLANS
        self.original_proposal_plans_path = proposal_api.PLANS
        database.DB_PATH = root / "test.db"
        project_prompts.PROMPT_ROOT = root / "project_prompts"
        team_orchestration_api.PLANS = root / "project_team_plans.json"
        proposal_api.PLANS = root / "project_team_plans.json"
        initialize_database()

    def tearDown(self):
        database.DB_PATH = self.original_db_path
        project_prompts.PROMPT_ROOT = self.original_prompt_root
        team_orchestration_api.PLANS = self.original_plans_path
        proposal_api.PLANS = self.original_proposal_plans_path
        self.temp_dir.cleanup()

    def _proposal(self):
        return create_proposal(ProposalCreate(
            title="Lifecycle Test Project",
            objective="Verify proposal to formal project creation.",
            scope={"in_scope": ["proposal discussion", "team planning"]},
            deliverables=["Approved project record"],
            tasks=[{"name": "This remains proposal-only until the next release"}],
        ))

    def _attach_valid_team_plan(self, proposal_id: str):
        with connect() as conn:
            row = conn.execute(
                "SELECT agent_allocations_json FROM sys_project_proposals WHERE id=?",
                (proposal_id,),
            ).fetchone()
            allocations = json.loads(row["agent_allocations_json"] or "{}")
            if not isinstance(allocations, dict):
                allocations = {"legacy_allocations": allocations}
            allocations["team_plan"] = {
                "status": "draft",
                "workstreams": [{"name": "Quality Assurance"}],
                "proposed_team": [{"agent_id": "qa_agent", "status": "ready"}],
                "capability_gaps": [],
            }
            conn.execute(
                "UPDATE sys_project_proposals SET agent_allocations_json=? WHERE id=?",
                (json.dumps(allocations), proposal_id),
            )


    def _submit_valid_initiation_package(self, proposal_id: str):
        stamp = "2026-12-01T00:00:00Z"
        with connect() as conn:
            conn.execute("INSERT OR REPLACE INTO sys_resources(resource_id,resource_name,resource_type,source_type,source_location,file_format,mime_type,file_size,content_hash,access_status,inspection_status,schema_json,row_count,metadata_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         ("lifecycle-test-dataset", "sales.csv", "dataset", "local_file", "tests/sales.csv", "csv", "text/csv", 100, "lifecycle-test-hash", "available", "inspected", json.dumps([{"name":"date"},{"name":"revenue"}]), 10, "{}", stamp, stamp))
            for evidence_id in ("lifecycle-business-evidence", "lifecycle-technical-evidence"):
                conn.execute("INSERT OR REPLACE INTO sys_execution_evidence(evidence_id,chat_id,action,object_type,object_id,status,result_json,created_at) VALUES(?,?,?,?,?,?,?,?)",
                             (evidence_id, "lifecycle-chat", "readiness.check", "readiness", evidence_id, "succeeded", json.dumps({"verified": True}), stamp))
        package = {
            "requirements_traceability": {"source_request_summary": "Verify the requested project outcome.", "requirements": [{"requirement": "Produce an approved project baseline", "covered_by": ["Approved project baseline"]}]},
            "scope": {"business": {"objectives": ["Produce an approved project baseline"], "out_of_scope": ["Execution before authorisation"]}, "data": {"sources": ["sales.csv"], "fields": ["date", "revenue"], "time_coverage": "Available source coverage"}, "technical": {"stack": ["Python"]}},
            "readiness": {"status": "ready", "items": [
                {"dimension": "business", "status": "ready", "evidence_refs": [{"type": "execution_evidence", "id": "lifecycle-business-evidence"}]},
                {"dimension": "data", "status": "ready", "evidence_refs": [{"type": "resource", "id": "lifecycle-test-dataset"}]},
                {"dimension": "technical", "status": "ready", "evidence_refs": [{"type": "execution_evidence", "id": "lifecycle-technical-evidence"}]},
            ], "blocking_items": []},
            "project_plan": {"tasks": [], "milestones": []}, "resource_analysis": {}, "team_plan": {},
            "deliverables": ["Approved project baseline"], "risks": [], "acceptance_criteria": ["Baseline persisted"]
        }
        create_or_update_initiation_package(proposal_id, package)
        validate_and_mark_initiation_package_ready(proposal_id)
        submit_initiation_package(proposal_id)

    def test_natural_language_formal_approval_requires_affirmative_instruction(self):
        self.assertTrue(_is_explicit_natural_formal_approval("确认正式立项"))
        self.assertTrue(_is_explicit_natural_formal_approval("请批准立项"))
        self.assertTrue(_is_explicit_natural_formal_approval("Formally approve the project"))
        self.assertFalse(_is_explicit_natural_formal_approval("怎么正式立项？"))
        self.assertFalse(_is_explicit_natural_formal_approval("先不要正式立项"))
        self.assertFalse(_is_explicit_natural_formal_approval("我不确定是否正式立项"))
        self.assertFalse(_is_explicit_natural_formal_approval("Submit the proposal for approval"))
        self.assertFalse(_is_explicit_natural_formal_approval("正式立项需要多少预算？"))

    def test_saved_discussion_proposal_is_detected_in_followup_chat(self):
        proposal = self._proposal()
        chat = {"messages": [{"role": "assistant", "content": f"## Proposal\n\n**Proposal ID:** {proposal['id']}\n"}]}
        self.assertEqual(_active_discussion_proposal_id(chat), proposal["id"])

    def test_past_project_dates_are_rejected_unless_marked_historical(self):
        with self.assertRaises(HTTPException) as invalid:
            create_proposal(ProposalCreate(title="Past dates", objective="Check dates", timeline={"start_date": "2024-01-01", "end_date": "2024-03-31"}))
        self.assertEqual(invalid.exception.status_code, 400)
        historical = create_proposal(ProposalCreate(title="Historical project", objective="Check dates", timeline={"start_date": "2024-01-01", "end_date": "2024-03-31", "historical_project": True}))
        self.assertEqual(historical["timeline"]["historical_project"], True)

    def test_proposal_is_saved_as_discussion_draft_and_can_be_revised(self):
        proposal = self._proposal()
        self.assertEqual(proposal["status"], "discussion")
        self.assertIsNotNone(proposal["id"])
        revised = update_proposal(
            proposal["id"], ProposalUpdate(objective="Revised objective."),
        )
        self.assertEqual(revised["objective"], "Revised objective.")
        self.assertEqual(revised["status"], "discussion")

    def test_proposal_only_formal_approval_is_allowed_without_initiation_package(self):
        proposal = self._proposal()
        result = formally_approve_proposal(proposal["id"], LifecycleComment(comment="Explicit Product Owner approval"))
        self.assertTrue(result["project"]["id"])
        self.assertIsNone(result["initiation_package_id"])
        self.assertIsNone(result["baseline"])
        self.assertFalse(result["execution_authorized"])
        with connect() as conn:
            stored = conn.execute("SELECT status,project_id FROM sys_project_proposals WHERE id=?", (proposal["id"],)).fetchone()
            lifecycle = conn.execute("SELECT lifecycle_status FROM sys_project_lifecycle WHERE proposal_id=?", (proposal["id"],)).fetchone()
        self.assertEqual(stored["status"], "approved")
        self.assertEqual(stored["project_id"], result["project"]["id"])
        self.assertEqual(lifecycle["lifecycle_status"], "formal_project_approved")

    def test_existing_team_plan_is_linked_but_not_implicitly_approved_on_formal_creation(self):
        proposal = self._proposal()
        self._attach_valid_team_plan(proposal["id"])
        self._submit_valid_initiation_package(proposal["id"])
        result = formally_approve_proposal(proposal["id"], LifecycleComment(comment="Project only approval"))
        project_id = result["project"]["id"]
        with connect() as conn:
            plan_rows = conn.execute("SELECT project_id, status FROM sys_team_plans WHERE proposal_id=?", (proposal["id"],)).fetchall()
            self.assertTrue(any(row["project_id"] == project_id and row["status"] == "owner_approved" for row in plan_rows))
            self.assertTrue(any(row["status"] == "superseded" for row in plan_rows))

    def test_formal_creation_is_idempotent_and_locks_proposal(self):
        proposal = self._proposal()
        self._submit_valid_initiation_package(proposal["id"])
        first = formally_approve_proposal(proposal["id"], LifecycleComment())
        second = formally_approve_proposal(proposal["id"], LifecycleComment())
        self.assertEqual(first["project"]["id"], second["project"]["id"])
        with self.assertRaises(HTTPException) as locked:
            update_proposal(proposal["id"], ProposalUpdate(objective="Must not change"))
        self.assertEqual(locked.exception.status_code, 409)

    def test_team_plan_can_be_approved_after_formal_project_creation(self):
        proposal = self._proposal()
        self._attach_valid_team_plan(proposal["id"])
        self._submit_valid_initiation_package(proposal["id"])
        result = formally_approve_proposal(proposal["id"], LifecycleComment(comment="Approve project independently"))
        approved = team_orchestration_api.approve_proposal_team_plan(proposal["id"])
        self.assertEqual(approved["status"], "owner_approved")
        self.assertEqual(approved["project_id"], result["project"]["id"])
        project_plan = team_orchestration_api.get_team_plan(result["project"]["id"])
        self.assertEqual(project_plan["status"], "owner_approved")

    def test_proposal_revision_invalidates_previous_team_plan(self):
        proposal = self._proposal()
        self._attach_valid_team_plan(proposal["id"])
        update_proposal(proposal["id"], ProposalUpdate(objective="Changed after team planning."))
        self._submit_valid_initiation_package(proposal["id"])
        with connect() as conn:
            allocations = json.loads(conn.execute(
                "SELECT agent_allocations_json FROM sys_project_proposals WHERE id=?",
                (proposal["id"],),
            ).fetchone()[0])
        self.assertEqual(allocations["team_plan"]["status"], "stale")
        result = formally_approve_proposal(proposal["id"], LifecycleComment(comment="Project approval is independent of stale staffing plan"))
        self.assertTrue(result["project"]["id"])
        self.assertEqual(result["team_plan_status"], "owner_approved")


if __name__ == "__main__":
    unittest.main()
