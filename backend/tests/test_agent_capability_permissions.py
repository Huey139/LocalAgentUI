from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.capability_catalog import resolve_agent_tool_permissions
from backend.agents.agent_registry import AgentDefinition
from backend.agents.agent_runtime import AgentRuntime
from backend.agents.agent_registry import AgentRegistry


class CapabilityPermissionResolutionTests(unittest.TestCase):
    def test_capability_tools_and_direct_tools_are_merged(self):
        result = resolve_agent_tool_permissions(
            ["database_modification", "workspace_file_management"],
            ["external_lookup"],
        )
        # V2.22.9.0 / V2.22.10.0: file management also grants export_file and the ZIP tools.
        granted = {"sqlite_modify", "workspace_modify", "export_file", "archive_create", "archive_extract"}
        self.assertEqual(set(result["inherited_tools"]), granted)
        self.assertEqual(set(result["direct_tools"]), {"external_lookup"})
        self.assertEqual(set(result["effective_tools"]), granted | {"external_lookup"})

    def test_explicit_deny_overrides_capability_and_direct_grant(self):
        result = resolve_agent_tool_permissions(
            ["database_modification"], ["sqlite_modify"], ["sqlite_modify"]
        )
        self.assertNotIn("sqlite_modify", result["effective_tools"])
        self.assertIn("sqlite_modify", result["denied_tools"])

    def test_unavailable_legacy_capability_grants_no_tools(self):
        # V2.22.12.0: image_processing is implemented now; an unknown id stands in for a retired capability.
        result = resolve_agent_tool_permissions(["retired_capability_x", "old free text label"], [], [])
        self.assertEqual(result["effective_tools"], [])

    def test_agent_registry_persists_capabilities_direct_and_denied_tools(self):
        with tempfile.TemporaryDirectory() as temp:
            config = Path(temp) / "agents.json"
            role_dir = Path(__file__).parent.parent / "prompts" / "roles"
            registry = AgentRegistry(role_directory=role_dir, config_path=config)
            created = registry.create_custom({
                "display_name": "Capability Test Agent",
                "role_prompt": "Test role",
                "model": "test-model",
                "capabilities": ["database_modification"],
                "capability_notes": ["legacy descriptive skill"],
                "allowed_tools": ["external_lookup"],
                "denied_tools": ["sqlite_modify"],
            })
            self.assertIn("database_modification", created["capabilities"])
            self.assertIn("sqlite_modify", created["denied_tools"])
            self.assertNotIn("sqlite_modify", created["effective_tools"])
            self.assertIn("external_lookup", created["effective_tools"])
            self.assertEqual(created["capability_notes"], ["legacy descriptive skill"])


class AgentRuntimeCapabilityTests(unittest.TestCase):
    def test_capability_grants_sqlite_modify_tool(self):
        agent = AgentDefinition(
            "developer", "Developer", "role", "test",
            capabilities=("database_modification",),
        )
        manager = AgentRuntime("http://localhost:11434/v1", "test")._tool_manager(agent)
        self.assertIn("sqlite_query", manager.names())
        self.assertIn("sqlite_modify", manager.names())

    def test_explicit_deny_removes_default_read_tool(self):
        agent = AgentDefinition(
            "qa_agent", "QA", "role", "test", denied_tools=("sqlite_query",),
        )
        with tempfile.TemporaryDirectory() as temp:
            workspace = Path(temp)
            (workspace / ".agent_state").mkdir()
            with patch.dict(os.environ, {"AGENT_WORKSPACE": str(workspace)}):
                manager = AgentRuntime("http://localhost:11434/v1", "test")._tool_manager(agent)
        self.assertNotIn("sqlite_query", manager.names())

    def test_workspace_capability_grants_write_tools_but_deny_overrides(self):
        with tempfile.TemporaryDirectory() as temp:
            workspace = Path(temp)
            state = workspace / ".agent_state"
            state.mkdir()
            project_root = workspace / "project"
            project_root.mkdir()
            (state / "project_permissions.json").write_text(json.dumps({
                "project_root": str(project_root), "read_enabled": True, "write_enabled": True,
            }), encoding="utf-8")
            with patch.dict(os.environ, {"AGENT_WORKSPACE": str(workspace)}):
                allowed = AgentRuntime("http://localhost:11434/v1", "test")._tool_manager(
                    AgentDefinition("analyst", "Analyst", "role", "test", capabilities=("data_export",))
                )
                denied = AgentRuntime("http://localhost:11434/v1", "test")._tool_manager(
                    AgentDefinition("analyst", "Analyst", "role", "test", capabilities=("data_export",), denied_tools=("workspace_modify",))
                )
        self.assertIn("workspace_write", allowed.names())
        self.assertNotIn("workspace_write", denied.names())

    def test_runtime_execute_builds_environment_with_resolved_effective_tools(self):
        class FakeResponse:
            def raise_for_status(self):
                return None
            def json(self):
                return {"message": {"role": "assistant", "content": "Specialist completed."}, "done": True}

        class FakeClient:
            def __init__(self, *args, **kwargs):
                pass
            async def __aenter__(self):
                return self
            async def __aexit__(self, *args):
                return False
            async def post(self, *args, **kwargs):
                return FakeResponse()

        import asyncio
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as temp:
            workspace = Path(temp) / "workspace"
            workspace.mkdir()
            (workspace / ".agent_state").mkdir()
            project_root = Path(temp) / "project"
            project_root.mkdir()
            (workspace / ".agent_state" / "project_permissions.json").write_text(
                json.dumps({"project_root": str(project_root), "read_enabled": True, "write_enabled": True}),
                encoding="utf-8",
            )
            agent = AgentDefinition("sql_agent", "SQL Agent", "role", "test", model="test-model")
            async def fake_ensure_runtime(_model):
                return {"status": "applied", "target_runtime_context": 4096, "actual_runtime_context": 4096}
            async def fake_runtime_status(_model):
                return {"loaded": True, "actual_runtime_context": 4096, "status_source": "ollama_api_ps"}

            with patch.dict(os.environ, {"AGENT_WORKSPACE": str(workspace)}), \
                 patch("backend.agents.agent_runtime.httpx.AsyncClient", FakeClient), \
                 patch("backend.main._ensure_ollama_model_runtime", fake_ensure_runtime), \
                 patch("backend.main._get_model_runtime_config", return_value={"num_ctx": 4096}), \
                 patch("backend.main._ollama_runtime_status", fake_runtime_status):
                result = asyncio.run(AgentRuntime("http://localhost:11434/v1", "fallback").execute(
                    agent, "Read chat history", model="test-model"
                ))
        self.assertTrue(result.success)
        self.assertEqual(result.content, "Specialist completed.")


if __name__ == "__main__":
    unittest.main()


def test_specialist_tool_round_limit_defaults_to_twelve_and_is_bounded(monkeypatch):
    from backend.agents.agent_runtime import _specialist_tool_round_limit

    monkeypatch.delenv("LOCAL_AGENT_SPECIALIST_MAX_TOOL_ROUNDS", raising=False)
    assert _specialist_tool_round_limit() == 12
    monkeypatch.setenv("LOCAL_AGENT_SPECIALIST_MAX_TOOL_ROUNDS", "30")
    assert _specialist_tool_round_limit() == 24
    monkeypatch.setenv("LOCAL_AGENT_SPECIALIST_MAX_TOOL_ROUNDS", "2")
    assert _specialist_tool_round_limit() == 4
    monkeypatch.setenv("LOCAL_AGENT_SPECIALIST_MAX_TOOL_ROUNDS", "invalid")
    assert _specialist_tool_round_limit() == 12
