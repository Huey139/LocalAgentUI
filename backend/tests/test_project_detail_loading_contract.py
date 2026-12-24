from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
APP_SOURCE = ROOT / "frontend" / "src" / "App.jsx"


def _function_source(source: str, start: str, end: str) -> str:
    start_index = source.index(start)
    end_index = source.index(end, start_index)
    return source[start_index:end_index]


def test_opening_project_does_not_trigger_team_planner_inference():
    source = APP_SOURCE.read_text(encoding="utf-8")
    open_project = _function_source(
        source,
        "  async function openProject(id) {",
        "\n  async function refreshProjectChats",
    )
    assert 'request(`/v1/projects/${id}/team-plan`)' in open_project
    assert "/team-plan/analyze" not in open_project
    assert "/prompt/initialize" not in open_project
    assert "selectProjectChat(preferredChatId, id)" in open_project
    assert "await selectProjectChat(preferredChatId, id)" not in open_project


def test_project_team_uses_persisted_task_assignments_without_manual_team_plan_approval():
    source = APP_SOURCE.read_text(encoding="utf-8")
    assert "projectTeam?.assigned_specialists" in source
    assert "Refresh Team" in source
    assert "Approve Team Plan" not in source
    assert '"tasks","Tasks"' not in source
    assert '"execution",tx("执行", "Execution")' in source  # V2.22.11.0: tab labels follow the language setting
    prompt_initializer = _function_source(
        source,
        "  async function initializeProjectPrompt() {",
        "\n  async function openPromptVersion",
    )
    assert 'request(`/v1/projects/${selectedProjectId}/prompt/initialize`, { method: "POST" })' in prompt_initializer


def test_execution_page_uses_hierarchical_plan_runtime_and_task_detail_surface():
    source = APP_SOURCE.read_text(encoding="utf-8")
    assert "PROJECT STATUS" in source
    assert "Runtime Monitor" in source
    assert "Task Plan" in source
    assert "Plan Change History" in source
    assert "Execution Jobs" in source
    assert "Results" in source
    assert "Task Plan Versions" not in source
    assert "Execution authorised" not in source
    assert "setInterval(sync, 6000)" in source
