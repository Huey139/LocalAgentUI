from __future__ import annotations

import asyncio
import sqlite3

from backend.db.migrations import v013_persistent_workflow_orchestration


def test_v013_migration_creates_workflow_run_step_and_event_tables():
    conn = sqlite3.connect(":memory:")
    conn.executescript("""
    CREATE TABLE sys_projects(id TEXT PRIMARY KEY);
    CREATE TABLE sys_project_execution_runs(id TEXT PRIMARY KEY);
    """)
    conn.executescript(v013_persistent_workflow_orchestration.load_sql())
    names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"sys_workflow_runs", "sys_workflow_steps", "sys_workflow_events"}.issubset(names)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(sys_workflow_runs)")}
    assert {"project_id", "conversation_id", "execution_run_id", "status", "current_step", "state_json"}.issubset(columns)


def test_only_one_active_workflow_per_project():
    conn = sqlite3.connect(":memory:")
    conn.executescript("""
    CREATE TABLE sys_projects(id TEXT PRIMARY KEY);
    CREATE TABLE sys_project_execution_runs(id TEXT PRIMARY KEY);
    INSERT INTO sys_projects VALUES('p');
    """)
    conn.executescript(v013_persistent_workflow_orchestration.load_sql())
    conn.execute("INSERT INTO sys_workflow_runs(id,project_id,created_at,updated_at) VALUES('w1','p','t','t')")
    try:
        conn.execute("INSERT INTO sys_workflow_runs(id,project_id,created_at,updated_at) VALUES('w2','p','t','t')")
    except sqlite3.IntegrityError:
        pass
    else:
        raise AssertionError("A project must not have two active workflow runs.")


def test_start_or_resume_reuses_active_workflow_and_records_history(tmp_path, monkeypatch):
    from backend import database
    from backend.orchestration import project_orchestrator as orchestrator

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "workflow.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('p','Workflow test',?,?)", (stamp, stamp))

    calls = []

    async def fake_start(project_id, reassign_all=False):
        calls.append((project_id, reassign_all))
        return {
            "success": True,
            "already_running": len(calls) > 1,
            "run": {"id": None},
            "assignment": {"assigned": []},
            "first_dispatch": {"advanced": False, "reason": "No ready task"},
            "next_action": "resolve_unassigned_or_blocked_tasks",
        }

    monkeypatch.setattr(orchestrator, "start_project_execution", fake_start)
    first = asyncio.run(orchestrator.start_or_resume_project_workflow("p", {"conversation_id": "chat-1", "reassign_all": True}))
    second = asyncio.run(orchestrator.start_or_resume_project_workflow("p", {"conversation_id": "chat-1", "reassign_all": True}))

    assert first["success"] is True
    assert second["resumed"] is True
    assert calls == [("p", True), ("p", True)]
    with database.connect() as conn:
        runs = conn.execute("SELECT COUNT(*) FROM sys_workflow_runs WHERE project_id='p'").fetchone()[0]
        events = conn.execute("SELECT COUNT(*) FROM sys_workflow_events").fetchone()[0]
        steps = conn.execute("SELECT COUNT(*) FROM sys_workflow_steps").fetchone()[0]
    assert runs == 1
    assert events >= 2
    assert steps >= 3


def test_main_agent_exposes_workflow_start_tool_for_explicit_start_requests():
    from backend.main import _management_tool_schemas, _needs_management_tools, _needs_management_mutations

    request = "开始安排本项目，并开始做"
    assert _needs_management_tools(request) is True
    assert _needs_management_mutations(request) is True
    assert _needs_management_tools("Start the project and begin execution") is True
    assert _needs_management_mutations("Start the project and begin execution") is True
    names = {item["function"]["name"] for item in _management_tool_schemas(include_mutations=True)}
    assert "start_or_resume_project_execution" in names


def test_existing_project_replan_requests_keep_mutation_tools_available():
    from backend.main import _is_project_orchestration_request, _management_tool_schemas, _needs_management_mutations

    request = "重新制定所有task和agent分配，然后开始项目执行"
    assert _is_project_orchestration_request("project-1", request) is True
    assert _needs_management_mutations(request) is True
    names = {item["function"]["name"] for item in _management_tool_schemas(include_mutations=True)}
    assert {"create_project_task_plan", "start_or_resume_project_execution"}.issubset(names)


def test_bound_project_chat_always_exposes_project_read_tools_for_short_followups():
    from backend.main import _should_enable_management_tools

    assert _should_enable_management_tools(
        "project-1", discovery_mode=False, user_text="当前哪个 Agent 在执行 Task？",
        task_decomposition_mode=False, direct_project_creation=False,
        conversation_intent="general_conversation",
    ) is True
    assert _should_enable_management_tools(
        None, discovery_mode=False, user_text="当前哪个 Agent 在执行 Task？",
        task_decomposition_mode=False, direct_project_creation=False,
        conversation_intent="general_conversation",
    ) is False
    assert _should_enable_management_tools(
        "project-1", discovery_mode=True, user_text="查看项目任务",
        task_decomposition_mode=False, direct_project_creation=False,
        conversation_intent="existing_project_inquiry",
    ) is False


def test_waiting_review_workflow_resumes_after_all_task_qa_gates_are_resolved(tmp_path, monkeypatch):
    import asyncio
    from backend import database
    from backend.orchestration import project_orchestrator as orchestrator

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "qa-resume.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('p','QA Resume',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,status,qa_required,qa_status,created_at,updated_at) VALUES('t','p','Task','completed',1,'passed',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_project_execution_runs(id,project_id,status,started_at,initiated_by) VALUES('new-run','p','active',?,'main_agent')", (stamp,))
        conn.execute("INSERT INTO sys_workflow_runs(id,project_id,status,current_step,initiated_by,request_summary,state_json,created_at,updated_at) VALUES('wf','p','waiting_review','task_qa_pending','main_agent','QA pending','{}',?,?)", (stamp, stamp))
    monkeypatch.setattr(orchestrator, "project_data_readiness", lambda _pid: {"status": "ready"})
    async def start(_project_id, reassign_all=False):
        return {"success": True, "run": {"id": "new-run"}, "first_dispatch": {"queued": True}, "next_action": "continue_project_execution"}
    monkeypatch.setattr(orchestrator, "start_project_execution", start)

    result = asyncio.run(orchestrator.start_or_resume_project_workflow("p", {"conversation_id": "chat"}))
    assert result["success"] is True and result["resumed"] is True
    assert result["next_action"] == "continue_project_execution"
    assert result["workflow"]["workflow"]["status"] == "active"
