import json
from pathlib import Path

from backend.agents.agent_registry import AgentRegistry


def test_predefined_agent_is_permanently_deleted(tmp_path: Path):
    roles = tmp_path / "roles"
    roles.mkdir()
    (roles / "main_agent.md").write_text("# Main Agent\nProtected", encoding="utf-8")
    role_file = roles / "sql_agent.md"
    role_file.write_text("# SQL Agent Role\nSQL instructions", encoding="utf-8")
    config = tmp_path / "specialist_agents.json"

    registry = AgentRegistry(role_directory=roles, config_path=config)
    assert [item["agent_id"] for item in registry.list_agents()] == ["sql_agent"]

    registry.delete_agent("sql_agent")

    assert registry.list_agents() == []
    assert not role_file.exists()
    saved = json.loads(config.read_text(encoding="utf-8"))
    assert "sql_agent" not in saved
    assert "__deleted_predefined_agents__" not in saved
    assert (roles / "main_agent.md").exists()


def test_legacy_removed_predefined_tombstones_are_purged_on_startup(tmp_path: Path):
    roles = tmp_path / "roles"
    roles.mkdir()
    (roles / "main_agent.md").write_text("# Main Agent\nProtected", encoding="utf-8")
    role_file = roles / "research_agent.md"
    role_file.write_text("# Research Agent Role\nResearch instructions", encoding="utf-8")
    config = tmp_path / "specialist_agents.json"
    config.write_text(json.dumps({
        "__deleted_predefined_agents__": ["research_agent"],
        "research_agent": {"model": "legacy-model"},
    }), encoding="utf-8")

    registry = AgentRegistry(role_directory=roles, config_path=config)

    assert registry.list_agents() == []
    assert not role_file.exists()
    saved = json.loads(config.read_text(encoding="utf-8"))
    assert "__deleted_predefined_agents__" not in saved
    assert "research_agent" not in saved
    assert config.with_name("specialist_agents.json.pre-permanent-delete.bak").exists()


def test_custom_agent_can_be_created_and_deleted(tmp_path: Path):
    roles = tmp_path / "roles"
    roles.mkdir()
    (roles / "main_agent.md").write_text("# Main Agent", encoding="utf-8")
    config = tmp_path / "specialist_agents.json"
    registry = AgentRegistry(role_directory=roles, config_path=config)
    agent = registry.create_custom({
        "display_name": "Excel QA", "description": "Checks workbooks", "category": "Quality Assurance",
        "model": "qwen3.5:4b", "role_prompt": "Validate spreadsheet content.", "enabled": True,
        "capabilities": [], "allowed_task_types": [], "allowed_tools": [], "denied_tools": [], "capability_notes": []
    })
    assert any(item["agent_id"] == agent["agent_id"] for item in registry.list_agents())
    registry.delete_agent(agent["agent_id"])
    assert registry.list_agents() == []
