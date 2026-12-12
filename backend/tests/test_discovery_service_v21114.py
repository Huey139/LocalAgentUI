from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from .. import database
from ..db.bootstrap import initialize_database
from ..services.discovery_service import (
    create_discovery, get_discovery, update_discovery,
    record_discovery_confirmation, validate_discovery_ready_for_initiation,
    mark_discovery_ready_for_initiation, link_discovery_to_proposal,
    search_open_discoveries, attach_discovery_to_chat,
)
from ..proposal_api import ProposalCreate, create_proposal


class DiscoveryServiceV21114Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.patch = patch.object(database, "DB_PATH", self.root / "test.db")
        self.patch.start()
        initialize_database()

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def _complete_discovery(self):
        item = create_discovery("chat-1", "Build a sales analysis and forecast project")
        did = item["discovery_id"]
        update_discovery(did, {
            "business_objective": "Understand sales drivers and forecast next month",
            "requirements": [{"text": "Identify sales drivers"}],
            "expected_outputs": [{"name": "Sales driver report"}],
            "data_sources": [{"selection_status": "not_available", "note": "Data source to be acquired"}],
            "feasibility": {"status": "conditional", "reason": "Data acquisition required"},
            "acceptance_criteria": [{"text": "Forecast evaluation report delivered"}],
        })
        record_discovery_confirmation(did, "discovery_baseline", "I confirm the discovery baseline.")
        return did

    def test_create_discovery_persists_original_request_and_workflow(self):
        item = create_discovery("chat-1", "I want a sales forecasting project")
        self.assertEqual(item["original_request"], "I want a sales forecasting project")
        self.assertEqual(item["status"], "open")
        self.assertIsNotNone(item["discovery_id"])

    def test_ready_gate_requires_objective_requirements_outputs_feasibility_and_confirmation(self):
        item = create_discovery("chat-1", "Sales project")
        result = validate_discovery_ready_for_initiation(item["discovery_id"])
        self.assertFalse(result["ready"])
        self.assertIn("business_objective", result["missing"])

    def test_ready_status_can_only_be_set_through_gate(self):
        item = create_discovery("chat-1", "Sales project")
        with self.assertRaises(ValueError):
            update_discovery(item["discovery_id"], {"status": "ready_for_initiation"})

    def test_model_draft_update_cannot_forge_assessment_or_resource_selection(self):
        item = create_discovery("chat-1", "Sales project")
        with self.assertRaises(ValueError):
            update_discovery(item["discovery_id"], {"assessments": [{"assessment_id": "fake"}]})
        with self.assertRaises(ValueError):
            update_discovery(item["discovery_id"], {"data_sources": [{"resource_id": "fake", "selection_status": "selected"}]})

    def test_completed_discovery_can_be_marked_ready(self):
        did = self._complete_discovery()
        result = validate_discovery_ready_for_initiation(did)
        self.assertTrue(result["ready"])
        ready = mark_discovery_ready_for_initiation(did)
        self.assertEqual(ready["status"], "ready_for_initiation")

    def test_discovery_can_be_found_and_explicitly_resumed_in_another_chat(self):
        item = create_discovery("chat-origin", "I want a Sales Forecasting project")
        found = search_open_discoveries("Sales Forecasting")
        self.assertEqual(found[0]["discovery_id"], item["discovery_id"])
        with self.assertRaises(ValueError):
            attach_discovery_to_chat(item["discovery_id"], "chat-new", "Continue my project")
        resumed = attach_discovery_to_chat(
            item["discovery_id"], "chat-new",
            f"Continue Discovery {item['title']} ({item['discovery_id']})",
        )
        self.assertEqual(resumed["current_chat_id"], "chat-new")
        self.assertEqual(resumed["origin_chat_id"], "chat-origin")

    def test_proposal_creation_rejects_discovery_that_is_not_ready(self):
        item = create_discovery("chat-blocked", "Sales project")
        with self.assertRaises(Exception):
            create_proposal(ProposalCreate(
                title="Sales Analysis",
                objective="Analyse sales",
                discovery_id=item["discovery_id"],
            ))

    def test_proposal_must_link_back_to_ready_discovery(self):
        did = self._complete_discovery()
        mark_discovery_ready_for_initiation(did)
        proposal = create_proposal(ProposalCreate(
            title="Sales Analysis",
            objective="Analyse sales drivers",
            discovery_id=did,
        ))
        linked = link_discovery_to_proposal(did, proposal["id"])
        self.assertEqual(linked["status"], "converted_to_proposal")
        self.assertEqual(linked["linked_proposal_id"], proposal["id"])


if __name__ == "__main__":
    unittest.main()
