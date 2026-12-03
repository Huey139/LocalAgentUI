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

    async def fake_start(project_id):
        calls.append(project_id)
        return {
            "success": True,
            "already_running": len(calls) > 1,
            "run": {"id": None},
            "assignment": {"assigned": []},
            "first_dispatch": {"advanced": False, "reason": "No ready task"},
            "next_action": "resolve_unassigned_or_blocked_tasks",
        }

    monkeypatch.setattr(orchestrator, "start_project_execution", fake_start)
    first = asyncio.run(orchestrator.start_or_resume_project_workflow("p", {"conversation_id": "chat-1"}))
    second = asyncio.run(orchestrator.start_or_resume_project_workflow("p", {"conversation_id": "chat-1"}))

    assert first["success"] is True
    assert second["resumed"] is True
    assert len(calls) == 2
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
