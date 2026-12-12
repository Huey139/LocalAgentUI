from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from .. import database
from ..db.bootstrap import initialize_database
from ..services.discovery_service import (
    create_discovery, get_business_decision_registry, record_business_decision,
    select_discovery_resource, record_discovery_assessment,
    advance_discovery_from_assessment, validate_discovery_ready_for_initiation,
    record_discovery_confirmation, mark_discovery_ready_for_initiation, link_discovery_to_proposal,
)
from ..proposal_api import ProposalCreate, create_proposal
from ..services.discovery_tools import _update_discovery_draft
from ..intent_router import classify_conversation_intent, resolve_project_workflow_flags
from ..core.ollama_native import _strip_embedded_thinking


class DecisionRegistryV2114Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.patch = patch.object(database, "DB_PATH", Path(self.temp.name) / "test.db")
        self.patch.start()
        initialize_database()

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def test_decision_registry_preserves_user_confirmed_decision(self):
        discovery = create_discovery("chat-1", "Sales analysis project")
        did = discovery["discovery_id"]
        record_business_decision(did, "business_objective", "Find top three sales drivers", status="confirmed", authority="user", evidence_text="Confirmed")
        record_business_decision(did, "business_objective", "Changed by a later model draft", status="proposed", authority="main_agent")
        decisions = get_business_decision_registry(did)
        objective = next(x for x in decisions if x["decision_key"] == "business_objective")
        self.assertEqual(objective["decision_status"], "confirmed")
        self.assertEqual(objective["decision_value"], "Find top three sales drivers")

    def test_discovery_progression_records_delegated_work_and_confirms_baseline(self):
        discovery = create_discovery("chat-2", "Identify sales drivers and forecast next month")
        did = discovery["discovery_id"]
        select_discovery_resource(did, {"resource_id": "resource-1", "resource_name": "sales.csv"}, "Use sales.csv")
        record_discovery_assessment(did, {
            "assessment_id": "assessment-1", "resource_id": "resource-1",
            "profile": {"row_count": 1200, "column_count": 17},
        })
        result = advance_discovery_from_assessment(did, "Confirm the project baseline", baseline_confirmation_text="Confirmed")
        self.assertTrue(result["advanced"])
        registry = {x["decision_key"]: x for x in get_business_decision_registry(did)}
        self.assertEqual(registry["requirements"]["decision_status"], "delegated")
        self.assertEqual(registry["acceptance_criteria"]["decision_status"], "delegated")
        self.assertEqual(registry["business_objective"]["decision_status"], "confirmed")
        self.assertEqual(registry["data_source"]["decision_status"], "confirmed")
        self.assertTrue(validate_discovery_ready_for_initiation(did)["ready"])

    def test_owner_confirmation_can_create_backend_linked_proposal_without_user_supplied_id(self):
        discovery = create_discovery("chat-approval", "Identify top three sales drivers and forecast next month")
        did = discovery["discovery_id"]
        select_discovery_resource(did, {"resource_id": "resource-2", "resource_name": "sales.csv"}, "Use sales.csv")
        record_discovery_assessment(did, {"assessment_id": "assessment-2", "resource_id": "resource-2", "profile": {"row_count": 1200, "column_count": 17}})
        record_discovery_confirmation(did, "discovery_baseline", "确认立项")
        advance_discovery_from_assessment(did, "确认立项", baseline_confirmation_text="确认立项")
        self.assertTrue(validate_discovery_ready_for_initiation(did)["ready"])
        ready = mark_discovery_ready_for_initiation(did)
        proposal = create_proposal(ProposalCreate(
            title=ready["title"], objective=ready["business_objective"],
            scope={"requirements": ready["requirements"], "acceptance_criteria": ready["acceptance_criteria"]},
            deliverables=ready["expected_outputs"], discovery_id=did,
        ))
        linked = link_discovery_to_proposal(did, proposal["id"])
        self.assertEqual(linked["status"], "converted_to_proposal")
        self.assertEqual(linked["linked_proposal_id"], proposal["id"])
        self.assertEqual(proposal["status"], "discussion")

    def test_discovery_tool_accepts_legacy_data_source_decision_without_selecting_resource(self):
        discovery = create_discovery("chat-3", "Sales project")
        did = discovery["discovery_id"]
        result = _update_discovery_draft(did, {
            "requirements": ["Identify sales drivers"],
            "expected_outputs": ["Next-month revenue forecast"],
            "acceptance_criteria": ["Compare against naive baseline"],
            "data_source_decision": {"status": "needs_access", "rationale": "Access required"},
        })
        self.assertEqual(result["data_sources"][0]["selection_status"], "needs_access")
        self.assertEqual(result["requirements"][0]["text"], "Identify sales drivers")
        self.assertFalse(any(x.get("selection_status") == "selected" for x in result["data_sources"]))

    def test_confirmation_language_routes_to_initiation_and_existing_proposal(self):
        route = classify_conversation_intent("确认立项", active_discovery=True)
        self.assertEqual(route.intent, "project_initiation")
        discovery_mode, proposal_mode = resolve_project_workflow_flags(
            route, active_discovery_status="converted_to_proposal", active_proposal_id="proposal-1"
        )
        self.assertFalse(discovery_mode)
        self.assertTrue(proposal_mode)

    def test_embedded_qwen_thinking_is_removed_from_content(self):
        self.assertEqual(_strip_embedded_thinking("private reasoning ...</think>Final answer"), "Final answer")
        self.assertEqual(_strip_embedded_thinking("<think>private</think>Visible"), "Visible")
        self.assertEqual(_strip_embedded_thinking("Visible answer"), "Visible answer")


if __name__ == "__main__":
    unittest.main()
