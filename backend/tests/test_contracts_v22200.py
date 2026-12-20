"""V2.22.0.0: Task contracts, system checks, the Specialist's self-check, QA as method review,
failure kinds, accept-on-contract, after-action readback and the eval suite."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from backend import database
from backend.orchestration import checks as checks_module


# --- The eval suite is a regression test ------------------------------------------------------

def test_the_eval_suite_misses_no_defect_and_raises_no_false_alarm():
    from backend.evals.run import run_all
    report = run_all()
    for layer, data in report["metrics"].items():
        assert data["missed"] == [], f"{layer} missed {data['missed']}"
        assert data["false_alarms"] == [], f"{layer} false alarms {data['false_alarms']}"
        assert data["wrong_decision"] == [], f"{layer} wrong decision {data['wrong_decision']}"
    assert report["metrics"]["L1"]["defect_cases"] >= 10 and report["metrics"]["L1"]["correct_cases"] >= 8


# --- The catalogue ----------------------------------------------------------------------------

def test_planned_checks_are_validated_against_files_and_columns():
    ok = checks_module.validate_check(
        {"type": "sum_equals", "file": "m.csv", "column": "net_sales", "source_file": "orders.csv", "source_column": "net_sales"},
        outputs={"m.csv"}, readable={"orders.csv"}, columns_of={"orders.csv": ["order_date", "net_sales"]})
    assert ok == []
    bad = checks_module.validate_check(
        {"type": "sum_equals", "file": "m.csv", "column": "net_sales", "source_file": "orders.csv", "source_column": "revenue"},
        outputs={"m.csv"}, readable={"orders.csv"}, columns_of={"orders.csv": ["order_date", "net_sales"]})
    assert bad and any("revenue" in item for item in bad)
    unknown = checks_module.validate_check({"type": "looks_right", "file": "m.csv"}, outputs={"m.csv"}, readable=set(), columns_of={})
    assert unknown


def test_derived_checks_come_from_the_outputs():
    spec = {"outputs": [{"file": "monthly.csv", "must_contain": "columns: month, t, revenue with t from 1 to 24"},
                        {"file": "report.pdf", "must_contain": "summary and a trend chart"}]}
    derived = {(item["type"], item["file"]) for item in checks_module.derived_checks(spec)}
    assert ("file_exists", "monthly.csv") in derived and ("column_range", "monthly.csv") in derived
    assert ("image_count", "report.pdf") in derived


def test_a_checker_crash_is_unverified_not_a_failure(tmp_path):
    (tmp_path / "a.csv").write_text("x\n1\n", encoding="utf-8")
    results = checks_module.run_checks([{"type": "image_count", "file": "a.csv"}], tmp_path)
    assert results[0]["status"] == "error"


# --- A project with one Task under contract ----------------------------------------------------

PID = "proj-c-0001"
SPEC = {"goal": "Monthly totals", "outputs": [{"file": "monthly.csv", "must_contain": "month and revenue"}],
        "checks": [{"type": "sum_equals", "file": "monthly.csv", "column": "revenue", "source_file": "orders.csv", "source_column": "revenue"}],
        "review_points": ["months are grouped by year-month"], "pinned_choices": ["keep every order"]}


@pytest.fixture()
def project(tmp_path, monkeypatch):
    from backend.orchestration import project_orchestrator as orchestrator
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "c.db")
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path / "ws"))
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('proj-c-0001','月度汇总',?,?)", (stamp, stamp))
        agent = conn.execute("SELECT id FROM sys_agents WHERE role='data_analyst' LIMIT 1").fetchone()[0]
        conn.execute("UPDATE sys_agents SET status='available' WHERE role='qa_agent'")
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,status,completion_criteria,qa_required,qa_status,deliverables_json,spec_json,created_at,updated_at) "
                     "VALUES('t','proj-c-0001','月度汇总','under_review','x',1,'pending','[\"monthly.csv\"]',?,?,?)", (json.dumps(SPEC), stamp, stamp))
        conn.execute("INSERT INTO sys_task_assignments(id,task_id,agent_id,assignment_type,assigned_at) VALUES('a','t',?,'primary',?)", (agent, stamp))
        conn.execute("INSERT INTO sys_task_execution_contexts(id,project_id,task_id,context_version,context_payload_json,created_at,updated_at) VALUES('c','proj-c-0001','t',1,'{}',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_task_execution_jobs(id,project_id,task_id,execution_id,context_id,assigned_agent_id,status,attempt_number,created_at,output_artifacts_json) VALUES('j','proj-c-0001','t','e','c',?,'succeeded',1,?,'[]')", (agent, stamp))
        conn.execute("INSERT INTO sys_task_executions(id,task_id,agent_id,attempt_number,execution_status,started_at,execution_job_id,context_id) VALUES('e','t',?,1,'succeeded',?,'j','c')", (agent, stamp))
        conn.execute("INSERT INTO sys_task_execution_results(id,execution_id,task_id,project_id,agent_id,result_text,result_json,created_at) VALUES('r','e','t','proj-c-0001',?,'done','{}',?)", (agent, stamp))
    folder = orchestrator._project_artifact_dir(PID)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "orders.csv").write_text("order_date,revenue\n2025-01-03,10\n2025-01-09,5\n2025-02-01,7\n", encoding="utf-8")
    return orchestrator, folder


def test_the_specialist_runs_its_contract_checks_before_finishing(project):
    from backend.tools.task_check_tools import register_task_check_tools
    from backend.tools.tool_manager import ToolManager
    _orchestrator, folder = project
    manager = ToolManager()
    register_task_check_tools(manager, PID, "t")
    (folder / "monthly.csv").write_text("month,revenue\n2025-01,10\n2025-02,7\n", encoding="utf-8")
    first = manager.execute_result("run_task_checks", {})["result"]
    assert first["failed"] == 1 and any(line.startswith("FAIL") and "revenue" in line for line in first["checks"])
    (folder / "monthly.csv").write_text("month,revenue\n2025-01,15\n2025-02,7\n", encoding="utf-8")
    second = manager.execute_result("run_task_checks", {})["result"]
    assert second["failed"] == 0 and second["passed"] >= 2
    with database.connect() as conn:
        stages = [row[0] for row in conn.execute("SELECT stage FROM sys_task_check_results WHERE task_id='t'")]
    assert stages == ["self_check", "self_check"]


def _qa_dispatch(orchestrator, monkeypatch, replies, state):
    class Registry:
        def get(self, agent_id):
            return SimpleNamespace(agent_id=agent_id, enabled=True, model="qa-model")

    class Dispatcher:
        def __init__(self, *_a, **_k):
            pass

        async def dispatch(self, **kwargs):
            state["prompt"] = kwargs["task"]
            state["context"] = kwargs.get("context")
            return {"success": True, "content": replies.pop(0)}

    monkeypatch.setattr(orchestrator, "_agent_registry", lambda: Registry())
    monkeypatch.setattr(orchestrator, "AgentDispatcher", Dispatcher)


@pytest.mark.zh_ui
def test_qa_gets_the_contract_results_the_script_and_the_review_points(project, monkeypatch):
    from backend.orchestration.contracts import run_contract
    from backend.tools.python_tools import saved_script_paths
    orchestrator, folder = project
    (folder / "monthly.csv").write_text("month,revenue\n2025-01,15\n2025-02,7\n", encoding="utf-8")
    run_contract(PID, "t", SPEC, folder, execution_id="e", stage="system")
    script_path, _ = saved_script_paths(orchestrator.get_agent_workspace(), PID, "t")
    script_path.parent.mkdir(parents=True, exist_ok=True)
    script_path.write_text("import pandas as pd\ndf = pd.read_csv('orders.csv')\ndf['m'] = pd.to_datetime(df.order_date).dt.month\n", encoding="utf-8")
    trace = [{"name": "workspace_read", "arguments": '{"path": "monthly.csv"}', "result": "month,revenue\n2025-01,15\n2025-02,7", "success": True}]
    monkeypatch.setattr(orchestrator, "load_qa_trace", lambda _c, _j: trace)
    reply = json.dumps({"decision": "pass", "summary": "ok", "findings": [], "evidence": ["monthly.csv 2025-01 15"],
                        "review_results": [{"point": "months are grouped by year-month", "result": "fail",
                                            "evidence": "line 3: dt.month groups January of every year together"}]})
    state: dict = {}
    _qa_dispatch(orchestrator, monkeypatch, [reply], state)
    result = asyncio.run(orchestrator._run_independent_task_qa("t", {"execution_id": "e", "execution_job_id": "j"}))
    payload = state["prompt"] + (state.get("context") or "")
    assert "contract_check_results" in payload and "specialist_script" in payload and "   3: df['m']" in payload
    assert "months are grouped by year-month" in payload and "keep every order" in payload
    assert "key_numbers" not in payload
    # A review point failed with evidence: the pass becomes a fail, recorded as a deliverable defect.
    assert result["decision"] == "fail" and result["findings"][0].startswith("审查点「months are grouped by year-month」不通过")
    with database.connect() as conn:
        kind = conn.execute("SELECT failure_kind FROM sys_task_quality_reviews WHERE task_id='t' ORDER BY created_at DESC LIMIT 1").fetchone()[0]
    assert kind == "deliverable_defect"


@pytest.mark.zh_ui
def test_two_incomplete_qa_reviews_pass_on_the_contract_when_every_check_passed(project):
    from backend.orchestration.contracts import run_contract
    orchestrator, folder = project
    (folder / "monthly.csv").write_text("month,revenue\n2025-01,15\n2025-02,7\n", encoding="utf-8")
    run_contract(PID, "t", SPEC, folder, execution_id="e", stage="system")
    accepted = orchestrator._accept_on_contract("t", {"execution_id": "e"})
    assert accepted and accepted["decision"] == "pass" and accepted["unverified"] == ["method_review"]
    with database.connect() as conn:
        task = conn.execute("SELECT status,qa_status FROM sys_tasks WHERE id='t'").fetchone()
        review = conn.execute("SELECT status,failure_kind,findings_json FROM sys_task_quality_reviews WHERE task_id='t'").fetchone()
    assert (task["status"], task["qa_status"]) == ("completed", "passed")
    assert review["failure_kind"] == "qa_incomplete" and "未核实" in review["findings_json"]


def test_without_passing_contract_checks_the_user_decides(project):
    from backend.orchestration.contracts import run_contract
    orchestrator, folder = project
    (folder / "monthly.csv").write_text("month,revenue\n2025-01,10\n2025-02,7\n", encoding="utf-8")
    run_contract(PID, "t", SPEC, folder, execution_id="e", stage="system")
    assert orchestrator._accept_on_contract("t", {"execution_id": "e"}) is None


def test_the_main_agent_sees_the_task_as_it_stands_after_an_action(project):
    from backend.main import _task_after_action
    after = _task_after_action("t")
    assert after["name"] == "月度汇总" and after["status"] == "under_review" and after["assignee"]
    assert _task_after_action("nope") == {"task_id": "nope", "found": False}


def test_recovery_names_the_failure_kind():
    from backend.main import _failure_kind_of
    assert _failure_kind_of("qa_failed", {}) == "deliverable_defect"
    assert _failure_kind_of("blocked", {"failure_kind": "system_fault"}) == "system_fault"
    assert _failure_kind_of("blocked", {"qa_result": {"failure_kind": "qa_incomplete"}}) == "qa_incomplete"
