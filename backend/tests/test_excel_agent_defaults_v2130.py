from pathlib import Path

from backend.agents.agent_registry import AgentRegistry


def test_excel_and_qa_specialists_have_mvp_defaults(tmp_path):
    registry = AgentRegistry(
        role_directory=Path(__file__).parents[1] / "prompts" / "roles",
        config_path=tmp_path / "specialist_agents.json",
    )
    excel = registry.get("excel_specialist")
    qa = registry.get("qa_agent")
    assert excel is not None and excel.model
    assert "excel_processing" in excel.capabilities
    assert qa is not None and qa.model == excel.model
    assert "quality_assurance" in qa.capabilities

from pathlib import Path

from backend.agents.agent_registry import AgentRegistry
from backend.agents.agent_runtime import AgentRuntime


def test_excel_specialist_runtime_exposes_project_excel_tools(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path / "AgentWorkspace"))
    registry = AgentRegistry(
        role_directory=Path(__file__).parents[1] / "prompts" / "roles",
        config_path=tmp_path / "specialist_agents.json",
    )
    runtime = AgentRuntime("http://127.0.0.1:11434/v1", "qwen3.5:4b")
    manager = runtime._tool_manager(registry.get("excel_specialist"), "project-12345678")
    assert "excel_create_workbook" in manager.names()
    assert "excel_inspect_workbook" in manager.names()
