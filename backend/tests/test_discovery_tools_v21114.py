from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import database
from backend.database import initialize_database
from backend.services.discovery_service import create_discovery, get_discovery
from backend.services.resource_registry import register_file
from backend.services.discovery_tools import register_discovery_tools
from backend.tools.tool_manager import ToolManager


class DiscoveryToolTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db_patch = patch.object(database, "DB_PATH", self.root / "test.db")
        self.db_patch.start()
        initialize_database()
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.csv_path = self.workspace / "sales.csv"
        self.csv_path.write_text(
            "Order Date,Revenue,Customer\n2025-01-01,100,C1\n2025-02-01,150,C2\n",
            encoding="utf-8",
        )
        self.resource = register_file(self.csv_path, "sales.csv")

    def tearDown(self):
        self.db_patch.stop()
        self.temp.cleanup()

    def test_resource_candidates_are_not_automatically_selected(self):
        discovery = create_discovery("chat-a", "Create sales analysis project")
        manager = ToolManager()
        register_discovery_tools(
            manager, chat_id="chat-a", user_text="I have sales CSV data", workspace_root=self.workspace
        )
        self.assertIn("list_discovery_resource_candidates", manager.names())
        self.assertIn("select_discovery_resource", manager.names())
        current = get_discovery(discovery["discovery_id"])
        self.assertEqual(current["data_sources"], [])

    def test_resource_selection_requires_explicit_name_and_selection_cue(self):
        create_discovery("chat-b", "Create sales analysis project")
        manager = ToolManager()
        register_discovery_tools(
            manager, chat_id="chat-b", user_text="I have a CSV file", workspace_root=self.workspace
        )
        rejected = manager.execute_result("select_discovery_resource", {"resource_id": self.resource["resource_id"]})
        self.assertFalse(rejected["success"])

    def test_selected_csv_can_be_profiled_with_measured_business_date_range(self):
        discovery = create_discovery("chat-c", "Create sales analysis project")
        manager = ToolManager()
        register_discovery_tools(
            manager, chat_id="chat-c",
            user_text="Please use sales.csv for this Discovery",
            workspace_root=self.workspace,
        )
        selected = manager.execute_result("select_discovery_resource", {"resource_id": self.resource["resource_id"]})
        self.assertTrue(selected["success"])
        assessed = manager.execute_result("assess_discovery_resource", {"resource_id": self.resource["resource_id"]})
        self.assertTrue(assessed["success"])
        current = get_discovery(discovery["discovery_id"])
        self.assertEqual(len(current["assessments"]), 1)
        profile = current["assessments"][0]["profile"]
        self.assertEqual(profile["row_count"], 2)
        self.assertEqual(profile["date_ranges"]["Order Date"]["min"], "2025-01-01")
        self.assertEqual(profile["date_ranges"]["Order Date"]["max"], "2025-02-01")

    def test_file_candidate_filter_includes_csv_dataset_resources(self):
        from backend.services.discovery_tools import _list_discovery_candidates
        candidates = _list_discovery_candidates("file")
        self.assertTrue(any(item["resource_id"] == self.resource["resource_id"] for item in candidates))

    def test_explicit_filename_can_resolve_to_registered_resource_id(self):
        from backend.services.discovery_tools import _select_resource
        discovery = create_discovery("chat-filename", "Create sales analysis project")
        selected = _select_resource(
            discovery["discovery_id"], "sales.csv", "Please use sales.csv for this Discovery"
        )
        self.assertEqual(selected["data_sources"][0]["resource_id"], self.resource["resource_id"])


if __name__ == "__main__":
    unittest.main()
