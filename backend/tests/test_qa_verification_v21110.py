"""V2.21.1.0: the system checks QA's verdict against what QA's tools returned.

Built from the retail test project: the forecast was 13,839 instead of about
20,605 and still passed; the PDF report had no chart while QA wrote "图已插入";
a 4B QA thought a complete pdf_read_text result was cut off.
"""
from __future__ import annotations

import asyncio
import json

import pytest

from backend import database
from backend.orchestration import deliverable_checks, qa_verification as qv
from backend.services import task_spec

RAW = "orders.csv"


def _call(name, arguments, result, success=True):
    return {"name": name, "arguments": json.dumps(arguments, ensure_ascii=False), "result": result, "success": success}


def _verify(qa, trace, files=("forecast.csv",), image_total=None, system_checks=None, extra=()):
    return qv.verify_qa_verdict(qa, trace=trace, files_to_check=list(files), input_files=[RAW], extra_texts=list(extra),
                                image_total=image_total, system_checks=system_checks, zh=True)


READ_FORECAST = _call("workspace_read", {"path": "forecast.csv"}, "month,forecast\n2026-11,13839.35\n")
RECOMPUTE = _call("python_run", {"code": f"import pandas as pd; df = pd.read_csv('{RAW}') ..."}, "forecast_t23 = 20604.82\n")


# --- 1. Evidence must come from QA's own tool results ------------------------------

def test_grounded_evidence_keeps_the_pass():
    qa = {"decision": "pass", "summary": "ok", "findings": [], "evidence": ["forecast.csv: 2026-11 预测 13,839.35"]}
    result = _verify(qa, [READ_FORECAST])
    assert result["decision"] == "pass"
    assert result["verification"]["evidence_grounded"] == 1 and not result["verification"]["evidence_voided"]


def test_a_number_no_tool_returned_is_voided_and_the_pass_is_not_accepted():
    qa = {"decision": "pass", "summary": "全部满足", "findings": [], "evidence": ["R² = 0.912", "forecast.csv 有 22 行"]}
    result = _verify(qa, [READ_FORECAST])
    assert result["decision"] == "blocked"
    voided = [item["text"] for item in result["verification"]["evidence_voided"]]
    assert voided == ["R² = 0.912", "forecast.csv 有 22 行"]
    assert "找不到依据" in result["summary"]
    assert any(item.startswith("作废证据：R² = 0.912") for item in result["findings"])
    assert result["evidence"] == []


def test_system_facts_and_rounding_count_as_a_basis():
    qa = {"decision": "pass", "summary": "ok", "findings": [], "evidence": ["总额 460.8", "R2 0.87", "87.3%"]}
    result = _verify(qa, [_call("python_run", {"code": "print(r2)"}, "r2=0.8731")], files=(), extra=["sales.csv: column 金额: sum 460.75"])
    assert result["decision"] == "pass", result["verification"]


def test_a_chart_claim_is_checked_against_the_measured_image_count():
    qa = {"decision": "pass", "summary": "报告完整", "findings": [], "evidence": ["趋势图已插入 report.pdf 第 2 页"]}
    trace = [_call("pdf_read_text", {"path": "report.pdf"}, '{"page_count": 3, "pages": [{"page": 2, "text": "Trend", "images": 0}]}')]
    result = _verify(qa, trace, files=("report.pdf",), image_total=0)
    assert result["decision"] == "blocked"
    assert "0 images" in result["verification"]["evidence_voided"][0]["reason"]
    # Saying there is no chart is fine.
    honest = _verify({**qa, "decision": "fail", "evidence": ["report.pdf 没有图表"]}, trace, files=("report.pdf",), image_total=0)
    assert not honest["verification"]["evidence_voided"]


def test_a_pass_without_any_successful_tool_call_or_without_opening_a_file_is_not_accepted():
    qa = {"decision": "pass", "summary": "ok", "findings": [], "evidence": ["checked"]}
    failed = _verify(qa, [_call("workspace_list", {}, '{"success": false, "error": "directory"}', success=False)])
    assert failed["decision"] == "blocked" and "没有成功调用任何工具" in failed["summary"]
    unopened = _verify(qa, [_call("workspace_list", {"directory": "."}, '{"success": true}')], files=("README.md",))
    assert unopened["decision"] == "blocked" and "README.md" in unopened["summary"]


def test_a_table_the_system_measured_counts_as_inspected():
    qa = {"decision": "pass", "summary": "ok", "findings": [], "evidence": ["checked"]}
    trace = [_call("workspace_list", {"directory": "."}, '{"success": true}')]
    result = _verify(qa, trace, files=("sales_clean.csv",), system_checks=["sales_clean.csv: 195 data rows, 3 columns"])
    assert result["decision"] == "pass"


# --- 2. (V2.22.0.0) key numbers were replaced by contract checks: test_contracts_v22200.py ---



# --- 3. blocked only when nothing could be read ---------------------------------------

def test_blocked_with_every_file_read_and_a_concrete_defect_is_a_fail():
    qa = {"decision": "blocked", "summary": "缺少地区分析", "findings": ["R3: 报告没有按地区、渠道的分析"], "evidence": []}
    result = _verify(qa, [READ_FORECAST])
    assert result["decision"] == "fail" and "blocked_to_fail" in result["verification"]["notes"]


def test_blocked_that_only_says_it_could_not_check_stays_blocked():
    qa = {"decision": "blocked", "summary": "脚本出错", "findings": ["R2: 无法验证，脚本超时"], "evidence": []}
    assert _verify(qa, [READ_FORECAST])["decision"] == "blocked"
    unread = {"decision": "blocked", "summary": "x", "findings": ["R1: 报告缺少图表"], "evidence": []}
    assert _verify(unread, [], files=("report.pdf",))["decision"] == "blocked"


# --- 4. QA's tool trace is read from the stored transcript ----------------------------

def test_load_qa_trace_pairs_calls_with_results(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "trace.db")
    database.initialize_database()
    stamp = database.now_iso()
    calls = [{"id": "a", "function": {"name": "workspace_read", "arguments": {"path": "README.md"}}},
             {"id": "b", "function": {"name": "python_run", "arguments": '{"code": "1/0"}'}}]
    with database.connect() as conn:
        conn.execute("PRAGMA foreign_keys=OFF")
        rows = [("assistant", "", json.dumps(calls)), ("tool", "# README", None),
                ("tool", '{"success": false, "error": "ZeroDivisionError"}', None), ("assistant", "{}", None)]
        for index, (role, content, tool_calls) in enumerate(rows):
            conn.execute("INSERT INTO sys_task_execution_messages(id,execution_job_id,sequence_no,role,content,tool_call_json,metadata_json,created_at) VALUES(?,?,?,?,?,?,'{}',?)",
                         (f"m{index}", "job", index, role, content, tool_calls, stamp))
        trace = qv.load_qa_trace(conn, "job")
    assert [(item["name"], item["success"]) for item in trace] == [("workspace_read", True), ("python_run", False)]
    assert json.loads(trace[0]["arguments"]) == {"path": "README.md"}


# --- 5. Programmatic checks against the specification ---------------------------------

def _pdf(path, with_image):
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    page = canvas.Canvas(str(path), pagesize=A4)
    page.drawString(72, 760, "Monthly revenue trend")
    if with_image:
        from PIL import Image
        image = path.with_suffix(".png")
        Image.new("RGB", (40, 20), "blue").save(image)
        page.drawImage(str(image), 72, 600, width=120, height=60)
    page.save()


def test_a_report_without_the_chart_its_spec_asks_for_fails_before_qa(tmp_path):
    pytest.importorskip("reportlab")
    pytest.importorskip("PIL")
    report = tmp_path / "report.pdf"
    spec = {"outputs": [{"file": "report.pdf", "must_contain": "summary, monthly trend chart and driver table"}]}
    _pdf(report, with_image=False)
    checks = deliverable_checks.check_deliverables([report])
    assert any("0 embedded images" in line for line in checks["facts"])
    assert "contains 0 images/charts" in deliverable_checks.check_against_spec([report], spec)["defects"][0]
    _pdf(report, with_image=True)
    assert deliverable_checks.count_images(report) == 1
    assert deliverable_checks.check_against_spec([report], spec)["defects"] == []


def test_listed_columns_and_explicit_row_counts_are_checked(tmp_path):
    table = tmp_path / "monthly_totals.csv"
    table.write_text("month,revenue\n2025-01,10\n2025-02,12\n", encoding="utf-8")
    spec = {"outputs": [{"file": "monthly_totals.csv", "must_contain": "month, t, revenue for every month"}],
            "checks": ["monthly_totals.csv has 22 rows, one per month", "revenue sums to the input total"]}
    defects = deliverable_checks.check_against_spec([table], spec)["defects"]
    assert any("missing columns required by the specification: t" in item for item in defects)
    assert any("expects 22 rows, the file has 2" in item for item in defects)
    # Prose is not mistaken for a column list, and "one row per month" is not a total.
    prose = {"outputs": [{"file": "monthly_totals.csv", "must_contain": "a clear table of monthly revenue"}],
             "checks": ["monthly_totals.csv has 1 row per month"]}
    assert deliverable_checks.check_against_spec([table], prose)["defects"] == []


def test_pdf_read_text_says_when_it_returned_everything(tmp_path):
    pytest.importorskip("reportlab")
    from backend.tools import file_management_tools, pdf_tools
    _pdf(tmp_path / "report.pdf", with_image=False)
    manager = file_management_tools.WorkspaceFileManager(tmp_path, tmp_path / "state")
    result = pdf_tools.read_pdf_text(manager, "report.pdf")
    assert result["complete"] is True and result["total_chars"] == len("Monthly revenue trend")
    assert "ALL the text" in result["note"] and "没有截断" in result["note"]
    partial = pdf_tools.read_pdf_text(manager, "report.pdf", pages=[1])
    assert partial["complete"] is True and "requested page" in partial["note"]


# --- 6. Key numbers in the Task specification -----------------------------------------

# --- 7. The QA run: no deliverable, format repair, verification ------------------------

@pytest.fixture()
def qa_env(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from backend.orchestration import project_orchestrator as orchestrator

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "qa.db")
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path / "ws"))
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('p','零售销售分析',?,?)", (stamp, stamp))
        agent = conn.execute("SELECT id FROM sys_agents WHERE role='data_analyst' LIMIT 1").fetchone()[0]
        conn.execute("UPDATE sys_agents SET status='available' WHERE role='qa_agent'")
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,status,completion_criteria,qa_required,qa_status,deliverables_json,spec_json,created_at,updated_at) VALUES('t','p','预测','under_review','x',1,'pending','[\"forecast.csv\"]',?,?,?)",
                     (json.dumps({"goal": "预测下月销售额", "review_points": ["月份按年-月分组"]}), stamp, stamp))
        conn.execute("INSERT INTO sys_task_execution_contexts(id,project_id,task_id,context_version,context_payload_json,created_at,updated_at) VALUES('c','p','t',1,'{}',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_task_execution_jobs(id,project_id,task_id,execution_id,context_id,assigned_agent_id,status,attempt_number,created_at,output_artifacts_json) VALUES('j','p','t','e','c',?,'succeeded',1,?,'[]')", (agent, stamp))
        conn.execute("INSERT INTO sys_task_executions(id,task_id,agent_id,attempt_number,execution_status,started_at,execution_job_id,context_id) VALUES('e','t',?,1,'succeeded',?,'j','c')", (agent, stamp))
        conn.execute("INSERT INTO sys_task_execution_results(id,execution_id,task_id,project_id,agent_id,result_text,result_json,created_at) VALUES('r','e','t','p',?,'done','{}',?)", (agent, stamp))
    state = {"replies": [], "dispatches": 0, "repairs": []}

    class Registry:
        def get(self, agent_id):
            return SimpleNamespace(agent_id=agent_id, enabled=True, model="qa-model")

    class Dispatcher:
        def __init__(self, *_a, **_k):
            pass

        async def dispatch(self, **kwargs):
            state["dispatches"] += 1
            state["prompt"] = kwargs["task"]
            return {"success": True, "content": state["replies"].pop(0)}

    async def repair(model, text):
        state["repairs"].append((model, text))
        return state["repair_reply"]

    monkeypatch.setattr(orchestrator, "_agent_registry", lambda: Registry())
    monkeypatch.setattr(orchestrator, "AgentDispatcher", Dispatcher)
    monkeypatch.setattr(orchestrator, "_call_qa_format_repair", repair)
    monkeypatch.setattr(orchestrator, "load_qa_trace", lambda _conn, _job: [READ_FORECAST, RECOMPUTE])
    # V2.21.1.2: QA's recompute counts only from a script that reads the user's raw input.
    monkeypatch.setattr(orchestrator, "_project_input_files", lambda _pid: [orchestrator._project_artifact_dir("p") / RAW])
    return orchestrator, state


def _task():
    with database.connect() as conn:
        return dict(conn.execute("SELECT status,qa_status FROM sys_tasks WHERE id='t'").fetchone())


def test_a_task_without_a_deliverable_is_rework_without_a_qa_run(qa_env):
    orchestrator, state = qa_env
    result = asyncio.run(orchestrator._run_independent_task_qa("t", {"execution_id": "e", "execution_job_id": "j"}))
    assert result["decision"] == "fail" and result.get("no_deliverable") and state["dispatches"] == 0
    assert _task() == {"status": "rework_required", "qa_status": "failed"}


def test_a_verdict_in_the_wrong_format_is_rewritten_once(qa_env):
    orchestrator, state = qa_env
    folder = orchestrator._project_artifact_dir("p")
    folder.mkdir(parents=True)
    (folder / "forecast.csv").write_text("month,forecast\n2026-11,20604.9\n", encoding="utf-8")
    monkeypatch_trace = [_call("workspace_read", {"path": "forecast.csv"}, "2026-11,20604.9"), RECOMPUTE]
    orchestrator_load = orchestrator.load_qa_trace
    try:
        orchestrator.load_qa_trace = lambda _conn, _job: monkeypatch_trace
        state["replies"] = ["检查完成：全部通过。预测 20604.9，重算 20604.82。"]
        state["repair_reply"] = json.dumps({"decision": "pass", "summary": "全部通过", "findings": [], "evidence": ["forecast.csv 20604.9"],
                                            "review_results": [{"point": "月份按年-月分组", "result": "pass", "evidence": "第 3 行 to_period('M')"}]})
        result = asyncio.run(orchestrator._run_independent_task_qa("t", {"execution_id": "e", "execution_job_id": "j"}))
    finally:
        orchestrator.load_qa_trace = orchestrator_load
    assert state["repairs"] and state["repairs"][0][0] == "qa-model"
    assert result["decision"] == "pass" and result.get("format_repaired")
    assert _task() == {"status": "completed", "qa_status": "passed"}


def test_a_specialist_reply_without_any_file_is_rework(tmp_path, monkeypatch):
    from backend.orchestration import project_orchestrator as orchestrator
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "exec.db")
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path / "ws"))
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        agent = conn.execute("SELECT id FROM sys_agents WHERE role='developer' LIMIT 1").fetchone()
        conn.execute("INSERT INTO sys_projects(id,name,status,created_at,updated_at) VALUES('p','x','active',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,description,status,completion_criteria,created_at,updated_at) VALUES('t','p','分析','做分析','x','not_started','x',?,?)".replace("'x','not_started','x'", "'not_started','x'"), (stamp, stamp))
        conn.execute("INSERT INTO sys_task_assignments(id,task_id,agent_id,assignment_type,assigned_at) VALUES('a','t',?,'primary',?)", (agent["id"], stamp))
        conn.execute("INSERT INTO sys_project_execution_runs(id,project_id,status,started_at,initiated_by) VALUES('run','p','active',?,'main_agent')", (stamp,))

    class Agent:
        enabled = True
        model = "m"

    class Registry:
        def get(self, _agent_id):
            return Agent()

        def list_agents(self):
            return []

    class Dispatcher:
        async def dispatch(self, **_kwargs):
            return {"success": True, "content": "分析完成：销售额随月份上升。"}

    monkeypatch.setattr(orchestrator, "_require_authorized", lambda _pid: None)
    monkeypatch.setattr(orchestrator, "_agent_registry", lambda: Registry())
    monkeypatch.setattr(orchestrator, "AgentRuntime", lambda *_a, **_k: object())
    monkeypatch.setattr(orchestrator, "AgentDispatcher", lambda *_a, **_k: Dispatcher())
    result = asyncio.run(orchestrator.execute_project_task("t"))
    assert result["success"] is False and "No deliverable" in result["result"]["error"]
    assert result["task_status"] == "rework_required"
