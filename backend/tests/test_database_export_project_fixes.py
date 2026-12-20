"""Regressions from the "export the system database to Excel" test project (V2.16.0.1)."""
from __future__ import annotations

import pytest

import asyncio


def test_prose_containing_with_is_not_treated_as_sql():
    from backend.main import _extract_explicit_readonly_sql

    prose = (
        "为本项目制定任务计划并开始执行本项目：Export all tables from the SQLite database "
        "with full structure information (including column names, data types, constraints) to Excel file."
    )
    assert _extract_explicit_readonly_sql(prose) is None
    assert _extract_explicit_readonly_sql("show me the projects with status active") is None


def test_explicit_sql_is_still_extracted():
    from backend.main import _extract_explicit_readonly_sql

    assert _extract_explicit_readonly_sql("SELECT name FROM sys_projects;") == "SELECT name FROM sys_projects;"
    assert _extract_explicit_readonly_sql("执行以下 SQL：SELECT id FROM sys_tasks") == "SELECT id FROM sys_tasks"
    fenced = "看一下结果\n```sql\nWITH t AS (SELECT 1 AS x) SELECT x FROM t;\n```"
    assert _extract_explicit_readonly_sql(fenced) == "WITH t AS (SELECT 1 AS x) SELECT x FROM t;"


class _RegistryStub:
    def list_agents(self):
        return [
            {"agent_id": "data_analyst", "display_name": "Data Analyst", "model": "m", "enabled": True,
             "capabilities": ["data_analysis", "data_cleaning", "data_export", "python_execution"], "effective_tools": []},
            {"agent_id": "excel_specialist", "display_name": "Excel Specialist", "model": "m", "enabled": True,
             "capabilities": ["excel_processing", "python_execution"], "effective_tools": []},
            {"agent_id": "qa_agent", "display_name": "QA Agent", "model": "m", "enabled": True,
             "capabilities": ["quality_assurance"], "effective_tools": []},
        ]


def _setup(tmp_path, monkeypatch, name):
    from backend import database
    from backend.orchestration import project_orchestrator as orchestrator

    monkeypatch.setattr(database, "DB_PATH", tmp_path / name)
    database.initialize_database()
    monkeypatch.setattr(orchestrator, "_agent_registry", lambda: _RegistryStub())
    monkeypatch.setattr(orchestrator, "_require_authorized", lambda _pid: None)
    return database, orchestrator


def test_legacy_database_read_permission_maps_to_a_real_capability(tmp_path, monkeypatch):
    database, orchestrator = _setup(tmp_path, monkeypatch, "db-read.db")
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('p','Export',?,?)", (stamp, stamp))
        conn.execute(
            "INSERT INTO sys_tasks(id,project_id,name,required_capabilities_json,deliverables_json,created_at,updated_at) "
            "VALUES('inspect','p','Inspect Database Schema','[\"database:read\"]','[\"schema_info.json\"]',?,?)",
            (stamp, stamp),
        )
    result = orchestrator.plan_task_assignments("p", orchestrator.AssignmentPlanPayload())
    assert result["unresolved"] == []
    assert result["assigned"][0]["agent_id"] == "data_analyst"


def test_xlsx_task_without_capabilities_goes_to_excel_specialist(tmp_path, monkeypatch):
    database, orchestrator = _setup(tmp_path, monkeypatch, "xlsx.db")
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('p','Export',?,?)", (stamp, stamp))
        conn.execute(
            "INSERT INTO sys_tasks(id,project_id,name,required_capabilities_json,deliverables_json,created_at,updated_at) "
            "VALUES('excel','p','Export Schema to Excel','[]','[\"database_schema_export.xlsx\"]',?,?)",
            (stamp, stamp),
        )
        conn.execute(
            "INSERT INTO sys_tasks(id,project_id,name,required_capabilities_json,deliverables_json,created_at,updated_at) "
            "VALUES('notes','p','Write notes','[]','[\"notes.md\"]',?,?)",
            (stamp, stamp),
        )
    result = orchestrator.plan_task_assignments("p", orchestrator.AssignmentPlanPayload())
    assigned = {item["task_id"]: item["agent_id"] for item in result["assigned"]}
    assert assigned["excel"] == "excel_specialist"
    assert assigned["notes"] != "qa_agent"


def test_unassignable_pause_posts_a_chat_notice(tmp_path, monkeypatch):
    from backend import database
    from backend.orchestration import project_orchestrator as orchestrator

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "pause-notice.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('p','Unassigned',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,completion_criteria,created_at,updated_at) VALUES('t','p','Inspect DB','done',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_project_execution_runs(id,project_id,status,started_at,initiated_by) VALUES('run','p','active',?,'main_agent')", (stamp,))
        conn.execute("INSERT INTO sys_workflow_runs(id,project_id,status,current_step,initiated_by,request_summary,state_json,created_at,updated_at) VALUES('wf','p','active','specialist_dispatch_queued','main_agent','start','{}',?,?)", (stamp, stamp))

    notices = []
    monkeypatch.setattr(orchestrator, "_post_project_chat_notice", lambda pid, kind, reason="": notices.append((pid, kind, reason)) or True)
    monkeypatch.setattr(orchestrator, "plan_task_assignments", lambda *_a, **_k: {"assigned": [], "unresolved": [{"task_id": "t", "task_name": "Inspect DB", "reason": "no capable agent"}]})

    async def no_advance(_project_id):
        return {"success": False, "advanced": False, "reason": "No dependency-ready task with an active primary Specialist assignment is available."}

    monkeypatch.setattr(orchestrator, "advance_project_execution", no_advance)
    asyncio.run(orchestrator._run_execution_worker("p"))
    assert notices and notices[0][1] == "blocked"
    assert "Inspect DB" in notices[0][2]


def test_planning_agent_list_uses_registry_capability_ids(monkeypatch):
    from backend import main

    class Registry:
        def __init__(self, *args, **kwargs):
            pass

        def list_agents(self):
            return [{"agent_id": "excel_specialist", "display_name": "Excel Specialist", "model": "m", "enabled": True,
                     "capabilities": ["excel_processing"], "allowed_task_types": ["excel_workbook_creation"]}]

    monkeypatch.setattr(main, "AgentRegistry", Registry)
    result = main._specialists_for_planning()
    assert result["items"][0]["capabilities"] == ["excel_processing"]
    assert "permissions" not in result["items"][0]


def test_project_task_gets_read_only_sql_only_when_it_declares_database_access(tmp_path, monkeypatch):
    from backend import database
    from backend.agents import agent_runtime
    from backend.agents.agent_registry import AgentDefinition

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "db-task.db")
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path / "ws"))
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('proj-0001','Export',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,required_capabilities_json,created_at,updated_at) VALUES('db','proj-0001','Read tables','[\"database_query\"]',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,required_capabilities_json,created_at,updated_at) VALUES('files','proj-0001','Make report','[\"data_analysis\"]',?,?)", (stamp, stamp))

    assert agent_runtime._task_declares_database_read("db") is True
    assert agent_runtime._task_declares_database_read("files") is False

    agent = AgentDefinition("data_analyst", "Data Analyst", "", "", "m", ("data_analysis",))
    runtime = agent_runtime.AgentRuntime("http://127.0.0.1:9", "m")

    def names(manager):
        return {item["function"]["name"] for item in manager.schemas()}

    with_db = names(runtime._tool_manager(agent, "proj-0001", project_task=True, database_read=True))
    without_db = names(runtime._tool_manager(agent, "proj-0001", project_task=True, database_read=False))
    assert "sqlite_query" in with_db
    assert "sqlite_modify" not in with_db
    assert "sqlite_query" not in without_db


def _project_with_chat(database, project_id="proj-rec-01", chat_id="chat-rec-01"):
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES(?,'Recovery',?,?)", (project_id, stamp, stamp))
        conn.execute("INSERT INTO sys_chats(id,title,category,project_id,project_name,metadata_json,created_at,updated_at) VALUES(?,'c','Project',?,'Recovery','{}',?,?)", (chat_id, project_id, stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,required_capabilities_json,created_at,updated_at) VALUES('task-rec-1',?,'Inspect DB','[\"database:write\"]',?,?)", (project_id, stamp, stamp))
    return project_id, chat_id


def test_unassignable_pause_hands_the_problem_to_the_main_agent(tmp_path, monkeypatch):
    from backend import database
    from backend.orchestration import project_orchestrator as orchestrator

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "recovery.db")
    database.initialize_database()
    project_id, chat_id = _project_with_chat(database)
    calls = []

    async def handler(**kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(orchestrator, "_recovery_handler", handler)
    details = {"assignment": {"unresolved": [{"task_id": "task-rec-1", "task_name": "Inspect DB"}]}}

    async def run():
        scheduled = orchestrator._request_main_agent_recovery(project_id, "unassigned", "No Specialist", details)
        await asyncio.sleep(0)
        return scheduled

    assert asyncio.run(run()) is True
    assert calls and calls[0]["chat_id"] == chat_id and calls[0]["attempt"] == 1
    assert calls[0]["recovery_key"].endswith("unassigned:task-rec-1")


def test_recovery_stops_after_the_attempt_limit(tmp_path, monkeypatch):
    import json as _json
    from backend import database
    from backend.orchestration import project_orchestrator as orchestrator

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "recovery-limit.db")
    database.initialize_database()
    project_id, chat_id = _project_with_chat(database)
    key = f"{project_id}:unassigned:task-rec-1"
    stamp = database.now_iso()
    with database.connect() as conn:
        for seq in (1, 2):
            conn.execute(
                "INSERT INTO sys_chat_messages(id,chat_id,sequence,role,content,metadata_json,created_at) VALUES(?,?,?,'user','x',?,?)",
                (f"m{seq}", chat_id, seq, _json.dumps({"origin": "system", "recovery_key": key}), stamp),
            )
    calls = []

    async def handler(**kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(orchestrator, "_recovery_handler", handler)
    details = {"assignment": {"unresolved": [{"task_id": "task-rec-1"}]}}

    async def run():
        return orchestrator._request_main_agent_recovery(project_id, "unassigned", "No Specialist", details)

    assert asyncio.run(run()) is False
    assert calls == []


def test_recovery_instruction_routes_to_project_operation_and_lists_facts(tmp_path, monkeypatch):
    from backend import database, main
    from backend.intent_router import classify_conversation_intent

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "recovery-text.db")
    database.initialize_database()
    project_id, _chat_id = _project_with_chat(database)
    monkeypatch.setattr(main, "_specialists_for_planning", lambda: {"items": [
        {"agent_id": "data_analyst", "name": "Data Analyst", "enabled": True, "capabilities": ["data_analysis"]}]})
    text = main._recovery_instruction(project_id, "unassigned", "No Specialist",
                                      {"assignment": {"unresolved": [{"task_id": "task-rec-1"}]}}, 1)
    assert "task_id=task-rec-1" in text and "无法分配" in text
    assert "data_analyst" in text and "database_query" in text
    route = classify_conversation_intent(text, active_project_id=project_id)
    assert route.intent == "existing_project_operation"


def test_failed_task_is_retried_until_blocked_and_the_pause_names_it(tmp_path, monkeypatch):
    from backend import database
    from backend.orchestration import project_orchestrator as orchestrator

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "retry-blocked.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('p','Retry',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,status,retry_count,created_at,updated_at) VALUES('t1','p','Read tables','rework_required',2,?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,created_at,updated_at) VALUES('t2','p','Write workbook',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_task_executions(id,task_id,attempt_number,execution_status,started_at,error_message) VALUES('e1','t1',2,'failed',?,'ReadTimeout: ')", (stamp,))
        conn.execute("INSERT INTO sys_project_execution_runs(id,project_id,status,started_at,initiated_by) VALUES('run','p','active',?,'main_agent')", (stamp,))
        conn.execute("INSERT INTO sys_workflow_runs(id,project_id,status,current_step,initiated_by,request_summary,state_json,created_at,updated_at) VALUES('wf','p','active','specialist_dispatch_queued','main_agent','start','{}',?,?)", (stamp, stamp))

    calls = {"advance": 0}

    async def advance(_pid):
        calls["advance"] += 1
        if calls["advance"] == 1:
            # Second attempt fails: the Task stays rework_required (retry_count 2).
            return {"success": False, "advanced": True, "task_id": "t1"}
        if calls["advance"] == 2:
            # Third attempt fails: _execute_task marks the Task blocked.
            with database.connect() as conn:
                conn.execute("UPDATE sys_tasks SET status='blocked' WHERE id='t1'")
            return {"success": False, "advanced": True, "task_id": "t1"}
        return {"success": False, "advanced": False, "reason": "No dependency-ready task with an active primary Specialist assignment is available."}

    notices, recoveries = [], []
    monkeypatch.setattr(orchestrator, "advance_project_execution", advance)
    monkeypatch.setattr(orchestrator, "plan_task_assignments", lambda *_a, **_k: {"assigned": [], "unresolved": []})
    monkeypatch.setattr(orchestrator, "_post_project_chat_notice", lambda pid, kind, reason="": notices.append((kind, reason)) or True)
    monkeypatch.setattr(orchestrator, "_request_main_agent_recovery", lambda pid, kind, reason, details=None: recoveries.append(kind) or True)
    asyncio.run(orchestrator._run_execution_worker("p"))

    assert calls["advance"] == 2  # retried while rework_required (old code stopped after 1), then paused once blocked
    assert notices and "Read tables" in notices[-1][1] and "ReadTimeout" in notices[-1][1]
    assert recoveries == ["blocked"]


def test_orchestration_context_reports_last_error(tmp_path, monkeypatch):
    from backend import database
    from backend.orchestration import project_orchestrator as orchestrator

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "ctx-error.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('p','Ctx',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,status,created_at,updated_at) VALUES('t1','p','Read tables','rework_required',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_task_executions(id,task_id,attempt_number,execution_status,started_at,error_message) VALUES('e1','t1',1,'failed',?,'ReadTimeout: ')", (stamp,))
        orchestrator._refresh_project_orchestration_context(conn, "p")
    context = orchestrator.get_project_orchestration_context("p")
    task = next(item for item in context["project_state"]["tasks"] if item["id"] == "t1")
    assert task["last_error"].startswith("ReadTimeout")


def test_specialist_timeout_default_allows_waiting_behind_other_model_calls(monkeypatch):
    from backend.agents.agent_runtime import AgentRuntime

    monkeypatch.delenv("LOCAL_AGENT_SPECIALIST_TIMEOUT_SECONDS", raising=False)
    assert AgentRuntime("http://x", "m").timeout_seconds == 600
    monkeypatch.setenv("LOCAL_AGENT_SPECIALIST_TIMEOUT_SECONDS", "900")
    assert AgentRuntime("http://x", "m").timeout_seconds == 900


@pytest.mark.zh_ui
def test_execution_started_reply_lists_tasks_and_agents(tmp_path, monkeypatch):
    from backend import database, main

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "started.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('p','Started',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,created_at,updated_at) VALUES('t1','p','Read tables',?,?)", (stamp, stamp))
        agent = conn.execute("SELECT id FROM sys_agents WHERE role='sql_agent'").fetchone()
        conn.execute("INSERT INTO sys_task_assignments(id,task_id,agent_id,assignment_type,assigned_at) VALUES('a1','t1',?,'primary',?)", (agent["id"], stamp))
    reply = main._execution_started_reply("p", "继续项目")
    assert "Read tables" in reply and "SQL Agent" in reply and "通知" in reply


def test_no_worker_means_no_active_workers():
    from backend.orchestration import project_orchestrator as orchestrator

    assert orchestrator.has_active_execution_workers() in {True, False}
    orchestrator._execution_workers.clear()
    assert orchestrator.has_active_execution_workers() is False


def test_export_tables_to_excel_writes_one_sheet_per_table_in_column_order(tmp_path, monkeypatch):
    from openpyxl import load_workbook
    from backend import database
    from backend.tools.database_export_tools import export_tables_to_excel, list_exportable_tables

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "export.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('p1','Alpha',?,?)", (stamp, stamp))

    listed = list_exportable_tables({"name_contains": "project"})
    names = [item["table"] for item in listed["tables"]]
    assert "sys_projects" in names and all("project" in name for name in names)

    result = export_tables_to_excel(tmp_path / "ws", "proj-export-1", {"filename": "project_tables.xlsx", "tables": ["sys_projects"]})
    path = tmp_path / "ws" / "workspaces" / "proj-export-1" / "artifacts" / "project_tables.xlsx"
    assert path.exists() and result["sheets"][0]["rows_written"] == 1
    sheet = load_workbook(path)["sys_projects"]
    with database.connect() as conn:
        declared = [row["name"] for row in conn.execute("PRAGMA table_info(sys_projects)")]
    assert [cell.value for cell in sheet[1]] == declared
    assert sheet.cell(row=2, column=declared.index("name") + 1).value == "Alpha"


def test_export_tables_to_excel_rejects_unknown_tables_and_bad_names(tmp_path, monkeypatch):
    import pytest
    from backend import database
    from backend.tools.database_export_tools import export_tables_to_excel

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "export-bad.db")
    database.initialize_database()
    with pytest.raises(ValueError):
        export_tables_to_excel(tmp_path, "proj-export-1", {"filename": "x.xlsx", "tables": ['sys_projects"; DROP TABLE sys_tasks; --']})
    with pytest.raises(ValueError):
        export_tables_to_excel(tmp_path, "proj-export-1", {"filename": "../x.xlsx", "tables": ["sys_projects"]})
    with database.connect() as conn:
        assert conn.execute("SELECT name FROM sqlite_master WHERE name='sys_tasks'").fetchone()


def test_database_task_gets_the_export_tool_and_capped_results(tmp_path, monkeypatch):
    from backend import database
    from backend.agents import agent_runtime
    from backend.agents.agent_registry import AgentDefinition

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "export-tool.db")
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path / "ws"))
    database.initialize_database()
    agent = AgentDefinition("data_analyst", "Data Analyst", "", "", "m", ("data_analysis",))
    runtime = agent_runtime.AgentRuntime("http://127.0.0.1:9", "m")
    names = {item["function"]["name"] for item in runtime._tool_manager(agent, "proj-0001", project_task=True, database_read=True).schemas()}
    assert {"export_tables_to_excel", "list_exportable_tables"} <= names
    names = {item["function"]["name"] for item in runtime._tool_manager(agent, "proj-0001", project_task=True, database_read=False).schemas()}
    assert "export_tables_to_excel" not in names

    capped = agent_runtime._cap_tool_result("x" * 20000)
    assert len(capped) < 8300 and "truncated" in capped
    assert agent_runtime._cap_tool_result("short") == "short"


def test_degraded_history_keeps_earlier_user_requirements():
    from backend.main import _earlier_user_requirements

    history = [
        {"role": "user", "content": "导出 project 相关的表"},
        {"role": "assistant", "content": "好的"},
        {"role": "user", "content": "只需要查询数据，不需要表结构"},
        {"role": "user", "content": "[系统] 内部恢复", "origin": "system"},
    ]
    text = _earlier_user_requirements(history)
    assert "只需要查询数据，不需要表结构" in text and "导出 project 相关的表" in text
    assert "内部恢复" not in text
    assert _earlier_user_requirements([]) == ""


def test_tool_arguments_printed_as_text_are_executed_as_that_tool():
    from backend.main import _parse_text_tool_call

    schemas = [
        {"type": "function", "function": {"name": "create_project_task_plan", "parameters": {
            "type": "object", "properties": {"tasks": {}, "dependencies": {}, "change_summary": {}}, "required": ["tasks"]}}},
        {"type": "function", "function": {"name": "start_or_resume_project_execution", "parameters": {
            "type": "object", "properties": {"reassign_all": {}}, "required": []}}},
    ]
    names = {"create_project_task_plan", "start_or_resume_project_execution"}
    prose = '2. 创建任务计划\n{\n"tasks": [{"name": "导出", "deliverables": ["x.xlsx"]}],\n"dependencies": []\n}\n3. 启动 {"reassign_all": false}'
    assert _parse_text_tool_call(prose, names, schemas) == (
        "create_project_task_plan", {"tasks": [{"name": "导出", "deliverables": ["x.xlsx"]}], "dependencies": []})
    # Unknown keys or no required keys: not a tool call.
    assert _parse_text_tool_call('{"foo": 1}', names, schemas) is None
    assert _parse_text_tool_call('{"reassign_all": false}', names, schemas) is None


def test_default_task_from_card_declares_database_access_when_needed():
    from backend.main import _default_task_from_draft

    task = _default_task_from_draft({"name": "导出", "objective": "从 SQLite 数据库导出 project 表到 Excel", "deliverables": ["project_data_export.xlsx"]})
    assert task["required_capabilities"] == ["database_query"] and task["deliverables"] == ["project_data_export.xlsx"]
    assert _default_task_from_draft({"name": "报告", "objective": "写一份周报"})["required_capabilities"] == []


def test_quick_project_fallback_creates_task_and_starts_when_model_only_talked(tmp_path, monkeypatch):
    from backend import database, main

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "quick-fallback.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('proj-quick-1','导出',?,?)", (stamp, stamp))
    started = []

    async def fake_start(project_id, payload):
        started.append(project_id)
        return {"success": True}

    monkeypatch.setattr(main, "project_execution_state", lambda pid: {"state": "not_started"})
    planned = []

    def fake_plan(pid, tasks, deps, summary, replace):
        planned.append(tasks)
        return {"success": True}

    monkeypatch.setattr(main, "create_project_task_plan", fake_plan)
    monkeypatch.setattr(main, "start_or_resume_project_workflow", fake_start)
    project = {"id": "proj-quick-1", "name": "导出", "lang": "zh",
               "draft": {"name": "导出", "objective": "从 SQLite 数据库导出", "deliverables": ["a.xlsx"]}}
    reply = asyncio.run(main._ensure_quick_project_started(project, "chat-1", "确认"))
    assert started == ["proj-quick-1"]
    assert planned and planned[0][0]["required_capabilities"] == ["database_query"]
    assert "系统已按你确认的需求自动建立任务" in reply

    monkeypatch.setattr(main, "project_execution_state", lambda pid: {"state": "running"})
    assert asyncio.run(main._ensure_quick_project_started(project, "chat-1", "确认")) is None
