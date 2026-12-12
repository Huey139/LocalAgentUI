import json
from pathlib import Path

import pytest

from backend.agents.agent_registry import AgentRegistry
from backend.agent_config_paths import get_specialist_agents_path
from backend.db.seed_manager import DEFAULT_AGENTS


def _payload(name: str):
    return {
        "display_name": name,
        "description": "Test agent",
        "category": "Testing",
        "model": "test-model",
        "role_prompt": "Perform the test task carefully.",
        "enabled": True,
        "capabilities": [],
        "allowed_task_types": [],
        "allowed_tools": [],
        "denied_tools": [],
        "capability_notes": [],
    }


def test_default_registry_path_uses_agent_workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path / "workspace"))
    assert get_specialist_agents_path() == tmp_path / "workspace" / ".agent_state" / "specialist_agents.json"


def test_custom_agent_names_are_unique_case_insensitively(tmp_path):
    roles = tmp_path / "roles"
    roles.mkdir()
    (roles / "main_agent.md").write_text("# Main Agent\nReserved", encoding="utf-8")
    (roles / "sql_agent.md").write_text("# SQL Agent Role\nSQL", encoding="utf-8")
    registry = AgentRegistry(role_directory=roles, config_path=tmp_path / "specialist_agents.json")
    registry.create_custom(_payload("Research Helper"))

    with pytest.raises(ValueError, match="already exists"):
        registry.create_custom(_payload(" research   HELPER "))
    with pytest.raises(ValueError, match="reserved"):
        registry.create_custom(_payload("Main Agent"))


def test_custom_agent_update_cannot_duplicate_another_agent(tmp_path):
    roles = tmp_path / "roles"
    roles.mkdir()
    (roles / "main_agent.md").write_text("# Main Agent\nReserved", encoding="utf-8")
    registry = AgentRegistry(role_directory=roles, config_path=tmp_path / "specialist_agents.json")
    first = registry.create_custom(_payload("Research Helper"))
    second = registry.create_custom(_payload("Data Helper"))

    with pytest.raises(ValueError, match="already exists"):
        registry.update_custom(second["agent_id"], _payload("Research Helper"))
    assert registry.get(first["agent_id"]) is not None


def test_excel_specialist_has_project_database_identity():
    assert any(role == "excel_specialist" for _name, role, *_rest in DEFAULT_AGENTS)


def test_legacy_duplicate_custom_agents_are_pruned_with_backup(tmp_path):
    roles = tmp_path / "roles"
    roles.mkdir()
    (roles / "main_agent.md").write_text("# Main Agent\nReserved", encoding="utf-8")
    (roles / "sql_agent.md").write_text("# SQL Agent Role\nSQL instructions", encoding="utf-8")
    config_path = tmp_path / "specialist_agents.json"
    config_path.write_text(json.dumps({
        "__custom_agents__": {
            "agent_first": _payload("SQL Agent"),
            "agent_second": _payload("Data Helper"),
            "agent_third": _payload(" data   helper "),
        }
    }), encoding="utf-8")

    registry = AgentRegistry(role_directory=roles, config_path=config_path)
    active_ids = {item["agent_id"] for item in registry.list_agents()}
    persisted = json.loads(config_path.read_text(encoding="utf-8"))

    assert "agent_first" not in active_ids
    assert "agent_second" in active_ids
    assert "agent_third" not in active_ids
    assert set(persisted["__custom_agents__"]) == {"agent_second"}
    assert config_path.with_name("specialist_agents.json.pre-dedupe.bak").exists()


def test_database_seed_merges_legacy_builtin_duplicates_and_preserves_references():
    import sqlite3
    from backend.db.seed_manager import seed_defaults

    conn = sqlite3.connect(":memory:")
    conn.execute("""CREATE TABLE sys_agents (
        id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, role TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '', system_prompt TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'available', permissions_json TEXT NOT NULL DEFAULT '[]',
        is_builtin INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
    )""")
    conn.execute("CREATE TABLE sys_task_assignments (id TEXT PRIMARY KEY, agent_id TEXT REFERENCES sys_agents(id))")
    conn.execute("CREATE TABLE sys_artifacts (id TEXT PRIMARY KEY, agent_id TEXT)")
    conn.executemany(
        "INSERT INTO sys_agents(id,name,role,is_builtin,created_at,updated_at) VALUES(?,?,?,1,?,?)",
        [
            ("developer-old", "Developer Legacy", "developer", "2026-01-01", "2026-01-01"),
            ("developer-current", "Developer", "developer", "2026-02-01", "2026-02-01"),
        ],
    )
    conn.execute("INSERT INTO sys_task_assignments VALUES('task-assignment-1','developer-old')")
    conn.execute("INSERT INTO sys_artifacts VALUES('artifact-1','developer-old')")

    seed_defaults(conn)

    rows = conn.execute("SELECT id FROM sys_agents WHERE role='developer' AND is_builtin=1").fetchall()
    assert rows == [("developer-old",)]
    assert conn.execute("SELECT agent_id FROM sys_task_assignments WHERE id='task-assignment-1'").fetchone() == ("developer-old",)
    assert conn.execute("SELECT agent_id FROM sys_artifacts WHERE id='artifact-1'").fetchone() == ("developer-old",)
    conn.close()
