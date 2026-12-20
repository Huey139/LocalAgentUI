from __future__ import annotations

import unittest
import json
import os
import tempfile
from pathlib import Path
from unittest.mock import patch

from backend.intent_router import classify_intent
from backend.main import _management_tool_schemas, _needs_database_tools, _needs_database_modify, _needs_search_tools, _needs_workspace_file_tools, _register_main_default_tools, _is_project_orchestration_request
from backend.tools.tool_manager import ToolManager
from backend.agents.agent_registry import AgentDefinition
from backend.agents.agent_runtime import AgentRuntime


class SystemCapabilityPolicyTests(unittest.TestCase):
    def test_management_read_only_schema_excludes_mutations(self):
        names = {item["function"]["name"] for item in _management_tool_schemas(include_mutations=False)}
        self.assertEqual(names, {"list_projects", "list_project_proposals", "list_available_agents", "list_project_tasks", "get_project_orchestration_context",
                                "find_project_results", "read_project_deliverable"})

    def test_management_main_agent_schema_includes_mutations(self):
        names = {item["function"]["name"] for item in _management_tool_schemas(include_mutations=True)}
        self.assertIn("start_or_resume_project_execution", names)
        self.assertIn("create_project_task", names)
        self.assertIn("create_project_task_plan", names)
        self.assertIn("assign_task_agent", names)
        self.assertIn("update_project_task", names)

    def test_project_orchestration_requests_use_bounded_project_state(self):
        self.assertTrue(_is_project_orchestration_request("project-1", "重新制定一下所有task和agent分配，然后开始项目执行"))
        self.assertTrue(_is_project_orchestration_request("project-1", "开始这个项目的执行"))
        self.assertTrue(_is_project_orchestration_request("project-1", "启动项目 Execution"))
        self.assertFalse(_is_project_orchestration_request(None, "开始这个项目的执行"))
        self.assertFalse(_is_project_orchestration_request("project-1", "解释一下什么是Task Dependency"))

    def test_short_bound_project_execution_command_exposes_management_mutations(self):
        from backend.main import _needs_management_tools, _needs_management_mutations
        request = "启动项目 Execution"
        self.assertTrue(_needs_management_tools(request))
        self.assertTrue(_needs_management_mutations(request))
        self.assertTrue(_is_project_orchestration_request("project-1", request))

    def test_project_task_decomposition_routes_to_management(self):
        from backend.main import _needs_management_tools, _needs_management_mutations
        self.assertTrue(_needs_management_tools("做一下项目拆分，拆分成一些task"))
        self.assertTrue(_needs_management_mutations("做一下项目拆分，拆分成一些task"))
        self.assertTrue(_needs_management_tools("确认创建task，可以先将计划都设定好"))
        self.assertTrue(_needs_management_mutations("确认创建task，可以先将计划都设定好"))

    def test_database_query_and_modify_detection(self):
        self.assertTrue(_needs_database_tools("SELECT name FROM sys_projects"))
        self.assertTrue(_needs_database_tools("SELECT 1 AS value"))
        self.assertTrue(_needs_database_modify("UPDATE sys_projects SET name = 'x'"))
        self.assertFalse(_needs_database_modify("Show me the database schema"))

    def test_search_and_file_capability_detection(self):
        self.assertTrue(_needs_search_tools("Search the web for latest Python release"))
        self.assertTrue(_needs_workspace_file_tools("List files in the workspace"))

    def test_search_is_tool_query(self):
        decision = classify_intent("Search the web for latest Python release", web_search=True)
        self.assertEqual(decision.mode, "tool_query")
        self.assertTrue(decision.web_search)

    def test_specialist_runtime_defaults_to_query_and_read_only_file_access(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            project_root = root / "project"
            workspace.mkdir()
            project_root.mkdir()
            (workspace / ".agent_state").mkdir()
            (workspace / ".agent_state" / "project_permissions.json").write_text(json.dumps({"project_root": str(project_root), "read_enabled": True, "write_enabled": True}), encoding="utf-8")
            agent = AgentDefinition("qa_agent", "QA Agent", "test role", "test", model="test", allowed_tools=())
            with patch.dict(os.environ, {"AGENT_WORKSPACE": str(workspace)}):
                manager = AgentRuntime("http://localhost:11434/v1", "test")._tool_manager(agent)
            names = set(manager.names())
            self.assertIn("sqlite_query", names)
            self.assertNotIn("sqlite_modify", names)
            self.assertIn("workspace_read", names)
            self.assertNotIn("workspace_write", names)

    def test_specialist_runtime_grants_modify_only_when_explicitly_allowed(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            project_root = root / "project"
            workspace.mkdir(); project_root.mkdir(); (workspace / ".agent_state").mkdir()
            (workspace / ".agent_state" / "project_permissions.json").write_text(json.dumps({"project_root": str(project_root), "read_enabled": True, "write_enabled": True}), encoding="utf-8")
            agent = AgentDefinition("developer", "Developer", "test role", "test", model="test", allowed_tools=("sqlite_modify", "workspace_modify"))
            with patch.dict(os.environ, {"AGENT_WORKSPACE": str(workspace)}):
                manager = AgentRuntime("http://localhost:11434/v1", "test")._tool_manager(agent)
            names = set(manager.names())
            self.assertIn("sqlite_modify", names)
            self.assertIn("workspace_write", names)
            self.assertNotIn("workspace_delete", names)

    def test_tool_query_keeps_specialist_delegation_available(self):
        decision = classify_intent("List project tasks and inspect table schema", project_tools=True, database_tools=True)
        self.assertEqual(decision.mode, "tool_query")
        self.assertTrue(decision.allow_agent_delegation)

    def test_direct_response_can_still_delegate_if_specialist_is_needed(self):
        decision = classify_intent("Explain this concept briefly")
        self.assertEqual(decision.mode, "direct_response")
        self.assertTrue(decision.allow_agent_delegation)

    def test_main_agent_default_tools_include_read_only_sql_and_chat_history(self):
        manager = ToolManager()
        _register_main_default_tools(manager)
        self.assertIn("sqlite_query", manager.names())
        self.assertIn("list_recent_chats", manager.names())
        self.assertIn("search_chat_history", manager.names())
        self.assertIn("get_chat_history", manager.names())
        self.assertNotIn("sqlite_modify", manager.names())


if __name__ == "__main__":
    unittest.main()
