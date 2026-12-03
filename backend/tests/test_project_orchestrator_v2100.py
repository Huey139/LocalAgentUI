from __future__ import annotations

import json
import sqlite3

from backend.db.migrations import v012_autonomous_project_execution


def test_v012_migration_creates_durable_execution_tables():
    conn = sqlite3.connect(":memory:")
    conn.execute("PRAGMA foreign_keys=ON")
    # Minimal referenced tables allow the migration to be tested in isolation.
    conn.executescript("""
    CREATE TABLE sys_projects(id TEXT PRIMARY KEY);
    CREATE TABLE sys_tasks(id TEXT PRIMARY KEY);
    CREATE TABLE sys_agents(id TEXT PRIMARY KEY);
    CREATE TABLE sys_task_executions(id TEXT PRIMARY KEY);
    """)
    conn.executescript(v012_autonomous_project_execution.load_sql())
    names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "sys_project_execution_runs" in names
    assert "sys_task_execution_results" in names
    columns = {row[1] for row in conn.execute("PRAGMA table_info(sys_task_execution_results)")}
    assert {"execution_id", "result_text", "result_json", "review_status", "review_comment"}.issubset(columns)


def test_execution_result_schema_rejects_invalid_review_status():
    conn = sqlite3.connect(":memory:")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript("""
    CREATE TABLE sys_projects(id TEXT PRIMARY KEY);
    CREATE TABLE sys_tasks(id TEXT PRIMARY KEY);
    CREATE TABLE sys_agents(id TEXT PRIMARY KEY);
    CREATE TABLE sys_task_executions(id TEXT PRIMARY KEY);
    """)
    conn.executescript(v012_autonomous_project_execution.load_sql())
    conn.execute("INSERT INTO sys_projects VALUES('p')")
    conn.execute("INSERT INTO sys_tasks VALUES('t')")
    conn.execute("INSERT INTO sys_task_executions VALUES('e')")
    try:
        conn.execute("INSERT INTO sys_task_execution_results(id,execution_id,task_id,project_id,review_status,created_at) VALUES('r','e','t','p','unknown','now')")
    except sqlite3.IntegrityError:
        pass
    else:
        raise AssertionError("Invalid review status must be rejected by the database constraint")


def test_ready_task_discovery_respects_finish_to_start_dependencies(tmp_path, monkeypatch):
    from backend import database
    from backend.orchestration.project_orchestrator import _ready_tasks

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "orchestration.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute(
            "INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('p','Project',?,?)",
            (stamp, stamp),
        )
        conn.execute(
            "INSERT INTO sys_tasks(id,project_id,name,completion_criteria,created_at,updated_at) VALUES('t1','p','First','done',?,?)",
            (stamp, stamp),
        )
        conn.execute(
            "INSERT INTO sys_tasks(id,project_id,name,completion_criteria,created_at,updated_at) VALUES('t2','p','Second','done',?,?)",
            (stamp, stamp),
        )
        conn.execute(
            "INSERT INTO sys_task_dependencies(id,task_id,depends_on_task_id,created_at) VALUES('d','t2','t1',?)",
            (stamp,),
        )
        ready_before = _ready_tasks(conn, "p")
        assert [item["id"] for item in ready_before] == ["t1"]
        conn.execute("UPDATE sys_tasks SET status='completed' WHERE id='t1'")
        ready_after = _ready_tasks(conn, "p")
        assert [item["id"] for item in ready_after] == ["t2"]


def test_startup_recovery_marks_interrupted_attempt_and_releases_agent(tmp_path, monkeypatch):
    from backend import database
    from backend.orchestration.project_orchestrator import recover_interrupted_executions

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "recovery.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        agent_id = conn.execute("SELECT id FROM sys_agents LIMIT 1").fetchone()[0]
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('p','Project',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,status,retry_count,created_at,updated_at) VALUES('t','p','Task','in_progress',0,?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_task_executions(id,task_id,agent_id,attempt_number,execution_status,started_at) VALUES('e','t',?,1,'running',?)", (agent_id, stamp))
        conn.execute("UPDATE sys_agents SET status='working' WHERE id=?", (agent_id,))
    result = recover_interrupted_executions()
    assert result == {"recovered": 1, "blocked": 0}
    with database.connect() as conn:
        execution = conn.execute("SELECT execution_status FROM sys_task_executions WHERE id='e'").fetchone()
        task = conn.execute("SELECT status,retry_count FROM sys_tasks WHERE id='t'").fetchone()
        agent = conn.execute("SELECT status FROM sys_agents WHERE id=?", (agent_id,)).fetchone()
    assert execution["execution_status"] == "interrupted"
    assert task["status"] == "rework_required" and task["retry_count"] == 1
    assert agent["status"] == "available"


def test_auto_assignment_maps_runtime_agent_to_database_agent_id(tmp_path, monkeypatch):
    from backend import database
    from backend.orchestration import project_orchestrator as orchestrator

    class RegistryStub:
        def list_agents(self):
            return [{"agent_id": "developer", "display_name": "Developer", "model": "local-model", "enabled": True, "capabilities": ["software_engineering"], "effective_tools": ["workspace_read"]}]

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "assignment.db")
    database.initialize_database()
    monkeypatch.setattr(orchestrator, "_agent_registry", lambda: RegistryStub())
    monkeypatch.setattr(orchestrator, "_require_authorized", lambda _project_id: None)
    stamp = database.now_iso()
    with database.connect() as conn:
        agent = conn.execute("SELECT id FROM sys_agents WHERE role='developer'").fetchone()
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('p','Project',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,required_capabilities_json,created_at,updated_at) VALUES('t','p','Build feature','[\"software_engineering\"]',?,?)", (stamp, stamp))
    result = orchestrator.plan_task_assignments("p", orchestrator.AssignmentPlanPayload())
    assert result["assigned"][0]["agent_id"] == "developer"
    with database.connect() as conn:
        assignment = conn.execute("SELECT agent_id FROM sys_task_assignments WHERE task_id='t'").fetchone()
    assert assignment["agent_id"] == agent["id"]


def test_review_accept_completes_task_and_unlocks_dependency(tmp_path, monkeypatch):
    from backend import database
    from backend.orchestration import project_orchestrator as orchestrator

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "review.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        agent_id = conn.execute("SELECT id FROM sys_agents LIMIT 1").fetchone()[0]
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('p','Project',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,status,completion_criteria,created_at,updated_at) VALUES('t1','p','First','under_review','Provide a result',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,completion_criteria,created_at,updated_at) VALUES('t2','p','Second','done',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_task_dependencies(id,task_id,depends_on_task_id,created_at) VALUES('d','t2','t1',?)", (stamp,))
        conn.execute("INSERT INTO sys_task_executions(id,task_id,agent_id,attempt_number,execution_status,started_at,completed_at) VALUES('e','t1',?,1,'succeeded',?,?)", (agent_id, stamp, stamp))
        conn.execute("INSERT INTO sys_task_execution_results(id,execution_id,task_id,project_id,agent_id,result_text,created_at) VALUES('r','e','t1','p',?,'Completed output',?)", (agent_id, stamp))
    reviewed = orchestrator.review_task_result("t1", orchestrator.ReviewPayload(decision="accept", comment="Meets criteria"))
    assert reviewed["task_status"] == "completed"
    with database.connect() as conn:
        task = conn.execute("SELECT status FROM sys_tasks WHERE id='t1'").fetchone()
        next_ready = orchestrator._ready_tasks(conn, "p")
    assert task["status"] == "completed"
    assert [item["id"] for item in next_ready] == ["t2"]
