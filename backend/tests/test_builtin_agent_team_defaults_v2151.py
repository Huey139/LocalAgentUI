from pathlib import Path

from backend.agents.agent_registry import AgentRegistry
from backend.agents.agent_runtime import AgentRuntime


def _registry(tmp_path):
    return AgentRegistry(
        role_directory=Path(__file__).parents[1] / "prompts" / "roles",
        config_path=tmp_path / "specialist_agents.json",
    )


def test_builtin_team_has_complete_default_roles_and_capabilities(tmp_path):
    registry = _registry(tmp_path)
    expected = {
        "data_analyst": {"data_analysis", "data_cleaning", "data_export"},
        "excel_specialist": {"excel_processing"},
        "qa_agent": {"quality_assurance"},
        "file_manager": {"workspace_file_management"},
        "developer": {"workspace_file_management", "data_analysis"},
        "sql_agent": {"data_analysis"},
    }
    for agent_id, capabilities in expected.items():
        agent = registry.get(agent_id)
        assert agent is not None, agent_id
        assert agent.enabled is True
        assert capabilities.issubset(set(agent.capabilities)), (agent_id, agent.capabilities)
        assert agent.model
        assert agent.role_prompt.strip()
        assert agent.allowed_task_types


def test_data_analyst_can_create_project_workspace_files(tmp_path, monkeypatch):
    workspace = tmp_path / "AgentWorkspace"
    workspace.mkdir()
    state = workspace / ".agent_state"
    state.mkdir()
    project_root = tmp_path / "project-root"
    project_root.mkdir()
    (state / "project_permissions.json").write_text(
        '{"project_root": "%s", "read_enabled": true, "write_enabled": true}' % project_root.as_posix(),
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENT_WORKSPACE", str(workspace))
    analyst = _registry(tmp_path).get("data_analyst")
    manager = AgentRuntime("http://127.0.0.1:11434/v1", "qwen3:1.7b")._tool_manager(analyst, "project-12345678")
    names = set(manager.names())
    assert {"workspace_list", "workspace_read", "workspace_write", "workspace_inspect_csv"}.issubset(names)


def test_qa_agent_has_inspection_but_no_write_tools(tmp_path, monkeypatch):
    workspace = tmp_path / "AgentWorkspace"
    workspace.mkdir()
    state = workspace / ".agent_state"
    state.mkdir()
    project_root = tmp_path / "project-root"
    project_root.mkdir()
    (state / "project_permissions.json").write_text(
        '{"project_root": "%s", "read_enabled": true, "write_enabled": true}' % project_root.as_posix(),
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENT_WORKSPACE", str(workspace))
    qa = _registry(tmp_path).get("qa_agent")
    manager = AgentRuntime("http://127.0.0.1:11434/v1", "qwen3.5:4b")._tool_manager(qa, "project-12345678")
    names = set(manager.names())
    assert {"workspace_list", "workspace_read", "workspace_inspect_csv", "excel_inspect_workbook"}.issubset(names)
    assert "workspace_write" not in names
    assert "excel_create_workbook" not in names


def test_builtin_specialists_inherit_the_configured_local_model_by_default(tmp_path, monkeypatch):
    monkeypatch.setenv("OLLAMA_MODEL", "qwen3.5:4b")
    registry = _registry(tmp_path)
    for agent_id in ("data_analyst", "excel_specialist", "qa_agent", "developer"):
        assert registry.get(agent_id).model == "qwen3.5:4b"
    monkeypatch.setenv("OLLAMA_MODEL", "qwen3:1.7b")
    registry.reload()
    for agent_id in ("data_analyst", "excel_specialist", "qa_agent", "developer"):
        assert registry.get(agent_id).model == "qwen3:1.7b"
