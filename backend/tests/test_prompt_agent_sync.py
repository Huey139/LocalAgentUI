"""The Prompts page's role level follows Agent Management: new, renamed and deleted Agents."""
from __future__ import annotations

from backend.tests.test_prompt_management import client  # noqa: F401  (fixture)


def _roles(client):  # noqa: F811
    return {item["id"]: item for item in client.get("/api/v1/prompts").json()["items"] if item["level"] == "role"}


def test_custom_agent_appears_is_renamed_and_disappears(client):  # noqa: F811
    created = client.post("/api/agents", json={
        "display_name": "Report Writer", "description": "Writes reports", "category": "Documentation",
        "model": "qwen3.5:4b", "role_prompt": "You write short reports.", "enabled": True,
        "capabilities": [], "allowed_task_types": [], "allowed_tools": [], "denied_tools": [], "capability_notes": [],
    })
    assert created.status_code == 200, created.text
    agent_id = created.json()["agent"]["agent_id"]
    role = _roles(client)[f"role.{agent_id}"]
    assert role["title"] == "Report Writer role"
    detail = client.get(f"/api/v1/prompts/role.{agent_id}").json()
    assert "You write short reports." in str(detail)

    renamed = client.put(f"/api/agents/{agent_id}", json={**created.json()["agent"], "display_name": "Report Author"})
    assert renamed.status_code == 200, renamed.text
    assert _roles(client)[f"role.{agent_id}"]["title"] == "Report Author role"

    assert client.delete(f"/api/agents/{agent_id}").status_code == 200
    assert f"role.{agent_id}" not in _roles(client)


def test_prompt_titles_follow_the_language_setting(client):  # noqa: F811
    from backend.core import language
    language.update_settings(language="en")
    data = client.get("/api/v1/prompts").json()
    titles = {item["id"]: item["title"] for item in data["items"]}
    assert data["levels"]["system"] == "System"
    assert titles["system.p0_safety"] == "Safety and hard limits (P0)"
    problems = client.post("/api/v1/prompts/process.main_routing/validate", json={"content": "x"}).json()
    language.update_settings(language="zh-CN")
    data = client.get("/api/v1/prompts").json()
    titles = {item["id"]: item["title"] for item in data["items"]}
    assert data["levels"]["system"] == "系统级"
    assert titles["system.p0_safety"] == "安全与硬性约束（P0）"
    assert any(text.startswith("Missing placeholder") for text in problems["problems"])
