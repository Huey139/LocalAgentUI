"""Prompt Management: file defaults, versioned overrides, protection, migration."""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from backend import database
from backend.prompts import prompt_store
from backend.prompts.prompt_manager import assemble_runtime_prompt


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from backend import main
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "p.db")
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path / "ws"))
    config = tmp_path / "ws" / ".agent_state" / "specialist_agents.json"
    monkeypatch.setattr(main, "SPECIALIST_AGENTS_FILE", config)
    monkeypatch.setattr("backend.agent_config_paths.get_specialist_agents_path", lambda: config)
    database.initialize_database()
    prompt_store.invalidate()
    yield TestClient(main.app)
    prompt_store.invalidate()


def test_catalog_lists_levels_and_specialist_roles(client):
    data = client.get("/api/v1/prompts").json()
    ids = {item["id"]: item for item in data["items"]}
    assert {"system.p0_safety", "role.main_agent", "process.qa_review", "role.data_analyst", "role.qa_agent"} <= set(ids)
    assert ids["role.data_analyst"]["level"] == "role" and ids["process.planning_rules"]["level"] == "process"
    assert not any(item["customized"] for item in data["items"])
    assert data["generation"]["seed"] == 42


def test_save_takes_effect_and_rollback_or_restore_only_moves_the_pointer(client):
    base = client.get("/api/v1/prompts/process.specialist_rules").json()
    first = client.post("/api/v1/prompts/process.specialist_rules/versions", json={"content": base["default"] + "\n- 新规则 A", "note": "加 A"}).json()
    assert first["changed"] and first["version"] == 1
    assert "新规则 A" in assemble_runtime_prompt(agent_id="data_analyst", compact_specialist=True, current_instruction="x")
    second = client.post("/api/v1/prompts/process.specialist_rules/versions", json={"content": base["default"] + "\n- 新规则 B"}).json()
    assert second["version"] == 2
    same = client.post("/api/v1/prompts/process.specialist_rules/versions", json={"content": base["default"] + "\n- 新规则 B"}).json()
    assert same["changed"] is False  # saving identical text creates no version
    history = client.get("/api/v1/prompts/process.specialist_rules").json()["history"]
    v1 = next(item for item in history if item["version"] == 1)
    client.post("/api/v1/prompts/process.specialist_rules/activate", json={"version_id": v1["id"]})
    text = assemble_runtime_prompt(agent_id="data_analyst", compact_specialist=True, current_instruction="x")
    assert "新规则 A" in text and "新规则 B" not in text
    client.post("/api/v1/prompts/process.specialist_rules/restore-default")
    text = assemble_runtime_prompt(agent_id="data_analyst", compact_specialist=True, current_instruction="x")
    assert "新规则" not in text
    assert len(client.get("/api/v1/prompts/process.specialist_rules").json()["history"]) == 2  # nothing deleted
    diff = client.get(f"/api/v1/prompts/process.specialist_rules/diff?base=default&target={v1['id']}").json()["diff"]
    assert "+- 新规则 A" in diff


def test_protected_tokens_and_placeholders_are_enforced(client):
    qa = client.get("/api/v1/prompts/process.qa_review").json()["default"]
    broken = qa.replace("requirement_results", "results")
    response = client.post("/api/v1/prompts/process.qa_review/versions", json={"content": broken})
    assert response.status_code == 422 and "requirement_results" in response.json()["detail"]
    routing = client.get("/api/v1/prompts/process.main_routing").json()["default"]
    response = client.post("/api/v1/prompts/process.main_routing/versions", json={"content": routing.replace("$project_root", "the folder")})
    assert response.status_code == 422 and "$project_root" in response.json()["detail"]
    check = client.post("/api/v1/prompts/process.qa_review/validate", json={"content": broken}).json()
    assert check["problems"] and "-" in check["diff_from_default"]


def test_placeholders_are_filled_at_runtime(client):
    text = prompt_store.get("process.main_routing", mode="project", reason="r", project_root="/x", read_access="enabled", write_access="disabled")
    assert "Connected project directory: /x. Read access: enabled; write access: disabled." in text and "$" not in text


def test_default_change_after_an_upgrade_is_flagged(client, monkeypatch):
    rules = client.get("/api/v1/prompts/process.replan_rules").json()["default"]
    client.post("/api/v1/prompts/process.replan_rules/versions", json={"content": rules + "\n- mine"})
    assert client.get("/api/v1/prompts").json()["default_changed"] == []
    original = prompt_store.default_text
    monkeypatch.setattr(prompt_store, "default_text",
                        lambda pid, item=None: original(pid, item) + ("\n- new in release" if pid == "process.replan_rules" else ""))
    assert client.get("/api/v1/prompts").json()["default_changed"] == ["process.replan_rules"]


def test_export_import_round_trip_and_unknown_ids(client):
    base = prompt_store.default_text("process.planning_truth")
    client.post("/api/v1/prompts/process.planning_truth/versions", json={"content": base + "\n- exported", "note": "n"})
    exported = client.get("/api/v1/prompts-export").json()
    assert exported["format"] == "localagentui-prompts" and exported["prompts"][0]["prompt_id"] == "process.planning_truth"
    client.post("/api/v1/prompts/process.planning_truth/restore-default")
    exported["prompts"].append({"prompt_id": "role.does_not_exist", "content": "x"})
    result = client.post("/api/v1/prompts-import", json=exported).json()
    assert result["imported"] == [{"prompt_id": "process.planning_truth", "changed": True}]
    assert result["skipped"][0]["prompt_id"] == "role.does_not_exist"
    assert prompt_store.get("process.planning_truth").endswith("- exported")
    assert client.post("/api/v1/prompts-import", json={"prompts": []}).status_code == 422


def test_legacy_main_agent_default_can_be_used_again(client):
    detail = client.get("/api/v1/prompts/role.main_agent").json()
    assert detail["legacy_defaults"][0]["release"] == "2.16.0.1"
    assert len(detail["legacy_defaults"][0]["content"]) > len(detail["default"])
    client.post("/api/v1/prompts/role.main_agent/use-legacy", json={"release": "2.16.0.1"})
    assert "Main Agent Orchestration and Task Isolation" in prompt_store.get("role.main_agent")


def test_frozen_role_prompt_in_agent_config_is_migrated_and_released(client, tmp_path):
    from backend.agents import AgentRegistry
    from backend.agent_config_paths import get_specialist_agents_path
    config = get_specialist_agents_path()
    config.parent.mkdir(parents=True, exist_ok=True)
    default = (prompt_store.PROMPT_ROOT / "roles" / "excel_specialist.md").read_text().strip()
    config.write_text(json.dumps({
        "data_analyst": {"display_name": "Data Analyst", "role_prompt": "MY CUSTOM ANALYST PROMPT"},
        "excel_specialist": {"display_name": "Excel Specialist", "role_prompt": default},  # identical frozen copy
    }))
    registry = AgentRegistry(config_path=config)
    assert registry.get("data_analyst").role_prompt == "MY CUSTOM ANALYST PROMPT"
    saved = json.loads(config.read_text())
    assert "role_prompt" not in saved["data_analyst"] and "role_prompt" not in saved["excel_specialist"]
    history = client.get("/api/v1/prompts/role.data_analyst").json()["history"]
    assert history[0]["source"] == "migrated"
    # Restoring the default now really restores the shipped default.
    client.post("/api/v1/prompts/role.data_analyst/restore-default")
    assert AgentRegistry(config_path=config).get("data_analyst").role_prompt.startswith("# P2")


def test_agent_management_edits_become_versions_not_config_copies(client):
    from backend.agents import AgentRegistry
    from backend.agent_config_paths import get_specialist_agents_path
    registry = AgentRegistry(config_path=get_specialist_agents_path())
    current = next(a for a in registry.list_agents(include_prompt=True) if a["agent_id"] == "file_manager")
    registry.save_configuration([{**current, "role_prompt": current["role_prompt"] + "\nExtra rule."}])
    saved = json.loads(get_specialist_agents_path().read_text())
    assert "role_prompt" not in saved["file_manager"]
    assert AgentRegistry(config_path=get_specialist_agents_path()).get("file_manager").role_prompt.endswith("Extra rule.")
    history = client.get("/api/v1/prompts/role.file_manager").json()["history"]
    assert history[0]["note"] == "Agent 管理页面"


def test_check_and_preview_report_sizes(client):
    check = client.post("/api/v1/prompts-check").json()
    assert check["ok"] is True and {"main_agent", "planning", "qa_agent"} <= {item["key"] for item in check["sizes"]}
    preview = client.get("/api/v1/prompts-preview?key=main_agent").json()
    assert "MAIN AGENT ROUTING MODE" in preview["text"] and preview["tokens"] > 0
    assert any(item["key"] == "data_analyst" for item in preview["available"])


def test_check_measures_against_the_input_budget_shown_in_chat(client, monkeypatch):
    from backend import main
    monkeypatch.setattr(main, "_get_model_runtime_config",
                        lambda model: {"num_ctx": 26624, "application_budget_tokens": 16384, "output_reserve_tokens": 10240})
    check = client.post("/api/v1/prompts-check").json()
    assert (check["context_window"], check["num_ctx"]) == (16384, 26624)
    main_size = next(item for item in check["sizes"] if item["key"] == "main_agent")
    assert main_size["share_of_context"] == round(main_size["tokens"] / 16384, 3)
