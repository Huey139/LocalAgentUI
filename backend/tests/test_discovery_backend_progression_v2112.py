from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from .. import database
from ..db.bootstrap import initialize_database
from ..services.discovery_service import (
    create_discovery, select_discovery_resource, record_discovery_assessment,
    advance_discovery_from_assessment, get_discovery,
)


class DiscoveryBackendProgressionV2112Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.patch = patch.object(database, "DB_PATH", Path(self.temp.name) / "test.db")
        self.patch.start()
        initialize_database()

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def test_assessed_selected_source_advances_draft_without_model_tool_call(self):
        discovery = create_discovery("chat-1", "Analyse sales drivers and forecast next month")
        did = discovery["discovery_id"]
        select_discovery_resource(did, {
            "resource_id": "resource-1", "resource_name": "sales.csv",
            "source_location": "sales.csv", "resource_type": "dataset",
        }, "Use sales.csv as the data source")
        record_discovery_assessment(did, {
            "assessment_id": "assessment-1", "resource_id": "resource-1",
            "status": "assessed", "profile": {"row_count": 1200, "column_count": 17},
        })
        result = advance_discovery_from_assessment(
            did, "Identify the three strongest sales drivers and forecast next month's revenue"
        )
        self.assertTrue(result["advanced"])
        self.assertIn("business_objective", result["updated_fields"])
        self.assertIn("requirements", result["updated_fields"])
        self.assertIn("expected_outputs", result["updated_fields"])
        self.assertIn("acceptance_criteria", result["updated_fields"])
        self.assertIn("feasibility", result["updated_fields"])
        self.assertEqual(result["validation"]["missing"], [])
        saved = get_discovery(did)
        self.assertEqual(saved["status"], "feasibility_review")
        self.assertTrue(any(x["item"] == "discovery_baseline" for x in saved["confirmations"]))

    def test_progression_does_not_advance_without_assessment(self):
        discovery = create_discovery("chat-1", "Sales analysis")
        result = advance_discovery_from_assessment(discovery["discovery_id"], "Sales analysis")
        self.assertFalse(result["advanced"])


if __name__ == "__main__":
    unittest.main()
