"""V2.22.5.0: planning and acceptance work for any kind of project, not only sales forecasts.

Four projects with nothing in common with the coffee case (an Excel clean-up, a document summary,
a classification model, a multi-file merge) are planned with a scripted model. None of their
briefs contain a structured check, and all of them must save. Only a plan that cannot run is
refused. The Specialist's propose_acceptance adds checks after the data is known.
"""
from __future__ import annotations

import asyncio
import json
import re

import pytest

from backend import database
from backend.services import planner, task_spec


def _task(key, name, inputs, outputs, depends=(), capability="data_analysis"):
    return {"task_key": key, "name": name, "summary": f"{name}.", "requirements": [], "depends_on": list(depends),
            "inputs": list(inputs), "outputs": [{"file": file, "columns": cols} for file, cols in outputs],
            "capability": capability, "effort": "medium"}


PROJECTS = {
    "excel_cleanup": {
        "files": {"budget_2026.xlsx": None},
        "tasks": [_task("T1", "Clean and format the budget", ["budget_2026.xlsx"], [("budget_2026_clean.xlsx", [])])],
    },
    "document_summary": {
        "files": {"meeting_notes.txt": "Decisions: ship in March. Owners: Ana, Ben.\n"},
        "tasks": [_task("T1", "Summarise the meeting notes", ["meeting_notes.txt"], [("summary.md", [])], capability="writing")],
    },
    "classification": {
        "files": {"churn.csv": "customer_id,tenure,plan,churned\n" + "".join(f"{i},{i % 40},basic,{i % 2}\n" for i in range(60))},
        "tasks": [
            _task("T1", "Train a churn classifier", ["churn.csv"], [("predictions.csv", ["customer_id", "p_churn"]), ("metrics.json", [])]),
            _task("T2", "Write the model report", ["predictions.csv", "metrics.json"], [("model_report.html", [])], depends=["T1"]),
        ],
    },
    "multi_file_merge": {
        "files": {"sales_q1.csv": "region,amount\nN,10\nS,20\n", "sales_q2.csv": "region,amount\nN,15\nS,25\n"},
        "tasks": [
            _task("T1", "Merge the quarters", ["sales_q1.csv", "sales_q2.csv"], [("sales_h1.csv", ["region", "quarter", "amount"])]),
            _task("T2", "Pivot by region", ["sales_h1.csv"], [("pivot.xlsx", [])], depends=["T1"]),
        ],
    },
}


class Scripted:
    def __init__(self, interface):
        self.interface = interface

    async def __call__(self, messages, *, schema=None, think=False, num_predict=4096):
        system = messages[0]["content"]
        if system == planner.THINK_SYSTEM:
            return "One Task per deliverable."
        if system == planner.INTERFACE_SYSTEM:
            return json.dumps(self.interface)
        key = re.search(r'THIS TASK: \{"task_key": "([^"]+)"', messages[1]["content"]).group(1)
        task = next(item for item in self.interface["tasks"] if item["task_key"] == key)
        return json.dumps({"goal": task["name"], "description": task["summary"], "approach": ["Look at the input", "Produce the output"],
                           "outputs": [{"file": out["file"], "must_contain": "what the user asked for"} for out in task["outputs"]],
                           "done_when": "the output file is written"})


def _project(tmp_path, monkeypatch, pid, files):
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setattr(database, "DB_PATH", tmp_path / f"{pid}.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,objective,created_at,updated_at) VALUES(?,?,?,?,?)", (pid, pid, pid, stamp, stamp))
    folder = tmp_path / "ws" / "workspaces" / pid / "artifacts"
    folder.mkdir(parents=True)
    for name, content in files.items():
        if name.endswith(".xlsx"):
            import openpyxl
            book = openpyxl.Workbook()
            book.active.append(["item", "amount"])
            book.save(folder / name)
        else:
            (folder / name).write_text(content, encoding="utf-8")
    return folder


@pytest.mark.parametrize("kind", sorted(PROJECTS))
def test_every_kind_of_project_is_planned_and_saved_without_checks(kind, tmp_path, monkeypatch):
    from backend.project_api import _plan_context_files, create_project_task_plan
    pid = f"proj-{kind}"
    _project(tmp_path, monkeypatch, pid, PROJECTS[kind]["files"])
    interface = {"approach": "simple", "tasks": json.loads(json.dumps(PROJECTS[kind]["tasks"]))}
    available, facts = _plan_context_files(pid)
    result = asyncio.run(planner.plan_project(Scripted(interface), project_id=pid, objective=kind, requirements=[],
                                              facts=facts, available_files=available, capabilities=["data_analysis", "writing"]))
    assert "error" not in result, result.get("problems")
    saved = create_project_task_plan(pid, result["tasks"], result["dependencies"], require_spec=True)
    assert saved["success"] and saved["task_count"] == len(PROJECTS[kind]["tasks"])


def test_a_plan_that_reads_a_file_nobody_has_is_refused_with_the_reason(tmp_path, monkeypatch):
    from backend.project_api import _plan_context_files
    pid = "proj-missing"
    _project(tmp_path, monkeypatch, pid, {"notes.txt": "x"})
    interface = {"approach": "x", "tasks": [_task("T1", "Summarise", ["minutes.docx"], [("summary.md", [])])]}

    class NoFix(Scripted):
        pass

    available, facts = _plan_context_files(pid)
    result = asyncio.run(planner.plan_project(NoFix(interface), project_id=pid, objective="x", requirements=[],
                                              facts=facts, available_files=available, capabilities=["writing"]))
    assert result.get("error")


def test_plan_rules_are_labelled_and_only_universal_rules_block():
    for name, rule in task_spec.PLAN_RULES.items():
        assert set(rule) == {"blocking", "scope", "origin"} and rule["origin"], name
        if rule["blocking"]:
            assert rule["scope"] == "universal", name
    domain = [name for name, rule in task_spec.PLAN_RULES.items() if rule["scope"] != "universal"]
    assert domain and not any(task_spec.PLAN_RULES[name]["blocking"] for name in domain)


def test_the_specialist_agrees_on_done_after_reading_the_data(tmp_path, monkeypatch):
    from backend.orchestration.checks import contract_checks
    from backend.tools.task_check_tools import register_task_check_tools
    pid, tid = "proj-accept", "task-accept"
    folder = _project(tmp_path, monkeypatch, pid, {"sales_q1.csv": "region,amount\nN,10\nS,20\n"})
    spec = {"goal": "Totals per region", "outputs": [{"file": "totals.csv", "must_contain": "region, amount"}]}
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,description,spec_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                     (tid, pid, "Totals", "Totals", json.dumps(spec), stamp, stamp))

    class Manager:
        tools = {}

        def register(self, name, _description, _schema, handler):
            self.tools[name] = handler

    manager = Manager()
    register_task_check_tools(manager, pid, tid)
    answer = manager.tools["propose_acceptance"]({
        "criteria": ["the total of amount equals the source total", "one row per region"],
        "checks": [{"type": "sum_equals", "file": "totals.csv", "column": "amount", "source_file": "sales_q1.csv", "source_column": "amount"},
                   {"type": "sum_equals", "file": "totals.csv", "column": "amount", "source_file": "sales_q1.csv", "source_column": "amt"},
                   {"type": "row_count"}]})
    assert len(answer["accepted_checks"]) == 1 and len(answer["dropped_checks"]) == 2
    with database.connect() as conn:
        saved = json.loads(conn.execute("SELECT spec_json FROM sys_tasks WHERE id=?", (tid,)).fetchone()[0])
    assert saved["acceptance"][0].startswith("the total of amount")
    assert [check["type"] for check in contract_checks(saved)] == ["file_exists", "sum_equals"]
    assert any(note.startswith("proposed check dropped") for note in saved["planning_notes"])
    assert "Notes from the plan review" in task_spec.render_spec(saved)

    manager.tools["propose_acceptance"]({"criteria": ["one row per region"], "checks": []})
    with database.connect() as conn:
        again = json.loads(conn.execute("SELECT spec_json FROM sys_tasks WHERE id=?", (tid,)).fetchone()[0])
    assert again["acceptance"] == ["one row per region"] and "acceptance_checks" not in task_spec.normalize_spec(again)
    assert folder.is_dir()


def test_columns_are_read_from_the_declared_list_or_after_a_columns_label_only_v22501():
    from backend.orchestration.checks import declared_columns, derived_checks
    sentence = ("A CSV file with exactly 24 rows containing columns: month (integers 1 through 24), t (sequential month number), "
                "orders (total count per month), and net_sales (net sales per month).")
    assert declared_columns({"must_contain": sentence}) == ["month", "t", "orders", "net_sales"]
    assert declared_columns({"must_contain": "Monthly totals, one row per month, and a total"}) == []
    assert declared_columns({"must_contain": "A table. columns: x", "columns": ["region", "amount"]}) == ["region", "amount"]
    spec = task_spec.normalize_spec({"outputs": [{"file": "m.csv", "must_contain": "totals per month", "columns": ["month", "total"]}]})
    assert [check for check in derived_checks(spec) if check["type"] == "columns"][0]["columns"] == ["month", "total"]


def test_the_planner_keeps_the_interface_columns_on_each_output_v22501():
    task = _task("T1", "Merge", ["a.csv"], [("merged.csv", ["region", "quarter", "amount"])])
    payload = planner.task_payload(task, {"outputs": [{"file": "merged.csv", "must_contain": "A merged table of both quarters"}]})
    assert payload["outputs"][0]["columns"] == ["region", "quarter", "amount"]
