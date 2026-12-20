"""Regression tests for the multi-task / multi-agent test run (project 8376d188):
attempt numbering after a Main Agent reset, list-shaped dependencies, named
Specialists in the plan, nested artifacts/ writes, Specialist context growth,
and the recovery budget."""
from __future__ import annotations

import asyncio
import json
import sqlite3

import pytest

from backend import database


PROJECT_ID = "multi-project-0001"


# ---------------------------------------------------------------------------
# 1. Attempt numbers continue after the Main Agent resets a Task
# ---------------------------------------------------------------------------

@pytest.fixture()
def project_env(tmp_path, monkeypatch):
    from backend.orchestration import project_orchestrator as orchestrator

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "multi.db")
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path / "ws"))
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,status,created_at,updated_at) VALUES(?,?,'active',?,?)", (PROJECT_ID, "Multi", stamp, stamp))
        conn.execute("INSERT INTO sys_project_execution_runs(id,project_id,status,started_at,initiated_by) VALUES('run-1',?,'active',?,'main_agent')", (PROJECT_ID, stamp))

    class RuntimeAgent:
        enabled = True
        model = "local-model"

    class Registry:
        def get(self, agent_id):
            return RuntimeAgent()

        def list_agents(self):
            return []

    art_dir = tmp_path / "ws" / "workspaces" / PROJECT_ID / "artifacts"
    art_dir.mkdir(parents=True)

    class Dispatcher:
        async def dispatch(self, **kwargs):
            (art_dir / "sales_clean.csv").write_text("a\n1\n", encoding="utf-8")
            return {"success": True, "content": "done", "dispatch_id": "d"}

    monkeypatch.setattr(orchestrator, "_require_authorized", lambda _pid: None)
    monkeypatch.setattr(orchestrator, "_agent_registry", lambda: Registry())
    monkeypatch.setattr(orchestrator, "AgentRuntime", lambda *_a, **_k: object())
    monkeypatch.setattr(orchestrator, "AgentDispatcher", lambda *_a, **_k: Dispatcher())
    return orchestrator


def _seed_reset_task(conn, previous_attempts: int):
    stamp = database.now_iso()
    agent = conn.execute("SELECT id FROM sys_agents WHERE role='data_analyst' LIMIT 1").fetchone()
    # The Main Agent repaired the Task: status not_started, retry window reset to 0.
    conn.execute(
        "INSERT INTO sys_tasks(id,project_id,name,description,status,completion_criteria,deliverables_json,retry_count,created_at,updated_at) "
        "VALUES('t1',?,'Generate data','x','not_started','file exists','[\"sales_clean.csv\"]',0,?,?)",
        (PROJECT_ID, stamp, stamp),
    )
    conn.execute("INSERT INTO sys_task_assignments(id,task_id,agent_id,assignment_type,assigned_at) VALUES('a1','t1',?,'primary',?)", (agent["id"], stamp))
    for number in range(1, previous_attempts + 1):
        conn.execute(
            "INSERT INTO sys_task_executions(id,task_id,agent_id,attempt_number,execution_status,started_at,error_message) VALUES(?,?,?,?,'failed',?,'ReadTimeout: ')",
            (f"old-{number}", "t1", agent["id"], number, stamp),
        )


def test_attempt_number_continues_after_main_agent_reset(project_env):
    orchestrator = project_env
    with database.connect() as conn:
        _seed_reset_task(conn, previous_attempts=3)
    result = asyncio.run(orchestrator.execute_project_task("t1"))
    assert result["success"] is True
    assert result["attempt"] == 4  # used to restart at 1 and hit UNIQUE(task_id, attempt_number)
    with database.connect() as conn:
        numbers = [row[0] for row in conn.execute("SELECT attempt_number FROM sys_task_executions WHERE task_id='t1' ORDER BY attempt_number")]
        task = conn.execute("SELECT status,retry_count FROM sys_tasks WHERE id='t1'").fetchone()
    assert numbers == [1, 2, 3, 4]
    assert task["status"] == "under_review" and task["retry_count"] == 0


def test_retry_window_still_blocks_after_three_failures_in_the_window(project_env):
    orchestrator = project_env
    with database.connect() as conn:
        _seed_reset_task(conn, previous_attempts=3)
        conn.execute("UPDATE sys_tasks SET retry_count=2,status='rework_required' WHERE id='t1'")

    class FailingDispatcher:
        async def dispatch(self, **kwargs):
            return {"success": False, "error": "model failed"}

    orchestrator.AgentDispatcher = lambda *_a, **_k: FailingDispatcher()
    result = asyncio.run(orchestrator.execute_project_task("t1"))
    assert result["success"] is False and result["attempt"] == 4
    with database.connect() as conn:
        assert conn.execute("SELECT status FROM sys_tasks WHERE id='t1'").fetchone()["status"] == "blocked"


# ---------------------------------------------------------------------------
# Migration v024 removes the 1..3 cap without losing linked history
# ---------------------------------------------------------------------------

def test_v024_migration_rebuilds_executions_and_keeps_linked_rows(tmp_path, monkeypatch):
    from backend.db import migration_manager

    db_path = tmp_path / "upgrade.db"
    monkeypatch.setattr(database, "DB_PATH", db_path)
    original = list(migration_manager.MIGRATIONS)
    monkeypatch.setattr(migration_manager, "MIGRATIONS", [m for m in original if m.VERSION <= 23])
    conn = sqlite3.connect(db_path, isolation_level="DEFERRED")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    migration_manager.apply_pending_migrations(conn)
    stamp = database.now_iso()
    conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('p','Upgrade',?,?)", (stamp, stamp))
    conn.execute("INSERT INTO sys_tasks(id,project_id,name,created_at,updated_at) VALUES('t','p','Task',?,?)", (stamp, stamp))
    conn.execute("INSERT INTO sys_task_executions(id,task_id,attempt_number,execution_status,started_at) VALUES('e1','t',1,'failed',?)", (stamp,))
    conn.execute("INSERT INTO sys_task_execution_results(id,execution_id,task_id,project_id,result_text,result_json,created_at) VALUES('r1','e1','t','p','x','{}',?)", (stamp,))
    conn.execute("INSERT INTO sys_task_quality_reviews(id,project_id,task_id,execution_id,test_level,status,created_at) VALUES('q1','p','t','e1','task','failed',?)", (stamp,))
    conn.commit()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO sys_task_executions(id,task_id,attempt_number,execution_status,started_at) VALUES('e4','t',4,'failed',?)", (stamp,))
    conn.rollback()

    monkeypatch.setattr(migration_manager, "MIGRATIONS", original)
    assert migration_manager.apply_pending_migrations(conn) == len(original)
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    conn.execute("INSERT INTO sys_task_executions(id,task_id,attempt_number,execution_status,started_at) VALUES('e4','t',4,'failed',?)", (stamp,))
    conn.commit()
    assert conn.execute("SELECT COUNT(*) FROM sys_task_execution_results WHERE execution_id='e1'").fetchone()[0] == 1
    assert conn.execute("SELECT execution_id FROM sys_task_quality_reviews WHERE id='q1'").fetchone()[0] == "e1"
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO sys_task_executions(id,task_id,attempt_number,execution_status,started_at) VALUES('dup','t',4,'failed',?)", (stamp,))
    conn.rollback()
    indexes = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='sys_task_executions'")}
    assert {"idx_sys_executions_task", "idx_task_executions_job", "idx_task_executions_context"} <= indexes
    conn.close()


# ---------------------------------------------------------------------------
# 2. Dependencies written as lists, named Specialists, generic capabilities
# ---------------------------------------------------------------------------

def _plan_tasks():
    return [
        {"task_key": "T1", "name": "生成数据", "deliverables": ["sales_clean.csv"], "required_capabilities": ["python_execution"]},
        {"task_key": "T2", "name": "生成报表", "deliverables": ["sales_report.xlsx"], "required_capabilities": ["excel_processing"]},
        {"task_key": "T3", "name": "数据字典", "deliverables": ["data_dictionary.md"], "required_capabilities": ["python_execution"], "assigned_agent": "file_manager"},
        {"task_key": "T4", "name": "README", "deliverables": ["README.md"], "required_capabilities": ["python_execution"], "assigned_agent": "Developer"},
    ]


def _plan_project(tmp_path, monkeypatch, name):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / name)
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('pp','Plan',?,?)", (stamp, stamp))


def _edges():
    with database.connect() as conn:
        return sorted(
            (row["a"], row["b"]) for row in conn.execute(
                "SELECT t.name a, d.name b FROM sys_task_dependencies x JOIN sys_tasks t ON t.id=x.task_id JOIN sys_tasks d ON d.id=x.depends_on_task_id"
            )
        )


def test_list_shaped_depends_on_is_expanded_instead_of_failing(tmp_path, monkeypatch):
    from backend.project_api import create_project_task_plan

    _plan_project(tmp_path, monkeypatch, "plan-deps.db")
    result = create_project_task_plan("pp", _plan_tasks(), [
        {"task_key": "T2", "depends_on": "T1"},
        {"task_key": "T3", "depends_on": "T1"},
        {"task_key": "T4", "depends_on": ["T2", "T3"]},
    ])
    assert result["success"] is True and result["dependency_count"] == 4
    assert ("README", "生成报表") in _edges() and ("README", "数据字典") in _edges()


def test_task_level_depends_on_is_accepted(tmp_path, monkeypatch):
    from backend.project_api import create_project_task_plan

    _plan_project(tmp_path, monkeypatch, "plan-task-deps.db")
    tasks = _plan_tasks()
    tasks[1]["depends_on"] = "T1"
    tasks[2]["depends_on"] = ["T1"]
    tasks[3]["depends_on"] = "T2, T3"
    result = create_project_task_plan("pp", tasks, [])
    assert result["dependency_count"] == 4


def test_plan_assigns_the_specialists_the_user_named(tmp_path, monkeypatch):
    from backend import main
    from backend.project_api import create_project_task_plan

    _plan_project(tmp_path, monkeypatch, "plan-agents.db")
    tasks = _plan_tasks()
    tasks.append({"task_key": "T5", "name": "Extra", "deliverables": ["extra.md"], "assigned_agent": "nobody"})
    result = create_project_task_plan("pp", tasks, [{"task_key": "T4", "depends_on": "T3"}])
    outcomes = main._apply_planned_assignments(tasks, result)
    assert {item["task_key"]: item["assigned"] for item in outcomes} == {"T3": True, "T4": True, "T5": False}
    with database.connect() as conn:
        rows = dict(conn.execute(
            "SELECT t.name, ag.role FROM sys_task_assignments a JOIN sys_tasks t ON t.id=a.task_id JOIN sys_agents ag ON ag.id=a.agent_id"
        ).fetchall())
    assert rows == {"数据字典": "file_manager", "README": "developer"}


def test_auto_assignment_ignores_generic_capability_and_never_picks_qa(tmp_path, monkeypatch):
    from backend.orchestration import project_orchestrator as orchestrator

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "assign.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('pa','Assign',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,description,required_capabilities_json,created_at,updated_at) VALUES('ta','pa','数据字典','由 File Manager 编写 data_dictionary.md','[\"python_execution\"]',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,description,required_capabilities_json,created_at,updated_at) VALUES('tb','pa','Write notes','plain','[\"python_execution\"]',?,?)", (stamp, stamp))

    specialists = [
        {"agent_id": "data_analyst", "display_name": "Data Analyst", "enabled": True, "model": "m", "capabilities": ["data_analysis", "python_execution"]},
        {"agent_id": "file_manager", "display_name": "File Manager", "enabled": True, "model": "m", "capabilities": ["workspace_file_management", "python_execution"]},
        {"agent_id": "a_qa", "display_name": "QA", "enabled": True, "model": "m", "capabilities": ["quality_assurance", "python_execution"]},
    ]

    class Registry:
        def list_agents(self):
            return specialists

    monkeypatch.setattr(orchestrator, "_require_authorized", lambda _pid: None)
    monkeypatch.setattr(orchestrator, "_agent_registry", lambda: Registry())
    result = orchestrator.plan_task_assignments("pa", orchestrator.AssignmentPlanPayload())
    chosen = {item["task_id"]: item["agent_id"] for item in result["assigned"]}
    assert chosen["ta"] == "file_manager"  # named in the task text
    assert chosen["tb"] != "a_qa"  # QA stays independent even though it has python_execution


# ---------------------------------------------------------------------------
# 3. python_run writes to artifacts/<name> are lifted into artifacts/
# ---------------------------------------------------------------------------

def test_python_run_moves_nested_artifacts_up(tmp_path):
    from backend.tools.python_tools import run_python_in_project

    workspace = tmp_path / "ws"
    code = (
        "import os\n"
        "os.makedirs('artifacts', exist_ok=True)\n"
        "open('artifacts/sales_clean.csv','w').write('a\\n1\\n')\n"
        "open('artifacts/cleaning_log.md','w').write('# log')\n"
    )
    result = run_python_in_project(workspace, "proj-nested-01", code)
    art = workspace / "workspaces" / "proj-nested-01" / "artifacts"
    assert result["success"] is True
    assert (art / "sales_clean.csv").exists() and (art / "cleaning_log.md").exists()
    assert not (art / "artifacts").exists()
    assert set(result["files_written"]) >= {"sales_clean.csv", "cleaning_log.md"}


def test_python_run_still_lifts_files_from_a_real_nested_artifacts_folder(tmp_path):
    from backend.tools.python_tools import run_python_in_project

    workspace = tmp_path / "ws"
    art = workspace / "workspaces" / "proj-nested-03" / "artifacts"
    (art / "artifacts").mkdir(parents=True)  # left behind by an older version
    result = run_python_in_project(workspace, "proj-nested-03", "open('artifacts/x.csv','w').write('1')")
    assert result["success"] is True and (art / "x.csv").exists() and not (art / "artifacts").exists()
    assert "moved up" in result["note"]


def test_python_run_notes_when_nothing_was_written(tmp_path):
    from backend.tools.python_tools import run_python_in_project

    result = run_python_in_project(tmp_path / "ws", "proj-nested-02", "print('check only')")
    assert result["success"] is True and result["files_written"] == []
    assert "No file was created" in result["note"]


# ---------------------------------------------------------------------------
# 4. Specialist transcript sent to the model keeps only recent rounds verbatim
# ---------------------------------------------------------------------------

def test_old_tool_rounds_are_shortened_for_the_model():
    from backend.agents.agent_runtime import _compact_tool_history

    script = "x = 1\n" * 1000
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "task"}]
    for index in range(4):
        messages.append({"role": "assistant", "content": "", "tool_calls": [
            {"id": f"c{index}", "type": "function", "function": {"name": "python_run", "arguments": json.dumps({"code": script})}}]})
        messages.append({"role": "tool", "tool_call_id": f"c{index}", "content": "out" * 1000})
    compacted = _compact_tool_history(messages)
    assert compacted is not messages and len(compacted) == len(messages)
    old_args = json.loads(compacted[2]["tool_calls"][0]["function"]["arguments"])
    assert old_args["code"].startswith("[earlier version omitted")
    assert len(compacted[3]["content"]) < 800
    latest_args = json.loads(compacted[-2]["tool_calls"][0]["function"]["arguments"])
    assert latest_args["code"] == script and compacted[-1]["content"] == "out" * 1000
    # The persisted transcript is untouched.
    assert json.loads(messages[2]["tool_calls"][0]["function"]["arguments"])["code"] == script
    assert len(json.dumps(compacted)) < len(json.dumps(messages)) * 0.6  # 2 of 4 rounds kept verbatim


def test_short_transcripts_are_sent_unchanged():
    from backend.agents.agent_runtime import _compact_tool_history

    messages = [{"role": "system", "content": "s"}, {"role": "assistant", "content": "", "tool_calls": [{"id": "a", "function": {"name": "f", "arguments": "{}"}}]}]
    assert _compact_tool_history(messages) is messages


# ---------------------------------------------------------------------------
# 5. Recovery: one shared budget, no blind retries on program faults,
#    no database pre-check on recovery turns
# ---------------------------------------------------------------------------

def _project_with_chat(project_id="proj-budget-1", chat_id="chat-budget-1"):
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES(?,'Budget',?,?)", (project_id, stamp, stamp))
        conn.execute("INSERT INTO sys_chats(id,title,category,project_id,project_name,metadata_json,created_at,updated_at) VALUES(?,'c','Project',?,'Budget','{}',?,?)", (chat_id, project_id, stamp, stamp))
    return project_id, chat_id


def _add_message(chat_id, seq, metadata):
    with database.connect() as conn:
        conn.execute(
            "INSERT INTO sys_chat_messages(id,chat_id,sequence,role,content,metadata_json,created_at) VALUES(?,?,?,'user','x',?,?)",
            (f"m{seq}", chat_id, seq, json.dumps(metadata), database.now_iso()),
        )


def test_recovery_budget_is_shared_across_problem_kinds_and_reset_by_the_user(tmp_path, monkeypatch):
    from backend.orchestration import project_orchestrator as orchestrator

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "budget.db")
    database.initialize_database()
    project_id, chat_id = _project_with_chat()
    _add_message(chat_id, 1, {})
    _add_message(chat_id, 2, {"origin": "system", "recovery_key": f"{project_id}:blocked:t1"})
    _add_message(chat_id, 3, {"origin": "system", "recovery_key": f"{project_id}:failed:IntegrityError"})
    calls = []

    async def handler(**kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(orchestrator, "_recovery_handler", handler)

    async def request():
        scheduled = orchestrator._request_main_agent_recovery(project_id, "failed", "Task retry limit reached")
        await asyncio.sleep(0)
        return scheduled

    assert asyncio.run(request()) is False  # blocked + failed already used the 2 turns
    _add_message(chat_id, 4, {})  # the user writes: a new budget starts
    assert asyncio.run(request()) is True and calls[-1]["attempt"] == 1


@pytest.mark.zh_ui
def test_program_fault_is_reported_without_a_main_agent_retry(tmp_path, monkeypatch):
    from backend.orchestration import project_orchestrator as orchestrator

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "fault.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('p','Fault',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,created_at,updated_at) VALUES('t1','p','Task',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_project_execution_runs(id,project_id,status,started_at,initiated_by) VALUES('run','p','active',?,'main_agent')", (stamp,))
        conn.execute("INSERT INTO sys_workflow_runs(id,project_id,status,current_step,initiated_by,request_summary,state_json,created_at,updated_at) VALUES('wf','p','active','specialist_dispatch_queued','main_agent','start','{}',?,?)", (stamp, stamp))

    async def broken(_pid):
        raise sqlite3.IntegrityError("UNIQUE constraint failed: sys_task_executions.task_id")

    notices, recoveries = [], []
    monkeypatch.setattr(orchestrator, "advance_project_execution", broken)
    monkeypatch.setattr(orchestrator, "plan_task_assignments", lambda *_a, **_k: {"assigned": [], "unresolved": []})
    monkeypatch.setattr(orchestrator, "_post_project_chat_notice", lambda pid, kind, reason="": notices.append((kind, reason)) or True)
    monkeypatch.setattr(orchestrator, "_request_main_agent_recovery", lambda pid, kind, reason, details=None: recoveries.append(kind) or True)
    asyncio.run(orchestrator._run_execution_worker("p"))
    assert notices and notices[-1][0] == "failed" and "系统内部错误" in notices[-1][1]
    assert recoveries == []


def test_rule_refusal_still_goes_to_the_main_agent(tmp_path, monkeypatch):
    from fastapi import HTTPException
    from backend.orchestration import project_orchestrator as orchestrator

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "refusal.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('p','Refusal',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,created_at,updated_at) VALUES('t1','p','Task',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_project_execution_runs(id,project_id,status,started_at,initiated_by) VALUES('run','p','active',?,'main_agent')", (stamp,))
        conn.execute("INSERT INTO sys_workflow_runs(id,project_id,status,current_step,initiated_by,request_summary,state_json,created_at,updated_at) VALUES('wf','p','active','specialist_dispatch_queued','main_agent','start','{}',?,?)", (stamp, stamp))

    async def refused(_pid):
        raise HTTPException(409, "Task retry limit reached. Main Agent must replan or request user intervention.")

    recoveries = []
    monkeypatch.setattr(orchestrator, "advance_project_execution", refused)
    monkeypatch.setattr(orchestrator, "plan_task_assignments", lambda *_a, **_k: {"assigned": [], "unresolved": []})
    monkeypatch.setattr(orchestrator, "_post_project_chat_notice", lambda *a, **k: True)
    monkeypatch.setattr(orchestrator, "_request_main_agent_recovery", lambda pid, kind, reason, details=None: recoveries.append((kind, reason)) or True)
    asyncio.run(orchestrator._run_execution_worker("p"))
    assert recoveries and recoveries[0][0] == "failed" and "retry limit" in recoveries[0][1]


@pytest.mark.zh_ui
def test_started_reply_shows_chinese_status_and_waits(tmp_path, monkeypatch):
    from backend import main

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "reply.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('p','Reply',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,created_at,updated_at) VALUES('t1','p','生成数据',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,created_at,updated_at) VALUES('t2','p','生成报表',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_task_dependencies(id,task_id,depends_on_task_id,created_at) VALUES('d','t2','t1',?)", (stamp,))
    reply = main._execution_started_reply("p", "继续项目")
    assert "待开始" in reply and "not_started" not in reply and "等待：生成数据" in reply
