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
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,status,completion_criteria,qa_required,qa_status,created_at,updated_at) VALUES('t1','p','First','under_review','Provide a result',0,'not_required',?,?)", (stamp, stamp))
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


def test_successful_specialist_result_is_internally_accepted_without_owner_review(tmp_path, monkeypatch):
    from backend import database
    from backend.orchestration.project_orchestrator import _auto_review_successful_task

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "automatic-task-review.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        project_id = "auto-review-project"
        task_id = "auto-review-task"
        agent_id = conn.execute("SELECT id FROM sys_agents LIMIT 1").fetchone()[0]
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES(?,?,?,?)", (project_id, "Auto Review", stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,status,completion_criteria,qa_required,qa_status,created_at,updated_at) VALUES(?,?,?,'under_review',?,0,'not_required',?,?)", (task_id, project_id, "Build report", "Excel workbook is generated", stamp, stamp))
        conn.execute("INSERT INTO sys_task_executions(id,task_id,agent_id,attempt_number,execution_status,started_at,completed_at) VALUES(?,?,?,1,'succeeded',?,?)", ("auto-review-exec", task_id, agent_id, stamp, stamp))
        conn.execute("INSERT INTO sys_task_execution_results(id,execution_id,task_id,project_id,agent_id,dispatch_id,result_text,result_json,review_status,created_at) VALUES(?,?,?,?,?,?,?,?, 'pending',?)", ("auto-review-result", "auto-review-exec", task_id, project_id, agent_id, "dispatch-1", "Workbook generated and verified.", '{"success":true}', stamp))
    outcome = _auto_review_successful_task(task_id, {"result": {"content": "Workbook generated and verified."}})
    assert outcome["accepted"] is True
    with database.connect() as conn:
        task = conn.execute("SELECT status FROM sys_tasks WHERE id=?", (task_id,)).fetchone()
        result = conn.execute("SELECT review_status FROM sys_task_execution_results WHERE id='auto-review-result'").fetchone()
        audit = conn.execute("SELECT actor_type,action FROM sys_activity_logs WHERE task_id=? ORDER BY created_at DESC LIMIT 1", (task_id,)).fetchone()
    assert task["status"] == "completed"
    assert result["review_status"] == "accepted"
    assert audit["actor_type"] == "main_agent"
    assert audit["action"] == "task.result_auto_accepted"


def test_execution_start_queues_background_dispatch_without_waiting_for_specialist(tmp_path, monkeypatch):
    import asyncio
    from backend import database
    from backend.orchestration import project_orchestrator as orchestrator

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "queued-execution.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,status,created_at,updated_at) VALUES('p','Queued Project','planning',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_project_lifecycle(id,project_id,lifecycle_status,created_at,updated_at) VALUES('l','p','formal_project_approved',?,?)", (stamp, stamp))
    monkeypatch.setattr(orchestrator, "is_project_execution_authorized", lambda _project_id: True)
    monkeypatch.setattr(orchestrator, "plan_task_assignments", lambda *_args, **_kwargs: {"assigned": [], "unresolved": []})
    scheduled = []
    monkeypatch.setattr(orchestrator, "_schedule_execution_worker", lambda project_id: scheduled.append(project_id))

    result = asyncio.run(orchestrator.start_project_execution("p"))
    assert result["success"] is True
    assert result["dispatch_status"] == "queued"
    assert result["first_dispatch"]["queued"] is True
    assert result["first_dispatch"]["advanced"] is False
    # call_soon executes after the request coroutine yields back to the loop.
    async def flush_loop():
        await asyncio.sleep(0)
    asyncio.run(flush_loop())
    assert scheduled == ["p"]


def test_v021_backfills_parent_links_only_when_project_has_no_dependency_graph(tmp_path, monkeypatch):
    from backend import database
    from backend.db.migrations import v021_backfill_parent_task_dependencies

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "parent-link-backfill.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('p1','Legacy hierarchy',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,completion_criteria,created_at,updated_at) VALUES('parent','p1','Parent','Done',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,parent_task_id,name,completion_criteria,created_at,updated_at) VALUES('child','p1','parent','Child','Done',?,?)", (stamp, stamp))
        conn.executescript(v021_backfill_parent_task_dependencies.load_sql())
        edges = conn.execute("SELECT task_id,depends_on_task_id FROM sys_task_dependencies WHERE task_id='child'").fetchall()
    assert [(row["task_id"], row["depends_on_task_id"]) for row in edges] == [("child", "parent")]


def test_startup_requeues_persisted_active_project_execution_runs(tmp_path, monkeypatch):
    from backend import database
    from backend.orchestration import project_orchestrator as orchestrator

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "resume-workers.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('p1','Resume Project',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_project_execution_runs(id,project_id,status,started_at,initiated_by) VALUES('run1','p1','active',?,'main_agent')", (stamp,))
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('p2','Completed Project',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_project_execution_runs(id,project_id,status,started_at,initiated_by) VALUES('run2','p2','completed',?,'main_agent')", (stamp,))
    scheduled = []
    monkeypatch.setattr(orchestrator, "_schedule_execution_worker", lambda project_id: scheduled.append(project_id) or True)
    assert orchestrator.resume_active_project_executions() == 1
    assert scheduled == ["p1"]


def test_execution_start_existing_orchestration_context_initializes_timestamp_and_reassigns(tmp_path, monkeypatch):
    import asyncio
    from backend import database
    from backend.orchestration import project_orchestrator as orchestrator

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "existing-context.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,status,created_at,updated_at) VALUES('p','Existing Context Project','planning',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_project_lifecycle(id,project_id,lifecycle_status,created_at,updated_at) VALUES('l','p','formal_project_approved',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_project_orchestration_contexts(id,project_id,context_version,context_summary_json,decisions_json,created_at,updated_at) VALUES('ctx','p',1,'{}','[]',?,?)", (stamp, stamp))

    monkeypatch.setattr(orchestrator, "is_project_execution_authorized", lambda _project_id: True)
    assignment_payloads = []
    monkeypatch.setattr(orchestrator, "plan_task_assignments", lambda _pid, payload: assignment_payloads.append(payload) or {"assigned": [], "unresolved": []})
    monkeypatch.setattr(orchestrator, "_schedule_execution_worker", lambda _project_id: True)

    result = asyncio.run(orchestrator.start_project_execution("p", reassign_all=True))

    assert result["success"] is True
    assert len(assignment_payloads) == 1
    assert assignment_payloads[0].overwrite_existing is True
    with database.connect() as conn:
        context = conn.execute("SELECT context_summary_json,updated_at FROM sys_project_orchestration_contexts WHERE id='ctx'").fetchone()
        run = conn.execute("SELECT status FROM sys_project_execution_runs WHERE project_id='p'").fetchone()
    assert context["updated_at"]
    assert '"project_id": "p"' in context["context_summary_json"]
    assert run["status"] == "active"


def test_worker_pauses_run_when_no_specialist_assignment_exists(tmp_path, monkeypatch):
    import asyncio
    from backend import database
    from backend.orchestration import project_orchestrator as orchestrator

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "unassigned-worker.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('p','Unassigned',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,completion_criteria,created_at,updated_at) VALUES('t','p','Task','Deliver output',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_project_execution_runs(id,project_id,status,started_at,initiated_by) VALUES('run','p','active',?,'main_agent')", (stamp,))
        conn.execute("INSERT INTO sys_workflow_runs(id,project_id,status,current_step,initiated_by,request_summary,state_json,created_at,updated_at) VALUES('wf','p','active','specialist_dispatch_queued','main_agent','start','{}',?,?)", (stamp, stamp))

    monkeypatch.setattr(orchestrator, "plan_task_assignments", lambda *_a, **_k: {"assigned": [], "unresolved": [{"task_id": "t", "reason": "no capable agent"}]})
    async def no_advance(_project_id):
        return {"success": False, "advanced": False, "reason": "No dependency-ready task with an active primary Specialist assignment is available."}
    monkeypatch.setattr(orchestrator, "advance_project_execution", no_advance)
    asyncio.run(orchestrator._run_execution_worker("p"))

    with database.connect() as conn:
        run = conn.execute("SELECT status,summary,metadata_json FROM sys_project_execution_runs WHERE id='run'").fetchone()
        workflow = conn.execute("SELECT status,current_step FROM sys_workflow_runs WHERE id='wf'").fetchone()
        project = conn.execute("SELECT status FROM sys_projects WHERE id='p'").fetchone()
    assert run["status"] == "paused"
    assert "paused" in run["summary"].lower()
    assert json.loads(run["metadata_json"])["worker_state"] == "waiting_for_assignment_or_dependency"
    assert workflow["status"] == "paused"
    assert workflow["current_step"] == "awaiting_assignment_or_dependency"
    assert project["status"] == "on_hold"


def test_start_retires_stale_active_run_before_creating_new_run(tmp_path, monkeypatch):
    import asyncio
    from backend import database
    from backend.orchestration import project_orchestrator as orchestrator

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "stale-run.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,status,created_at,updated_at) VALUES('p','Stale','planning',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_project_lifecycle(id,project_id,lifecycle_status,created_at,updated_at) VALUES('life','p','formal_project_approved',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_project_execution_runs(id,project_id,status,started_at,initiated_by) VALUES('old-run','p','active',?,'main_agent')", (stamp,))
    monkeypatch.setattr(orchestrator, "is_project_execution_authorized", lambda _pid: True)
    monkeypatch.setattr(orchestrator, "plan_task_assignments", lambda *_a, **_k: {"assigned": [], "unresolved": []})
    scheduled = []
    monkeypatch.setattr(orchestrator, "_schedule_execution_worker", lambda pid: scheduled.append(pid) or True)

    result = asyncio.run(orchestrator.start_project_execution("p"))
    with database.connect() as conn:
        old = conn.execute("SELECT status,summary FROM sys_project_execution_runs WHERE id='old-run'").fetchone()
        runs = conn.execute("SELECT id,status FROM sys_project_execution_runs WHERE project_id='p'").fetchall()
    assert old["status"] == "failed"
    assert "stale Active Run" in old["summary"]
    assert len(runs) == 2 and next(row["status"] for row in runs if row["id"] != "old-run") == "active"
    assert result["already_running"] is False
    assert scheduled == ["p"]


def test_worker_pauses_run_at_independent_task_qa_boundary(tmp_path, monkeypatch):
    import asyncio
    from backend import database
    from backend.orchestration import project_orchestrator as orchestrator

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "qa-boundary.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,status,created_at,updated_at) VALUES('p','QA boundary','active',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,status,completion_criteria,qa_required,qa_status,created_at,updated_at) VALUES('t','p','Build workbook','under_review','Workbook created',1,'pending',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_project_execution_runs(id,project_id,status,started_at,initiated_by) VALUES('run','p','active',?,'main_agent')", (stamp,))
        conn.execute("INSERT INTO sys_workflow_runs(id,project_id,status,current_step,initiated_by,request_summary,state_json,created_at,updated_at) VALUES('wf','p','active','specialist_dispatch_queued','main_agent','start','{}',?,?)", (stamp, stamp))

    monkeypatch.setattr(orchestrator, "plan_task_assignments", lambda *_a, **_k: {"assigned": [{"task_id": "t", "agent_id": "excel_specialist"}], "unresolved": []})
    async def qa_pending(_project_id):
        return {"success": False, "advanced": True, "task_id": "t", "next_action": "task_level_qa_required"}
    async def blocked_qa(_task_id, _execution):
        return {"decision": "blocked", "summary": "QA evidence is unavailable."}
    monkeypatch.setattr(orchestrator, "advance_project_execution", qa_pending)
    monkeypatch.setattr(orchestrator, "_run_independent_task_qa", blocked_qa)
    asyncio.run(orchestrator._run_execution_worker("p"))

    with database.connect() as conn:
        run = conn.execute("SELECT status,metadata_json FROM sys_project_execution_runs WHERE id='run'").fetchone()
        workflow = conn.execute("SELECT status,current_step FROM sys_workflow_runs WHERE id='wf'").fetchone()
        project = conn.execute("SELECT status FROM sys_projects WHERE id='p'").fetchone()
    assert run["status"] == "paused"
    assert json.loads(run["metadata_json"])["worker_state"] == "waiting_for_qa_resolution"
    assert workflow["status"] == "waiting_review"
    assert workflow["current_step"] == "task_qa_pending"
    assert project["status"] == "on_hold"


def test_assignment_normalises_legacy_capability_labels_to_real_agent_capabilities(tmp_path, monkeypatch):
    from backend import database
    from backend.orchestration import project_orchestrator as orchestrator

    class RegistryStub:
        def list_agents(self):
            return [
                {"agent_id": "data_analyst", "display_name": "Data Analyst", "model": "local-model", "enabled": True,
                 "capabilities": ["data_analysis", "data_cleaning", "data_export"], "effective_tools": ["workspace_modify"]},
                {"agent_id": "excel_specialist", "display_name": "Excel Specialist", "model": "local-model", "enabled": True,
                 "capabilities": ["excel_processing"], "effective_tools": ["excel_create_workbook", "excel_inspect_workbook"]},
                {"agent_id": "qa_agent", "display_name": "QA Agent", "model": "local-model", "enabled": True,
                 "capabilities": ["quality_assurance"], "effective_tools": ["excel_inspect_workbook"]},
            ]

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "legacy-capabilities.db")
    database.initialize_database()
    monkeypatch.setattr(orchestrator, "_agent_registry", lambda: RegistryStub())
    monkeypatch.setattr(orchestrator, "_require_authorized", lambda _pid: None)
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('p','Legacy labels',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,required_capabilities_json,required_tools_json,created_at,updated_at) VALUES('data','p','Generate data','[\"data_generation\",\"random_number\"]','[]',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,required_capabilities_json,required_tools_json,created_at,updated_at) VALUES('excel','p','Create workbook','[\"excel_creation\",\"openpyxl\"]','[\"excel_create_workbook\"]',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,required_capabilities_json,required_tools_json,created_at,updated_at) VALUES('qa','p','Validate workbook','[\"data_validation\",\"quality_check\"]','[\"excel_inspect_workbook\"]',?,?)", (stamp, stamp))
    result = orchestrator.plan_task_assignments("p", orchestrator.AssignmentPlanPayload())
    assigned = {item["task_id"]: item["agent_id"] for item in result["assigned"]}
    assert assigned == {"data": "data_analyst", "excel": "excel_specialist", "qa": "qa_agent"}
    assert result["unresolved"] == []


def test_independent_qa_agent_pass_persists_review_and_completes_task(tmp_path, monkeypatch):
    import asyncio
    import json
    from types import SimpleNamespace
    from backend import database
    from backend.orchestration import project_orchestrator as orchestrator

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "qa-agent-pass.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('p','QA Project',?,?)", (stamp, stamp))
        qa_db_id = conn.execute("SELECT id FROM sys_agents WHERE role='qa_agent' LIMIT 1").fetchone()[0]
        analyst_db_id = conn.execute("SELECT id FROM sys_agents WHERE role='data_analyst' LIMIT 1").fetchone()[0]
        conn.execute("UPDATE sys_agents SET status='available' WHERE id=?", (qa_db_id,))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,status,completion_criteria,qa_required,qa_status,deliverables_json,created_at,updated_at) VALUES('t','p','Build workbook','under_review','Workbook has valid sheets',1,'pending','[\"workbook.xlsx\"]',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_task_execution_contexts(id,project_id,task_id,context_version,context_payload_json,created_at,updated_at) VALUES('spec-ctx','p','t',1,'{}',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_task_execution_jobs(id,project_id,task_id,execution_id,context_id,assigned_agent_id,status,attempt_number,created_at,started_at,completed_at,output_artifacts_json) VALUES('spec-job','p','t','spec-exec','spec-ctx',?,'succeeded',1,?,?,?,'[]')", (analyst_db_id, stamp, stamp, stamp))
        conn.execute("INSERT INTO sys_task_executions(id,task_id,agent_id,attempt_number,execution_status,started_at,completed_at,execution_job_id,context_id) VALUES('spec-exec','t',?,1,'succeeded',?,?,'spec-job','spec-ctx')", (analyst_db_id, stamp, stamp))
        conn.execute("INSERT INTO sys_task_execution_results(id,execution_id,task_id,project_id,agent_id,result_text,result_json,created_at) VALUES('spec-result','spec-exec','t','p',?,'Workbook created','{}',?)", (analyst_db_id, stamp))

    class RegistryStub:
        def get(self, agent_id):
            return SimpleNamespace(agent_id=agent_id, enabled=True, model='qa-test-model') if agent_id == 'qa_agent' else None
    class DispatcherStub:
        def __init__(self, *_args, **_kwargs): pass
        async def dispatch(self, **_kwargs):
            return {"success": True, "content": json.dumps({"decision":"pass","summary":"Workbook verified","findings":[],"evidence":["Raw Data sheet present","Summary totals verified"]})}

    # V2.21.1.0: QA needs a deliverable to check and a tool trace that opened it.
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path / "ws"))
    artifacts = orchestrator._project_artifact_dir("p")
    artifacts.mkdir(parents=True)
    (artifacts / "workbook.xlsx").write_bytes(b"not empty")
    monkeypatch.setattr(orchestrator, "load_qa_trace", lambda _conn, _job: [
        {"name": "excel_inspect_workbook", "arguments": '{"filename": "workbook.xlsx"}', "result": '{"success": true, "sheets": ["Raw Data", "Summary"]}', "success": True}])
    monkeypatch.setattr(orchestrator, "_agent_registry", lambda: RegistryStub())
    monkeypatch.setattr(orchestrator, "AgentDispatcher", DispatcherStub)
    result = asyncio.run(orchestrator._run_independent_task_qa("t", {"execution_id":"spec-exec","execution_job_id":"spec-job"}))
    assert result["decision"] == "pass"
    with database.connect() as conn:
        task = conn.execute("SELECT status,qa_status FROM sys_tasks WHERE id='t'").fetchone()
        qa_job = conn.execute("SELECT status FROM sys_task_execution_jobs WHERE id=?", (result["qa_job_id"],)).fetchone()
        qa_review = conn.execute("SELECT status,reviewer_agent_id FROM sys_task_quality_reviews WHERE task_id='t'").fetchone()
        specialist_result = conn.execute("SELECT review_status FROM sys_task_execution_results WHERE id='spec-result'").fetchone()
    assert task["status"] == "completed" and task["qa_status"] == "passed"
    assert qa_job["status"] == "succeeded"
    assert qa_review["status"] == "passed" and qa_review["reviewer_agent_id"] == qa_db_id
    assert specialist_result["review_status"] == "accepted"


def test_worker_continues_after_independent_qa_pass(tmp_path, monkeypatch):
    import asyncio
    from backend import database
    from backend.orchestration import project_orchestrator as orchestrator

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "qa-continue.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,status,created_at,updated_at) VALUES('p','QA continue','active',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,status,completion_criteria,qa_required,qa_status,created_at,updated_at) VALUES('t','p','Build workbook','under_review','Workbook created',1,'pending',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_project_execution_runs(id,project_id,status,started_at,initiated_by) VALUES('run','p','active',?,'main_agent')", (stamp,))
        conn.execute("INSERT INTO sys_workflow_runs(id,project_id,status,current_step,initiated_by,request_summary,state_json,created_at,updated_at) VALUES('wf','p','active','specialist_dispatch_queued','main_agent','start','{}',?,?)", (stamp, stamp))

    calls = {"advance": 0, "qa": 0}
    monkeypatch.setattr(orchestrator, "plan_task_assignments", lambda *_a, **_k: {"assigned": [{"task_id": "t", "agent_id": "excel_specialist"}], "unresolved": []})
    async def advance(_project_id):
        calls["advance"] += 1
        if calls["advance"] == 1:
            return {"success": False, "advanced": True, "task_id": "t", "execution": {"execution_id": "e", "execution_job_id": "j"}, "next_action": "task_level_qa_required"}
        return {"success": True, "advanced": True, "task_id": "t"}
    async def qa_pass(_task_id, _execution):
        calls["qa"] += 1
        with database.connect() as conn:
            conn.execute("UPDATE sys_tasks SET status='completed',qa_status='passed' WHERE id='t'")
        return {"decision": "pass", "summary": "Independent QA passed."}
    monkeypatch.setattr(orchestrator, "advance_project_execution", advance)
    monkeypatch.setattr(orchestrator, "_run_independent_task_qa", qa_pass)
    awaitable = orchestrator._run_execution_worker("p")
    asyncio.run(awaitable)

    with database.connect() as conn:
        run = conn.execute("SELECT status FROM sys_project_execution_runs WHERE id='run'").fetchone()
    assert calls == {"advance": 1, "qa": 1}
    assert run["status"] == "completed"
