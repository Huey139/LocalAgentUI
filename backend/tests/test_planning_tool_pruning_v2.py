import json

from backend.prompts.compact_profiles import (
    PLANNING_TOOL_NAMES,
    plan_was_saved,
    select_planning_tools,
    slim_tool_result_for_model,
)


def _schema(name):
    return {"type": "function", "function": {"name": name, "description": "x" * 200, "parameters": {"type": "object"}}}


ALL_TOOLS = [
    "list_recent_chats", "search_chat_history", "get_chat_history", "bind_business_context", "delegate_to_specialist",
    "discover_global_resources", "get_project_data_readiness", "list_projects", "list_project_proposals", "create_project",
    "propose_project_knowledge", "get_project_orchestration_context", "list_project_tasks", "list_available_agents",
    "create_project_task_plan", "create_project_task", "add_task_dependency", "assign_task_agent", "update_project_task",
    "start_or_resume_project_execution",
]


def _names(schemas):
    return {item["function"]["name"] for item in schemas}


def test_planning_turn_keeps_only_orchestration_tools():
    picked = select_planning_tools([_schema(n) for n in ALL_TOOLS])
    assert _names(picked) == set(ALL_TOOLS) & PLANNING_TOOL_NAMES
    assert "search_chat_history" not in _names(picked)
    assert "delegate_to_specialist" not in _names(picked)
    assert "start_or_resume_project_execution" in _names(picked)


def test_plan_write_tools_disappear_after_plan_is_saved():
    picked = select_planning_tools([_schema(n) for n in ALL_TOOLS], plan_saved=True)
    names = _names(picked)
    assert not names & {"create_project_task_plan", "create_project_task", "add_task_dependency"}
    assert "start_or_resume_project_execution" in names
    assert "list_project_tasks" in names


def test_non_project_tool_set_is_left_untouched():
    schemas = [_schema(n) for n in ("list_recent_chats", "search_chat_history", "read_file")]
    assert select_planning_tools(schemas) == schemas


def test_plan_was_saved_requires_a_successful_plan_result():
    ok = {"role": "tool", "content": json.dumps({"success": True, "tool": "create_project_task_plan", "result": {}})}
    failed = {"role": "tool", "content": json.dumps({"success": False, "tool": "create_project_task_plan"})}
    other = {"role": "tool", "content": json.dumps({"success": True, "tool": "list_project_tasks"})}
    assert plan_was_saved([ok]) is True
    assert plan_was_saved([failed, other, {"role": "user", "content": "x"}, {"role": "tool", "content": "not json"}]) is False


def _tasks_result():
    tasks = []
    for index in range(12):
        tasks.append({"id": f"old-{index}", "project_id": "p", "name": f"旧任务{index}", "status": "cancelled",
                      "description": "d" * 300, "deliverables_json": "[]", "required_tools_json": "[]"})
    for index in range(4):
        tasks.append({"id": f"new-{index}", "project_id": "p", "name": f"新任务{index}", "status": "not_started",
                      "priority": "high", "description": "d" * 300, "completion_criteria": "c" * 50,
                      "deliverables_json": "[\"x\"]", "required_tools_json": "[\"y\"]", "assigned_agent": None})
    return json.dumps({"success": True, "tool": "list_project_tasks",
                       "result": {"success": True, "project_id": "p", "count": len(tasks), "tasks": tasks}}, ensure_ascii=False)


def test_task_list_drops_cancelled_only_when_asked_and_clips_fields():
    raw = _tasks_result()
    slim = json.loads(slim_tool_result_for_model(raw, drop_cancelled_tasks=True))
    result = slim["result"]
    assert result["count"] == 4 and result["cancelled_omitted"] == 12
    assert all(task["status"] != "cancelled" for task in result["tasks"])
    assert all(len(task["description"]) <= 161 for task in result["tasks"])
    assert "deliverables_json" not in result["tasks"][0]
    assert len(json.dumps(slim, ensure_ascii=False)) < len(raw) / 3
    kept = json.loads(slim_tool_result_for_model(raw, drop_cancelled_tasks=False))["result"]
    assert kept["count"] == 16 and "cancelled_omitted" not in kept


def _start_result():
    events = [{"id": f"e{i}", "workflow_run_id": "w", "event_type": f"workflow.step{i}", "actor_type": "system",
               "created_at": f"2026-12-11T06:5{9 - i}:00+00:00", "details": {"blob": "z" * 400}} for i in range(9)]
    steps = [{"id": "s1", "step_key": "validate_governance", "status": "completed", "error_message": "",
              "input": {"a": "q" * 300}, "output": {"authorised": True}}]
    inner = {
        "success": True, "resumed": True, "next_action": "continue_project_execution",
        "workflow": {"project_id": "p", "workflow": {"id": "w", "status": "active", "current_step": "specialist_dispatch_queued",
                                                      "execution_run_id": "r", "state": "s" * 1500},
                     "steps": steps, "events": events},
        "execution": {"success": True, "already_running": True,
                      "run": {"id": "r", "status": "active", "started_at": "t", "metadata_json": "m" * 300},
                      "assignment": {"assigned": [{"task_id": "a", "agent_id": "x", "status": "kept_existing"}] * 8,
                                     "unresolved": [{"task_id": "b", "reason": "No enabled Specialist"}]},
                      "dispatch_status": "queued", "next_action": "wait"},
        "data_readiness": {"status": "missing", "requirements": [{"requirement_json": "r" * 800}] * 3,
                           "resources": [], "available_resource_count": 0},
        "data_readiness_warning": "Some data requirements are incomplete.",
    }
    return json.dumps({"success": True, "tool": "start_or_resume_project_execution", "result": inner}, ensure_ascii=False)


def test_start_result_keeps_facts_and_drops_history():
    raw = _start_result()
    assert len(raw) > 8000
    slimmed = slim_tool_result_for_model(raw)
    assert len(slimmed) < 2500
    result = json.loads(slimmed)["result"]
    assert result["resumed"] is True and result["next_action"] == "continue_project_execution"
    assert result["workflow"]["current_step"] == "specialist_dispatch_queued"
    assert result["execution"]["already_running"] is True
    assert result["execution"]["assigned_count"] == 8
    assert result["execution"]["assigned_by_status"] == {"kept_existing": 8}
    assert result["execution"]["unresolved"][0]["reason"] == "No enabled Specialist"
    assert len(result["recent_events"]) == 3 and result["events_omitted"] == 6
    assert result["data_readiness"] == {"status": "missing", "requirement_count": 3, "available_resource_count": 0}
    assert "events" not in result["workflow"]


def test_small_unknown_and_invalid_results_pass_through_unchanged():
    small = json.dumps({"success": True, "tool": "list_project_tasks", "result": {"tasks": []}})
    assert slim_tool_result_for_model(small, drop_cancelled_tasks=True) == small
    other = json.dumps({"success": True, "tool": "get_project_orchestration_context", "result": {"x": "y" * 4000}})
    assert slim_tool_result_for_model(other) == other
    assert slim_tool_result_for_model("not json " * 400) == "not json " * 400


def test_main_loop_wires_pruning_slimming_and_tool_token_estimate():
    from pathlib import Path
    source = (Path(__file__).resolve().parents[1] / "main.py").read_text(encoding="utf-8")
    assert "select_planning_tools(" in source and "plan_was_saved(model_messages)" in source
    assert "slim_tool_result_for_model(" in source
    assert "+ tool_schema_tokens" in source
