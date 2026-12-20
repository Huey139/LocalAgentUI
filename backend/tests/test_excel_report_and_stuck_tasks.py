"""Regression tests for the eighth test run: the Excel task failed 6 times in a
row after QA found a blank 'Sheet' and could not confirm bold headers.

1. excel_report_from_csv builds the report deterministically.
2. excel_create_workbook accepts JSON-string arguments.
3. excel_inspect_workbook reports bold headers, number formats, blank sheets.
4. Stuck Tasks are not retried unchanged; the Main Agent gets evidence and
   must change something before re-queuing.
5. A mistyped project id in a workspace path no longer breaks file tools.
"""
from __future__ import annotations

import json

import pytest
from openpyxl import Workbook, load_workbook

from backend import database
from backend.tests.test_multi_task_recovery_fixes import project_env  # noqa: F401  (pytest fixture)
from backend.tools.excel_tools import _month_key, build_report_from_csv, register_excel_tools

PID = "proj-excel-0001"
CSV = (
    "订单号,日期,地区,产品,数量,单价,金额\n"
    "A1,2026 年 1 月 04 日,华东,食品,2,10.5,21\n"
    "A2,2026-01-20,华北,日用品,1,3.25,3.25\n"
    "A3,2026/2/3,华东,食品,4,2,8\n"
    "A4,20260315,西部,办公用品,1,100,100\n"
)


class Manager:
    def __init__(self):
        self.tools = {}

    def register(self, name, _description, _schema, handler):
        self.tools[name] = handler


def _workspace(tmp_path):
    art = tmp_path / "workspaces" / PID / "artifacts"
    art.mkdir(parents=True)
    (art / "sales_clean.csv").write_text(CSV, encoding="utf-8")
    manager = Manager()
    register_excel_tools(manager, tmp_path, PID)
    return art, manager


# ---------------------------------------------------------------------------
# 1. excel_report_from_csv
# ---------------------------------------------------------------------------

def test_month_key_reads_common_date_spellings():
    assert _month_key("2026 年 6 月 04 日") == "2026-06"
    assert _month_key("2026-06-04") == "2026-06"
    assert _month_key("2026/6/4") == "2026-06"
    assert _month_key("20260604") == "2026-06"
    assert _month_key("n/a") is None


def test_report_from_csv_builds_the_requested_workbook(tmp_path):
    art, manager = _workspace(tmp_path)
    args = {
        "csv": "artifacts/sales_clean.csv",
        "filename": "sales_report.xlsx",
        "detail_sheet": "明细",
        "summaries": json.dumps([
            {"name": "按月汇总", "group_by": "日期", "by_month": True, "metrics": [{"agg": "count"}, {"column": "金额", "agg": "sum"}]},
            {"name": "按地区汇总", "group_by": "地区", "metrics": [{"agg": "count"}, {"column": "金额", "agg": "sum"}]},
        ], ensure_ascii=False),  # small models send nested arguments as strings
    }
    result = manager.tools["excel_report_from_csv"](args)
    assert result["sheet_names"] == ["明细", "按月汇总", "按地区汇总"]
    assert result["data_rows"] == 4 and result["column_totals"]["金额"] == 132.25
    month = next(item for item in result["sheets"] if item["sheet"] == "按月汇总")
    assert month["rows"] == [["2026-01", 2, 24.25], ["2026-02", 1, 8], ["2026-03", 1, 100]]
    region = next(item for item in result["sheets"] if item["sheet"] == "按地区汇总")
    assert region["rows"][0] == ["华东", 2, 29]

    wb = load_workbook(art / "sales_report.xlsx")
    assert wb.sheetnames == ["明细", "按月汇总", "按地区汇总"]  # no blank default "Sheet"
    detail = wb["明细"]
    assert all(cell.font.b for cell in detail[1])
    assert detail.max_row == 5 and detail["G2"].value == 21 and detail["G2"].number_format == "0.00"
    assert detail["F3"].number_format == "0.00" and detail["E2"].number_format == "General"
    assert all(cell.font.b for cell in wb["按月汇总"][1])
    assert wb["按月汇总"]["C2"].number_format == "0.00"


def test_report_from_csv_explains_bad_arguments(tmp_path):
    _, manager = _workspace(tmp_path)
    with pytest.raises(FileNotFoundError, match="sales_clean.csv"):
        manager.tools["excel_report_from_csv"]({"csv": "missing.csv", "filename": "r.xlsx"})
    with pytest.raises(ValueError, match="group_by"):
        manager.tools["excel_report_from_csv"]({"csv": "sales_clean.csv", "filename": "r.xlsx", "summaries": [{"name": "x", "group_by": "城市"}]})


def test_report_from_csv_is_offered_to_the_excel_specialist(monkeypatch, tmp_path):
    from backend.tests.test_deliverable_enforcement import _run_runtime

    _, seen = _run_runtime(monkeypatch, tmp_path, [{"content": "x"}, {"content": "y"}])
    assert "excel_report_from_csv" in seen[0]["tools"]
    assert "excel_report_from_csv" in seen[0]["messages"][0]["content"]


# ---------------------------------------------------------------------------
# 2 + 3. create accepts strings; inspect reports formatting
# ---------------------------------------------------------------------------

def test_create_workbook_accepts_json_string_sheets(tmp_path):
    art, manager = _workspace(tmp_path)
    sheets = json.dumps([{"name": "明细", "headers": ["a", "b"], "rows": [[1, 2]]}])
    result = manager.tools["excel_create_workbook"]({"filename": "x.xlsx", "sheets": sheets})
    assert result["sheet_names"] == ["明细"] and (art / "x.xlsx").is_file()


def test_inspect_reports_bold_headers_formats_and_blank_sheets(tmp_path):
    art, manager = _workspace(tmp_path)
    wb = Workbook()  # keeps the default blank "Sheet", headers not bold: the run's defect
    ws = wb.create_sheet("明细")
    ws.append(["订单号", "金额"])
    ws.append(["A1", 21.5])
    ws["B2"].number_format = "0.00"
    wb.save(art / "bad.xlsx")
    result = manager.tools["excel_inspect_workbook"]({"filename": "bad.xlsx"})
    assert result["sheet_names"] == ["Sheet", "明细"] and result["blank_sheets"] == ["Sheet"]
    detail = result["sheets"][1]
    assert detail["header_bold"] is False and detail["data_rows"] == 1
    assert detail["number_formats_row2"] == {"金额": "0.00"}

    manager.tools["excel_report_from_csv"]({"csv": "sales_clean.csv", "filename": "good.xlsx"})
    good = manager.tools["excel_inspect_workbook"]({"filename": "good.xlsx"})
    assert good["blank_sheets"] == [] and good["sheets"][0]["header_bold"] is True


# ---------------------------------------------------------------------------
# 4. Stuck Tasks
# ---------------------------------------------------------------------------

def _stuck_env(tmp_path, monkeypatch, error="Specialist reached the configured 12-round tool-call limit without a final answer."):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "stuck.db")
    database.initialize_database()
    stamp = "2026-12-13T20:00:00+00:00"
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('p','Stuck',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,description,status,retry_count,created_at,updated_at) VALUES('t1','p','生成销售报表 Excel','读取 sales_clean.csv 做报表','blocked',2,?,?)", (stamp, stamp))
        agent = conn.execute("SELECT id FROM sys_agents WHERE role='excel_specialist'").fetchone()["id"]
        conn.execute("INSERT INTO sys_task_assignments(id,task_id,agent_id,assignment_type,assigned_at) VALUES('a1','t1',?,'primary','2026-12-13T10:00:00+00:00')", (agent,))
        conn.execute("INSERT INTO sys_task_executions(id,task_id,agent_id,attempt_number,execution_status,started_at,completed_at,error_message) VALUES('e1','t1',?,1,'failed','2026-12-13T19:40:00+00:00',?,?)", (agent, stamp, error))
        conn.execute("INSERT INTO sys_task_execution_contexts(id,project_id,task_id,execution_id,context_version,context_payload_json,created_at,updated_at) VALUES('ctx','p','t1','e1',1,'{}',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_task_execution_jobs(id,project_id,task_id,execution_id,context_id,assigned_agent_id,status,execution_mode,attempt_number,created_at) VALUES('j1','p','t1','e1','ctx',?,'failed','serial',1,?)", (agent, stamp))
        tool_results = [
            {"success": False, "tool": "python_run", "result": {"success": False, "stderr": "Traceback ...\nAttributeError: 'Workbook' object has no attribute 'sheet_names'"}},
            {"success": True, "tool": "python_run", "result": {"stdout": "ok"}},
            {"success": False, "tool": "python_run", "result": {"success": False, "stderr": "Traceback ...\nKeyError: 'Worksheet Sheet does not exist.'"}},
        ]
        for index, content in enumerate(tool_results):
            conn.execute("INSERT INTO sys_task_execution_messages(id,execution_job_id,sequence_no,role,content,tool_call_json,metadata_json,created_at) VALUES(?,?,?,'tool',?,NULL,'{}',?)",
                         (f"m{index}", "j1", index, json.dumps(content), stamp))
    return agent


def test_no_progress_errors_are_recognised():
    from backend.orchestration import project_orchestrator as orchestrator

    assert orchestrator.is_no_progress_error("Specialist reached the configured 12-round tool-call limit")
    assert orchestrator.is_no_progress_error("Specialist used its 20-minute time budget without finishing")
    assert not orchestrator.is_no_progress_error("ReadTimeout: ")


def test_stuck_task_detection_and_evidence(tmp_path, monkeypatch):
    from backend.orchestration.project_orchestrator import latest_failure_evidence, task_stuck_reason

    agent = _stuck_env(tmp_path, monkeypatch)
    with database.connect() as conn:
        assert "tool-call limit" in task_stuck_reason(conn, "t1")
        evidence = latest_failure_evidence(conn, "t1")
        assert evidence == ["python_run: AttributeError: 'Workbook' object has no attribute 'sheet_names'",
                            "python_run: KeyError: 'Worksheet Sheet does not exist.'"]
        # A new assignment after the failure counts as a change.
        conn.execute("UPDATE sys_task_assignments SET unassigned_at='2026-12-13T21:00:00+00:00' WHERE id='a1'")
        conn.execute("INSERT INTO sys_task_assignments(id,task_id,agent_id,assignment_type,assigned_at) VALUES('a2','t1',?,'primary','2026-12-13T21:00:00+00:00')", (agent,))
        assert task_stuck_reason(conn, "t1") is None


def test_transient_failures_are_not_stuck(tmp_path, monkeypatch):
    from backend.orchestration.project_orchestrator import task_stuck_reason

    _stuck_env(tmp_path, monkeypatch, error="ReadTimeout: ")
    with database.connect() as conn:
        assert task_stuck_reason(conn, "t1") is None


def test_main_agent_cannot_requeue_a_stuck_task_unchanged(tmp_path, monkeypatch):
    from backend import main

    _stuck_env(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="without changing it"):
        main._execute_management_tool("update_project_task", {"task_id": "t1", "status": "not_started", "change_reason": "retry"})
    with pytest.raises(ValueError, match="without changing it"):
        main._execute_management_tool("update_project_task", {"task_id": "t1", "status": "not_started", "description": "读取 sales_clean.csv 做报表"})
    result = main._execute_management_tool("update_project_task", {
        "task_id": "t1", "status": "not_started",
        "description": "用 excel_report_from_csv 工具从 sales_clean.csv 生成 sales_report.xlsx，不要写 Python。",
    })
    assert result["status"] == "not_started"
    with database.connect() as conn:
        assert conn.execute("SELECT retry_count FROM sys_tasks WHERE id='t1'").fetchone()[0] == 0


def test_recovery_instruction_shows_stuck_tasks_with_evidence(tmp_path, monkeypatch):
    from backend import main

    _stuck_env(tmp_path, monkeypatch)
    monkeypatch.setattr(main, "_specialists_for_planning", lambda: {"items": []})
    text = main._recovery_instruction("p", "blocked", "Blocked: 生成销售报表 Excel", {}, 1)
    assert "不是临时故障" in text and "sheet_names" in text
    assert "excel_report_from_csv" in text and "会被系统拒绝" in text
    assert "用完轮数（tool-call limit）" in text


def test_execute_blocks_after_second_no_progress_failure(project_env):
    """Window attempt 2 with a round-limit failure blocks instead of a third copy."""
    import asyncio
    orchestrator = project_env

    with database.connect() as conn:
        stamp = database.now_iso()
        agent = conn.execute("SELECT id FROM sys_agents WHERE role='data_analyst' LIMIT 1").fetchone()
        conn.execute(
            "INSERT INTO sys_tasks(id,project_id,name,description,status,completion_criteria,deliverables_json,retry_count,created_at,updated_at) "
            "VALUES('t1','multi-project-0001','Report','x','rework_required','file','[\"r.xlsx\"]',1,?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_task_assignments(id,task_id,agent_id,assignment_type,assigned_at) VALUES('a1','t1',?,'primary',?)", (agent["id"], stamp))
        conn.execute("INSERT INTO sys_task_executions(id,task_id,agent_id,attempt_number,execution_status,started_at,error_message) VALUES('old','t1',?,1,'failed',?,'Specialist reached the configured 12-round tool-call limit without a final answer.')", (agent["id"], stamp))

    class Limited:
        async def dispatch(self, **_kwargs):
            return {"success": False, "error": "Specialist reached the configured 12-round tool-call limit without a final answer."}

    orchestrator.AgentDispatcher = lambda *_a, **_k: Limited()
    result = asyncio.run(orchestrator.execute_project_task("t1"))
    assert result["success"] is False
    with database.connect() as conn:
        assert conn.execute("SELECT status FROM sys_tasks WHERE id='t1'").fetchone()["status"] == "blocked"


# ---------------------------------------------------------------------------
# 5. Mistyped project ids in paths
# ---------------------------------------------------------------------------

def test_file_tools_ignore_a_mistyped_project_id(tmp_path):
    from backend.tools.file_management_tools import WorkspaceFileManager

    root = tmp_path / "workspaces" / "8376d188-ab99-47f6-be76-e9316a6302e5" / "artifacts"
    root.mkdir(parents=True)
    (root / "sales_clean.csv").write_text("a\n1\n", encoding="utf-8")
    (tmp_path / "state").mkdir()
    manager = WorkspaceFileManager(root, tmp_path / "state",
                                   root_aliases=("workspaces/8376d188-ab99-47f6-be76-e9316a6302e5/artifacts", "artifacts"))
    assert manager.resolve("workspaces/8376d188-ab99-47f6-be76-e93102e5/artifacts/sales_clean.csv") == root / "sales_clean.csv"
    assert manager.find_latest_csv("workspaces/8376d188-ab99-47f6-be76-e93102e5/artifacts")["found"] is True


def test_python_run_explains_a_mistyped_project_id(tmp_path):
    from backend.tools.python_tools import run_python_in_project

    result = run_python_in_project(tmp_path / "ws", "8376d188-ab99-47f6-be76-e9316a6302e5",
                                   "open('workspaces/8376d188-ab99-47f6-be76-e93102e5/artifacts/sales_clean.csv')")
    assert result["success"] is False
    assert "e93102e5" in result["note"] and "plain" in result["note"]


def test_the_user_can_rerun_a_stuck_task_unchanged_but_the_recovery_loop_cannot_v22502(tmp_path, monkeypatch):
    """V2.22.5.2: the "change something first" guard is for the backend's own recovery turns. When the
    user asks for the re-run (the cause may be fixed outside the Task, e.g. by an update), it runs."""
    from backend import main

    _stuck_env(tmp_path, monkeypatch)
    token = main._TURN_ORIGIN.set("system")
    try:
        with pytest.raises(ValueError, match="without changing it"):
            main._execute_management_tool("update_project_task", {"task_id": "t1", "status": "not_started", "reset_for_rerun": True})
    finally:
        main._TURN_ORIGIN.reset(token)
    token = main._TURN_ORIGIN.set("user")
    try:
        result = main._execute_management_tool("update_project_task", {"task_id": "t1", "status": "not_started", "reset_for_rerun": True})
    finally:
        main._TURN_ORIGIN.reset(token)
    assert result["status"] == "not_started" and "at the user's request" in result["note"]
    with database.connect() as conn:
        assert conn.execute("SELECT retry_count FROM sys_tasks WHERE id='t1'").fetchone()[0] == 0
