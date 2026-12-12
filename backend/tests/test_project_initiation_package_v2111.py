from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from .. import database
from ..database import connect
from ..db.bootstrap import initialize_database
from ..proposal_api import LifecycleComment, ProposalDecision, formally_approve_proposal, decide_proposal
from ..proposal_api import ProposalCreate, create_proposal
from ..main import _initiation_package_tool_schemas
from ..services.project_initiation_service import (
    create_or_update_initiation_package,
    get_active_project_baseline,
    get_initiation_package,
    submit_initiation_package, validate_and_mark_initiation_package_ready,
)


def _package(readiness_status: str = "ready") -> dict:
    return {
        "summary": "Sales trend analysis and next-month revenue forecast",
        "requirements_traceability": {"source_request_summary": "Analyse sales drivers and forecast next-month sales.", "requirements": [{"requirement": "Forecast next-month revenue", "covered_by": ["Forecast report"]}]},
        "scope": {
            "business": {"objectives": ["Forecast next-month revenue"], "out_of_scope": ["Real-time processing"]},
            "data": {"sources": ["Historical sales"], "fields": ["date", "revenue", "cost"], "time_coverage": "As available in the registered dataset"},
            "technical": {"stack": ["Python", "SQL"], "runtime": "Existing approved runtime"},
        },
        "readiness": {"status": readiness_status, "items": [
            {"dimension": "business", "status": "ready", "evidence_refs": [{"type": "execution_evidence", "id": "test-business-evidence"}]},
            {"dimension": "data", "status": "ready", "evidence": "Dataset inspected", "evidence_refs": [{"type": "resource", "id": "test-dataset-resource"}]},
            {"dimension": "technical", "status": "ready", "evidence_refs": [{"type": "execution_evidence", "id": "test-technical-evidence"}]},
        ], "blocking_items": []},
        "project_plan": {"tasks": [{"name": "Data analysis"}, {"name": "Forecasting"}], "dependencies": [], "milestones": ["Model validation"]},
        "resource_analysis": {"required_agents": ["data_analyst", "qa_agent"], "required_tools": ["python"]},
        "team_plan": {"members": [{"agent_id": "data_analyst", "role": "Data Analyst"}], "assignments": [{"task": "Data analysis", "agent_id": "data_analyst"}]},
        "deliverables": ["Forecast report"],
        "risks": [{"risk": "Insufficient history", "mitigation": "Document limitation"}],
        "acceptance_criteria": ["Forecast metrics documented"],
    }


def _seed_dataset_resource():
    with connect() as conn:
        conn.execute("INSERT OR REPLACE INTO sys_resources(resource_id,resource_name,resource_type,source_type,source_location,file_format,mime_type,file_size,content_hash,access_status,inspection_status,schema_json,row_count,metadata_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     ("test-dataset-resource", "sales.csv", "dataset", "local_file", "tests/sales.csv", "csv", "text/csv", 100, "test-hash", "available", "inspected", json.dumps([{"name":"date","type":"date"},{"name":"revenue","type":"number"}]), 10, "{}", "2026-12-01T00:00:00Z", "2026-12-01T00:00:00Z"))
        for evidence_id in ("test-business-evidence", "test-technical-evidence"):
            conn.execute("INSERT OR REPLACE INTO sys_execution_evidence(evidence_id,chat_id,action,object_type,object_id,status,result_json,created_at) VALUES(?,?,?,?,?,?,?,?)",
                         (evidence_id, "test-chat", "readiness.check", "readiness", evidence_id, "succeeded", json.dumps({"verified": True}), "2026-12-01T00:00:00Z"))


class ProjectInitiationPackageV2111Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_patch = patch.object(database, "DB_PATH", Path(self.temp.name) / "test.db")
        self.db_patch.start()
        initialize_database()
        _seed_dataset_resource()
        self.proposal = create_proposal(ProposalCreate(title="Sales Forecast", objective="Forecast revenue"))

    def tearDown(self):
        self.db_patch.stop()
        self.temp.cleanup()

    def test_main_agent_receives_package_save_and_submit_tools(self):
        names = {item["function"]["name"] for item in _initiation_package_tool_schemas()}
        self.assertEqual(names, {"save_project_initiation_package", "validate_project_initiation_package", "submit_project_initiation_package"})
        schemas = {item["function"]["name"]: item["function"]["parameters"] for item in _initiation_package_tool_schemas()}
        self.assertIn("proposal_id", schemas["save_project_initiation_package"]["required"])
        self.assertIn("proposal_id", schemas["submit_project_initiation_package"]["required"])

    def test_package_requires_all_three_scopes_and_readiness(self):
        invalid = _package()
        del invalid["scope"]["technical"]
        saved_invalid = create_or_update_initiation_package(self.proposal["id"], invalid)
        self.assertEqual(saved_invalid["status"], "draft")
        with self.assertRaisesRegex(ValueError, "Missing scope components"):
            validate_and_mark_initiation_package_ready(self.proposal["id"])
        create_or_update_initiation_package(self.proposal["id"], _package("unknown"))
        with self.assertRaisesRegex(ValueError, "readiness must be ready"):
            validate_and_mark_initiation_package_ready(self.proposal["id"])

    def test_partially_ready_package_requires_resolution_plans_for_open_dimensions(self):
        package = _package("partially_ready")
        package["readiness"]["items"][0] = {"dimension": "business", "status": "partially_ready", "resolution_plan": "Confirm final KPI definitions with the Product Owner."}
        package["readiness"]["items"][2] = {"dimension": "technical", "status": "unknown", "resolution_plan": "Confirm the deployment environment during execution planning."}
        create_or_update_initiation_package(self.proposal["id"], package)
        ready = validate_and_mark_initiation_package_ready(self.proposal["id"])
        self.assertEqual(ready["status"], "ready_for_approval")
        self.assertEqual(ready["validation"]["readiness_status"], "partially_ready")

    def test_readiness_text_without_registry_evidence_cannot_be_marked_ready(self):
        package = _package()
        package["readiness"]["items"][0].pop("evidence_refs")
        saved = create_or_update_initiation_package(self.proposal["id"], package)
        self.assertEqual(saved["status"], "draft")
        with self.assertRaisesRegex(ValueError, "no verifiable evidence_refs"):
            validate_and_mark_initiation_package_ready(self.proposal["id"])

    def test_missing_or_uninspected_resource_cannot_support_data_readiness(self):
        package = _package()
        package["readiness"]["items"][1]["evidence_refs"][0]["id"] = "missing-resource"
        create_or_update_initiation_package(self.proposal["id"], package)
        with self.assertRaisesRegex(ValueError, "does not exist in the Resource Registry"):
            validate_and_mark_initiation_package_ready(self.proposal["id"])

    def test_single_package_submission_creates_one_approval_request(self):
        saved = create_or_update_initiation_package(self.proposal["id"], _package())
        self.assertEqual(saved["status"], "draft")
        ready = validate_and_mark_initiation_package_ready(self.proposal["id"])
        self.assertEqual(ready["status"], "ready_for_approval")
        submitted = submit_initiation_package(self.proposal["id"])
        self.assertEqual(submitted["status"], "pending_approval")
        self.assertTrue(submitted["approval_request_id"])
        with connect() as conn:
            rows = conn.execute("SELECT * FROM sys_approval_requests WHERE subject_id=?", (self.proposal["id"],)).fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual(json.loads(rows[0]["request_payload_json"])["approval_type"], "project_initiation")

    def test_one_approval_creates_project_baseline_and_three_approved_scopes(self):
        create_or_update_initiation_package(self.proposal["id"], _package())
        validate_and_mark_initiation_package_ready(self.proposal["id"])
        submitted = submit_initiation_package(self.proposal["id"])
        result = formally_approve_proposal(self.proposal["id"], LifecycleComment(comment="Approved complete package"))
        project_id = result["project"]["id"]
        baseline = get_active_project_baseline(project_id)
        self.assertIsNotNone(baseline)
        self.assertEqual(baseline["baseline"]["package_id"], submitted["id"])
        self.assertEqual(baseline["baseline"]["requirements_traceability"]["source_request_summary"], _package()["requirements_traceability"]["source_request_summary"])
        self.assertIn("requirements_traceability", {item["object_key"] for item in baseline["items"] if item["object_type"] == "plan"})
        self.assertEqual({item["object_key"] for item in baseline["items"] if item["object_type"] == "scope"}, {"business", "data", "technical"})
        with connect() as conn:
            scopes = conn.execute("SELECT scope_type,status FROM sys_project_scope_versions WHERE project_id=?", (project_id,)).fetchall()
            self.assertEqual({(r["scope_type"], r["status"]) for r in scopes}, {("business", "approved"), ("data", "approved"), ("technical", "approved")})
            package = conn.execute("SELECT status FROM sys_project_initiation_packages WHERE id=?", (submitted["id"],)).fetchone()
            approval = conn.execute("SELECT status FROM sys_approval_requests WHERE id=?", (submitted["approval_request_id"],)).fetchone()
            team_plan = conn.execute("SELECT status,project_id FROM sys_team_plans WHERE proposal_id=?", (self.proposal["id"],)).fetchone()
        self.assertEqual(package["status"], "approved")
        self.assertEqual(approval["status"], "approved")
        self.assertEqual(team_plan["status"], "owner_approved")
        self.assertEqual(team_plan["project_id"], project_id)
        with connect() as conn:
            with self.assertRaisesRegex(Exception, "Project Baselines are immutable"):
                conn.execute("UPDATE sys_project_baselines SET baseline_json='{}' WHERE id=?", (baseline["id"],))

    def test_single_decision_endpoint_approves_package_and_creates_baseline(self):
        create_or_update_initiation_package(self.proposal["id"], _package())
        validate_and_mark_initiation_package_ready(self.proposal["id"])
        submit_initiation_package(self.proposal["id"])
        result = decide_proposal(self.proposal["id"], ProposalDecision(action="approve", comment="One package approval"))
        project_id = result["project"]["id"]
        self.assertIsNotNone(get_active_project_baseline(project_id))
        with connect() as conn:
            approvals = conn.execute("SELECT COUNT(*) FROM sys_approval_requests WHERE subject_id=?", (self.proposal["id"],)).fetchone()[0]
        self.assertEqual(approvals, 1)

    def test_pending_package_cannot_be_edited(self):
        create_or_update_initiation_package(self.proposal["id"], _package())
        validate_and_mark_initiation_package_ready(self.proposal["id"])
        submit_initiation_package(self.proposal["id"])
        with self.assertRaisesRegex(ValueError, "pending Product Owner approval"):
            create_or_update_initiation_package(self.proposal["id"], _package())

    def test_initiation_package_is_optional_for_proposal_formal_approval(self):
        create_or_update_initiation_package(self.proposal["id"], _package())
        result = formally_approve_proposal(self.proposal["id"], LifecycleComment(comment="Approve Proposal without package submission"))
        self.assertTrue(result["project"]["id"])
        self.assertIsNone(result["initiation_package_id"])
        self.assertIsNone(result["baseline"])
        self.assertFalse(result["execution_authorized"])

    def test_request_changes_allows_package_revision_and_resubmission(self):
        saved = create_or_update_initiation_package(self.proposal["id"], _package())
        validate_and_mark_initiation_package_ready(self.proposal["id"])
        submitted = submit_initiation_package(self.proposal["id"])
        from ..proposal_api import ProposalDecision, decide_proposal
        decision = decide_proposal(self.proposal["id"], ProposalDecision(action="request_changes", comment="Clarify data coverage"))
        self.assertEqual(decision["status"], "changes_requested")
        revised = _package()
        revised["scope"]["data"]["time_coverage"] = "2024-2026"
        revised_package = create_or_update_initiation_package(self.proposal["id"], revised)
        validate_and_mark_initiation_package_ready(self.proposal["id"])
        self.assertNotEqual(revised_package["id"], saved["id"])
        self.assertEqual(revised_package["version"], saved["version"] + 1)
        self.assertEqual(get_initiation_package(self.proposal["id"], saved["id"])["status"], "changes_requested")
        resubmitted = submit_initiation_package(self.proposal["id"])
        self.assertEqual(resubmitted["status"], "pending_approval")
        self.assertNotEqual(resubmitted["approval_request_id"], submitted["approval_request_id"])


if __name__ == "__main__":
    unittest.main()


def test_initiation_package_chat_confirmation_is_derived_from_persisted_package():
    from ..main import _initiation_package_confirmation_payload, _initiation_package_snapshot_hash
    from ..proposal_api import get_proposal
    temp = tempfile.TemporaryDirectory()
    db_patch = patch.object(database, "DB_PATH", Path(temp.name) / "test.db")
    db_patch.start()
    try:
        initialize_database()
        _seed_dataset_resource()
        proposal = create_proposal(ProposalCreate(title="Chat-first test", objective="Test chat initiation"))
        create_or_update_initiation_package(proposal["id"], _package())
        validate_and_mark_initiation_package_ready(proposal["id"])
        saved_proposal = get_proposal(proposal["id"])
        card = _initiation_package_confirmation_payload(saved_proposal)
        assert card["kind"] == "initiation_package_confirmation"
        assert card["scope"].keys() == {"business", "data", "technical"}
        assert card["snapshot_hash"] == _initiation_package_snapshot_hash(saved_proposal["initiation_package"])
        assert card["status"] == "ready_for_approval"
    finally:
        db_patch.stop()
        temp.cleanup()


def test_chat_action_card_can_submit_and_approve_package_once():
    import asyncio
    from unittest.mock import patch
    from .. import main as main_module
    from ..main import ChatActionRequest, _initiation_package_confirmation_payload, execute_chat_action
    from ..proposal_api import get_proposal

    temp = tempfile.TemporaryDirectory()
    db_patch = patch.object(database, "DB_PATH", Path(temp.name) / "chat-action.db")
    db_patch.start()
    try:
        initialize_database()
        _seed_dataset_resource()
        proposal = create_proposal(ProposalCreate(title="Chat approval test", objective="Test chat actions"))
        create_or_update_initiation_package(proposal["id"], _package())
        chat = {"id": "chat-test", "messages": [{"role": "assistant", "content": f"Proposal ID: {proposal['id']}"}]}
        chats = [chat]
        with patch.object(main_module, "_get_chat", return_value=(chats, chat)), \
             patch.object(main_module, "_active_discussion_proposal_id", return_value=proposal["id"]), \
             patch.object(main_module, "_write_chats"):
            draft = get_proposal(proposal["id"])
            draft_card = _initiation_package_confirmation_payload(draft)
            validated_response = asyncio.run(execute_chat_action("chat-test", ChatActionRequest(
                action="initiation.validate", proposal_id=proposal["id"], snapshot_hash=draft_card["snapshot_hash"]
            )))
            assert validated_response["result"]["package"]["status"] == "ready_for_approval"
            ready = get_proposal(proposal["id"])
            ready_card = _initiation_package_confirmation_payload(ready)
            submitted_response = asyncio.run(execute_chat_action("chat-test", ChatActionRequest(
                action="initiation.submit", proposal_id=proposal["id"], snapshot_hash=ready_card["snapshot_hash"]
            )))
            assert submitted_response["result"]["package"]["status"] == "pending_approval"
            pending = get_proposal(proposal["id"])
            pending_card = _initiation_package_confirmation_payload(pending)
            change_response = asyncio.run(execute_chat_action("chat-test", ChatActionRequest(
                action="initiation.request_changes", proposal_id=proposal["id"],
                snapshot_hash=pending_card["snapshot_hash"], comment="Clarify data coverage"
            )))
            assert change_response["result"]["success"] is True
            revised_package = _package()
            revised_package["scope"]["data"]["time_coverage"] = "2024-2026"
            create_or_update_initiation_package(proposal["id"], revised_package)
            validate_and_mark_initiation_package_ready(proposal["id"])
            revised = get_proposal(proposal["id"])
            revised_card = _initiation_package_confirmation_payload(revised)
            resubmitted_response = asyncio.run(execute_chat_action("chat-test", ChatActionRequest(
                action="initiation.submit", proposal_id=proposal["id"], snapshot_hash=revised_card["snapshot_hash"]
            )))
            assert resubmitted_response["result"]["package"]["version"] == 2
            pending = get_proposal(proposal["id"])
            pending_card = _initiation_package_confirmation_payload(pending)
            approved_response = asyncio.run(execute_chat_action("chat-test", ChatActionRequest(
                action="initiation.approve", proposal_id=proposal["id"], snapshot_hash=pending_card["snapshot_hash"]
            )))
            assert approved_response["result"]["project"]["id"]
            assert approved_response["chat"]["project_id"] == approved_response["result"]["project"]["id"]
    finally:
        db_patch.stop()
        temp.cleanup()


def test_chat_action_validation_returns_validated_package_result():
    import asyncio
    from unittest.mock import patch
    from .. import main as main_module
    from ..main import ChatActionRequest, _initiation_package_confirmation_payload, execute_chat_action
    from ..proposal_api import get_proposal

    temp = tempfile.TemporaryDirectory()
    db_patch = patch.object(database, "DB_PATH", Path(temp.name) / "chat-action-validation.db")
    db_patch.start()
    try:
        initialize_database()
        _seed_dataset_resource()
        proposal = create_proposal(ProposalCreate(title="Validation result contract", objective="Test validation response"))
        create_or_update_initiation_package(proposal["id"], _package())
        chat = {"id": "chat-validation", "messages": [{"role": "assistant", "content": f"Proposal ID: {proposal['id']}"}]}
        with patch.object(main_module, "_get_chat", return_value=([chat], chat)), \
             patch.object(main_module, "_active_discussion_proposal_id", return_value=proposal["id"]), \
             patch.object(main_module, "_write_chats"):
            card = _initiation_package_confirmation_payload(get_proposal(proposal["id"]))
            response = asyncio.run(execute_chat_action("chat-validation", ChatActionRequest(
                action="initiation.validate", proposal_id=proposal["id"], snapshot_hash=card["snapshot_hash"]
            )))
            assert response["result"]["package"]["status"] == "ready_for_approval"
    finally:
        db_patch.stop()
        temp.cleanup()
