from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from .. import database
from ..db.bootstrap import initialize_database
from ..services.discovery_service import (
    create_discovery, get_discovery, record_business_decision, get_business_decision_registry,
    select_discovery_resource, record_discovery_assessment, advance_discovery_from_assessment,
)
from ..services.project_initiation_controller import (
    STAGES, ensure_workflow, get_workflow, get_next_action, set_stage_status, infer_and_sync_discovery_progress,
)
from ..context.context_manager import build_discovery_context


class ProjectInitiationControllerV2120Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.patch = patch.object(database, "DB_PATH", Path(self.temp.name) / "test.db")
        self.patch.start()
        initialize_database()

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def test_discovery_creates_persistent_ordered_workflow_once(self):
        discovery = create_discovery("chat-1", "Analyse sales and forecast next month")
        first = ensure_workflow(discovery["discovery_id"])
        second = ensure_workflow(discovery["discovery_id"])
        self.assertEqual(first["workflow_id"], second["workflow_id"])
        self.assertEqual([x["stage_key"] for x in first["stages"]], list(STAGES))
        self.assertEqual(first["current_stage"], "request_understanding")

    def test_controller_returns_deterministic_next_action_and_preserves_governance(self):
        discovery = create_discovery("chat-action", "Create a sales analysis project")
        action = get_next_action(discovery["discovery_id"])
        self.assertEqual(action["current_stage"], "request_understanding")
        self.assertEqual(action["actor"], "main_agent")
        self.assertFalse(action["governance"]["may_authorize_project"])
        self.assertFalse(action["governance"]["may_dispatch_specialists"])

    def test_stage_transition_is_idempotent_and_persists_checkpoint(self):
        discovery = create_discovery("chat-2", "Sales project")
        did = discovery["discovery_id"]
        set_stage_status(did, "request_understanding", "running", input_data={"request": "Sales"})
        completed = set_stage_status(did, "request_understanding", "completed", output_data={"objective": "Drivers"})
        repeated = set_stage_status(did, "request_understanding", "completed", output_data={"objective": "Changed"})
        stage = next(x for x in repeated["stages"] if x["stage_key"] == "request_understanding")
        self.assertEqual(stage["status"], "completed")
        self.assertEqual(stage["output"]["objective"], "Drivers")
        self.assertEqual(completed["current_stage"], "business_context_analysis")

    def test_persisted_discovery_evidence_advances_only_supported_stages(self):
        discovery = create_discovery("chat-3", "Identify sales drivers and forecast next month")
        did = discovery["discovery_id"]
        selected = select_discovery_resource(did, {"resource_id": "r1", "resource_name": "sales.csv"}, "Use sales.csv")
        record_discovery_assessment(did, {"assessment_id": "a1", "resource_id": "r1", "profile": {"row_count": 1200, "column_count": 17}})
        advance_discovery_from_assessment(did, "Identify top three sales drivers and forecast next month")
        latest = get_discovery(did)
        workflow = infer_and_sync_discovery_progress(latest)
        done = {x["stage_key"] for x in workflow["stages"] if x["status"] == "completed"}
        self.assertIn("resource_discovery", done)
        self.assertIn("resource_assessment", done)
        self.assertIn("requirement_analysis", done)
        self.assertNotIn("planning_team_recommendation", done)
        self.assertNotIn("discovery_validation", done)
        self.assertNotIn("proposal_preparation", done)

    def test_planning_stage_requires_persisted_plan_and_team_recommendation(self):
        discovery = create_discovery("chat-plan", "Sales project")
        did = discovery["discovery_id"]
        from ..services.discovery_service import update_discovery
        update_discovery(did, {"requirements": [{"text": "Identify sales drivers"}],
                               "expected_outputs": [{"name": "Forecast"}],
                               "acceptance_criteria": [{"text": "Evaluate forecast"}],
                               "planning": {"workstreams": ["Data profiling", "Modelling"]},
                               "team_recommendation": {"agents": ["data_analyst"]}})
        workflow = infer_and_sync_discovery_progress(get_discovery(did))
        done = {x["stage_key"] for x in workflow["stages"] if x["status"] == "completed"}
        self.assertIn("planning_team_recommendation", done)

    def test_semantic_decision_states_are_preserved(self):
        discovery = create_discovery("chat-4", "Sales project")
        did = discovery["discovery_id"]
        record_business_decision(did, "requirements", ["derive from data"], status="delegated_to_analysis_team", authority="analysis_team")
        record_business_decision(did, "acceptance_criteria", [], status="pending_user_input", authority="user")
        registry = {x["decision_key"]: x for x in get_business_decision_registry(did)}
        self.assertEqual(registry["requirements"]["semantic_status"], "DELEGATED_TO_ANALYSIS_TEAM")
        self.assertEqual(registry["acceptance_criteria"]["semantic_status"], "PENDING_USER_INPUT")

    def test_context_manager_builds_bounded_structured_context(self):
        discovery = create_discovery("chat-5", "Sales project")
        did = discovery["discovery_id"]
        record_business_decision(did, "requirements", "Derive from data", status="delegated_to_analysis_team", authority="analysis_team")
        decisions = get_business_decision_registry(did)
        workflow = get_workflow(did)
        rendered = build_discovery_context(discovery=discovery, decisions=decisions, workflow=workflow, max_chars=2500)
        self.assertLessEqual(len(rendered), 2700)
        self.assertIn("DELEGATED_TO_ANALYSIS_TEAM", rendered)
        self.assertIn("Proposal approval remains a separate governance gate", rendered)

    def test_minimal_recovery_prompt_keeps_all_six_prompt_layers_and_request(self):
        from ..prompts.prompt_manager import assemble_minimal_recovery_prompt
        prompt = assemble_minimal_recovery_prompt(
            current_instruction="Build a sales forecast project",
            session_context={"conversation_id": "chat-6", "work_mode": "project"},
            discovery_context="Decision: requirements delegated to analysis team",
        )
        for layer in ("P1 — System Core", "P2 — Main Agent Role", "P3 — Approved Global Rules",
                      "P4 — Project Instructions", "P5 — Bounded Recovery Context", "P6 — Current User Request"):
            self.assertIn(layer, prompt)
        self.assertIn("Build a sales forecast project", prompt)
        self.assertIn("requirements delegated", prompt)


if __name__ == "__main__":
    unittest.main()
