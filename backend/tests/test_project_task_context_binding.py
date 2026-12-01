from __future__ import annotations

import unittest

from .. import main


class ProjectTaskContextBindingTests(unittest.TestCase):
    def test_incremental_task_tool_does_not_accept_model_project_id(self):
        schema = next(
            item["function"] for item in main._management_tool_schemas()
            if item["function"]["name"] == "create_project_task"
        )
        self.assertNotIn("project_id", schema["parameters"]["properties"])
        self.assertEqual(schema["parameters"]["required"], ["name", "completion_criteria"])

    def test_incremental_task_tool_is_distinct_from_full_plan_tool(self):
        schemas = {item["function"]["name"]: item["function"] for item in main._management_tool_schemas()}
        self.assertIn("tasks", schemas["create_project_task_plan"]["parameters"]["properties"])
        self.assertIn("name", schemas["create_project_task"]["parameters"]["properties"])
        self.assertNotIn("tasks", schemas["create_project_task"]["parameters"]["properties"])

    def test_current_project_reference_autobinds_only_when_unambiguous(self):
        original = main._project_catalog
        try:
            main._project_catalog = lambda: [{"id": "project-1", "name": "Sales Project", "status": "planning"}]
            project_id, _ = main._resolve_explicit_project_reference("本项目增加测试阶段")
            self.assertIsNone(project_id)  # generic references are resolved in the send pipeline only
        finally:
            main._project_catalog = original


if __name__ == "__main__":
    unittest.main()
