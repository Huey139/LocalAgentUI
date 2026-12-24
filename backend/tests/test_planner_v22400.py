"""Step planner (V2.22.4.0; V2.22.5.0 shape): think (prose) → interface → one brief per Task →
structure check. Only problems that make the plan impossible to run block it; acceptance checks are
proposed by the Specialist after reading the data, not written at planning time."""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import pytest

from backend import database
from backend.services import planner

PID = "proj-plan-0001"
CSV = "order_id,order_date,store_type,net_sales\n" + "".join(f"{i},2025-{(i % 12) + 1:02d}-03,社区,{10 + i}\n" for i in range(1, 49))

INTERFACE = {
    "approach": "T1 aggregates orders by month, T2 fits a trend and forecasts, T3 writes the report.",
    "tasks": [
        {"task_key": "T1", "name": "Monthly totals", "summary": "Aggregate net_sales by calendar month.", "requirements": ["R1"],
         "depends_on": [], "inputs": ["coffee_sales.csv"],
         "outputs": [{"file": "monthly_sales.csv", "columns": ["month", "t", "orders", "net_sales"], "content": "one row per month"}],
         "capability": "data_analysis", "effort": "small"},
        {"task_key": "T2", "name": "Trend forecast", "summary": "Linear trend on t, forecast t=13.", "requirements": ["R2"],
         "depends_on": ["T1"], "inputs": ["monthly_sales.csv"],
         "outputs": [{"file": "forecast.csv", "columns": ["month", "t", "forecast"], "content": "forecast for t=13"}],
         "capability": "data_analysis", "effort": "medium"},
        {"task_key": "T3", "name": "Report", "summary": "Write the PDF report.", "requirements": ["R3"],
         "depends_on": ["T2"], "inputs": ["monthly_sales.csv", "forecast.csv"],
         "outputs": [{"file": "sales_report.pdf", "content": "trend chart and forecast"}],
         "capability": "data_analysis", "effort": "small"},
    ],
}

BRIEFS = {
    "T1": {"goal": "Monthly totals in monthly_sales.csv", "description": "Monthly totals of coffee orders.",
           "approach": ["Read coffee_sales.csv with pandas", "Group by calendar month, count orders, sum net_sales, number months t"],
           "outputs": [{"file": "monthly_sales.csv", "must_contain": "columns month, t, orders, net_sales; one row per month"}],
           "out_of_scope": ["forecasting"], "done_when": "monthly_sales.csv has one row per month"},
    "T2": {"goal": "Forecast t=13", "description": "Trend forecast.", "approach": ["Fit a linear trend of net_sales on t", "Predict t=13"],
           "outputs": [{"file": "forecast.csv", "must_contain": "month, t, forecast for t=13"}],
           "key_choices": ["ordinary least squares, degree 1"], "done_when": "forecast.csv holds the t=13 forecast"},
    "T3": {"goal": "sales_report.pdf with chart and forecast", "description": "PDF report.",
           "approach": ["Draw the monthly trend", "Build the PDF with report_build"],
           "outputs": [{"file": "sales_report.pdf", "must_contain": "trend chart with forecast point and conclusion"}],
           "done_when": "the PDF has the chart and the forecast"},
}


class Model:
    """Scripted model: answers by step."""

    def __init__(self, think_text="T1 monthly totals; T2 linear trend; T3 report.", think_empty_first=False,
                 interface=None, briefs=None, fail_brief=None):
        self.calls: list[dict] = []
        self.think_text = think_text
        self.think_empty_first = think_empty_first
        self.interface = interface or INTERFACE
        self.briefs = briefs if briefs is not None else BRIEFS
        self.fail_brief = fail_brief

    async def __call__(self, messages, *, schema=None, think=False, num_predict=4096):
        # V2.22.11.0: with a Chinese interface the planner asks for Chinese text; compare the English base prompt.
        system = {planner._in_project_language(p): p for p in (planner.THINK_SYSTEM, planner.BRIEF_SYSTEM)}.get(
            messages[0]["content"], messages[0]["content"])
        self.calls.append({"system": system, "user": messages[1]["content"], "schema": schema, "think": think, "num_predict": num_predict})
        if system == planner.THINK_SYSTEM:
            if self.think_empty_first and sum(1 for c in self.calls if c["system"] == planner.THINK_SYSTEM) == 1:
                return ""
            return self.think_text
        if system == planner.INTERFACE_SYSTEM:
            return json.dumps(self.interface)
        key = re.search(r'THIS TASK: \{"task_key": "([^"]+)"', messages[1]["content"]).group(1)
        if key == self.fail_brief:
            raise RuntimeError("model timed out")
        return json.dumps(self.briefs.get(key) or {})


@pytest.fixture()
def project(tmp_path, monkeypatch):
    from backend.services.resource_registry import bind_resource_to_project, register_file
    workspace = tmp_path / "ws"
    monkeypatch.setenv("AGENT_WORKSPACE", str(workspace))
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "plan.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,objective,created_at,updated_at) VALUES(?,?,?,?,?)",
                     (PID, "Coffee", "Analyse coffee sales and forecast next month", stamp, stamp))
    folder = workspace / "workspaces" / PID / "artifacts"
    folder.mkdir(parents=True)
    (folder / "coffee_sales.csv").write_text(CSV, encoding="utf-8")
    resource = register_file(folder / "coffee_sales.csv", f"workspaces/{PID}/artifacts/coffee_sales.csv")
    bind_resource_to_project(PID, resource["resource_id"], purpose="input", selection={"name": "coffee_sales.csv"})
    from backend.services import requirements as req
    req.save_project_requirements(PID, ["Monthly totals in monthly_sales.csv", "Linear trend forecast for t=13", "PDF report with chart"])
    return folder


def _run(model, project_folder):
    from backend.project_api import _plan_context_files
    from backend.services import requirements as req
    available, facts = _plan_context_files(PID)
    return asyncio.run(planner.plan_project(
        model, project_id=PID, objective="Analyse coffee sales", requirements=req.project_requirements(PID),
        facts=facts, available_files=available, capabilities=["data_analysis", "quality_assurance"]))


def test_the_plan_is_think_interface_and_one_brief_per_task(project):
    model = Model()
    result = _run(model, project)
    assert "error" not in result, result.get("problems")
    assert [task["task_key"] for task in result["tasks"]] == ["T1", "T2", "T3"]
    steps = [c["system"] for c in model.calls]
    assert steps[0] == planner.THINK_SYSTEM and model.calls[0]["think"] is True and model.calls[0]["schema"] is None
    assert steps[1] == planner.INTERFACE_SYSTEM and model.calls[1]["schema"] is planner.INTERFACE_SCHEMA
    assert steps[2:] == [planner.BRIEF_SYSTEM] * 3 and len(model.calls) == 5   # no rewrite rounds
    t2 = next(task for task in result["tasks"] if task["task_key"] == "T2")
    assert t2["inputs"][0] == {"file": "monthly_sales.csv", "columns": [], "source": "T1"}
    assert "checks" not in t2 and t2["pinned_choices"] == ["ordinary least squares, degree 1"]
    assert {"task_key": "T3", "depends_on": "T2"} in result["dependencies"] and {"task_key": "T3", "depends_on": "T1"} in result["dependencies"]


def test_briefs_never_see_each_other_and_the_context_does_not_grow(project):
    model = Model()
    _run(model, project)
    briefs = [c for c in model.calls if c["system"] == planner.BRIEF_SYSTEM]
    assert "Group by calendar month" not in briefs[2]["user"]
    sizes = [len(c["user"]) for c in briefs]
    assert max(sizes) - min(sizes) < 600


def test_a_failed_or_empty_brief_does_not_block_the_plan(project):
    model = Model(fail_brief="T2", briefs={"T1": BRIEFS["T1"]})
    result = _run(model, project)
    assert "error" not in result, result.get("problems")
    t2 = next(task for task in result["tasks"] if task["task_key"] == "T2")
    t3 = next(task for task in result["tasks"] if task["task_key"] == "T3")
    assert t2["goal"] == "Linear trend on t, forecast t=13." and t2["outputs"][0]["file"] == "forecast.csv"
    assert t3["outputs"][0]["must_contain"] == "trend chart and forecast"


def test_an_empty_thinking_reply_is_asked_again_with_thinking_kept(project):
    model = Model(think_empty_first=True)
    result = _run(model, project)
    thinks = [c for c in model.calls if c["system"] == planner.THINK_SYSTEM]
    assert len(thinks) == 2 and all(c["think"] for c in thinks) and "error" not in result


def test_an_input_nobody_provides_is_corrected_in_the_interface(project):
    bad = json.loads(json.dumps(INTERFACE))
    bad["tasks"][0]["inputs"] = ["coffee_orders.csv"]

    class BadFirst(Model):
        interfaces = 0

        async def __call__(self, messages, **kw):
            if messages[0]["content"] == planner.INTERFACE_SYSTEM:
                self.calls.append({"system": messages[0]["content"], "user": messages[1]["content"], **kw})
                BadFirst.interfaces += 1
                return json.dumps(bad if BadFirst.interfaces == 1 else INTERFACE)
            return await super().__call__(messages, **kw)

    model = BadFirst()
    result = _run(model, project)
    second = [c for c in model.calls if c["system"] == planner.INTERFACE_SYSTEM][1]
    assert "coffee_orders.csv, which is neither uploaded data nor an output of another Task" in second["user"]
    assert "error" not in result


@pytest.mark.zh_ui
def test_the_planner_saves_the_plan_and_starts_through_the_chat(project, monkeypatch):
    from unittest.mock import patch
    from backend import main
    model = Model()

    async def fake_call(messages, **kw):
        return await model(messages, **kw)

    started = []

    async def fake_start(project_id, payload):
        started.append(project_id)
        return {"success": True}

    main._write_chats([{"id": "c1", "title": "t", "category": "Work", "project_id": PID, "project_name": "Coffee",
                        "created_at": main._now(), "updated_at": main._now(), "messages": []}])
    with patch.object(main, "_planner_call_model", fake_call), patch.object(main, "start_or_resume_project_workflow", fake_start), \
            patch.object(main, "_stream_ollama_chat_completion", side_effect=AssertionError("no Main Agent turn")):
        asyncio.run(main._send_message_impl("c1", main.SendMessage(content="重新规划")))
    with database.connect() as conn:
        names = [row[0] for row in conn.execute("SELECT name FROM sys_tasks WHERE project_id=? ORDER BY name", (PID,))]
    assert names == ["Monthly totals", "Report", "Trend forecast"] and started == [PID]
    reply = [m for m in main._read_chats()[0]["messages"] if m["role"] == "assistant"][-1]["content"]
    assert reply.startswith("已生成任务计划（3 个任务")
    assert (project / ".planning" / "plan.md").read_text(encoding="utf-8").startswith("T1 monthly totals")

