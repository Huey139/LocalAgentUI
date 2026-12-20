"""V2.21.0.0: Tasks carry a full specification; the plan is validated; users edit Tasks."""
from __future__ import annotations

import json

import pytest
from fastapi import HTTPException

from backend import database
from backend.services import task_spec

PID = "proj-spec-0001"


@pytest.fixture()
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "spec.db")
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path / "ws"))
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES(?,?,?,?)", (PID, "Sales", stamp, stamp))
    upload = tmp_path / "ws" / "chat_attachments"
    upload.mkdir(parents=True)
    rows = "\n".join(f"2025-{1 + i % 12:02d}-0{1 + i % 9},{10 + i}" for i in range(24))
    (upload / "orders.csv").write_text("order_date,revenue\n" + rows + "\n")
    from backend import project_api
    monkeypatch.setattr(project_api, "_plan_context_files",
                        lambda _pid: ({"orders.csv"}, task_spec.data_facts([upload / "orders.csv"])))
    return project_api


def _task(key, name, **spec):
    base = {"task_key": key, "name": name, "description": f"{name}.", "completion_criteria": "done"}
    return {**base, **spec}


GOOD = [
    _task("T1", "Monthly totals", goal="Monthly revenue totals.",
          inputs=[{"file": "orders.csv", "columns": ["order_date", "revenue"], "source": "upload"}],
          method=["Parse order_date with pd.to_datetime and group by month to sum revenue", "Write monthly_totals.csv with month and revenue for each of the 12 months"],
          outputs=[{"file": "monthly_totals.csv", "must_contain": "month and revenue for every month"}],
          checks=["one row per month", {"type": "sum_equals", "file": "monthly_totals.csv", "column": "revenue",
                                        "source_file": "orders.csv", "source_column": "revenue"}], out_of_scope=["No forecast"]),
    _task("T2", "Forecast", goal="Forecast next month.",
          inputs=[{"file": "monthly_totals.csv", "columns": ["month", "revenue"], "source": "T1"}],
          method=["Number months t = 1..N and fit sklearn LinearRegression of revenue on t", "Predict t = N+1 and write forecast.csv with the prediction and the slope"],
          outputs=[{"file": "forecast.csv", "must_contain": "month, predicted revenue and slope"}],
          checks=["forecast is within the range of monthly totals",
                  {"type": "plausible_range", "value": {"file": "forecast.csv", "column": "predicted_revenue"},
                   "reference": {"file": "monthly_totals.csv", "column": "revenue"}}]),
    _task("QA", "QA: Deliverable Verification", goal="Check everything.", method=["check", "check"], checks=["all files exist"],
          required_capabilities=["quality_assurance"]),
]


def test_a_complete_plan_is_saved_with_specs_approach_and_input_dependencies(project):
    result = project.create_project_task_plan(PID, json.loads(json.dumps(GOOD)), [], approach="Per-month trend.", require_spec=True)
    assert result["success"] and result["task_count"] == 3
    with database.connect() as conn:
        tasks = {row["name"]: dict(row) for row in conn.execute("SELECT * FROM sys_tasks WHERE project_id=?", (PID,))}
        edges = {(row[0], row[1]) for row in conn.execute("SELECT task_id,depends_on_task_id FROM sys_task_dependencies")}
        approach = conn.execute("SELECT planning_approach FROM sys_projects WHERE id=?", (PID,)).fetchone()[0]
    spec = json.loads(tasks["Forecast"]["spec_json"])
    assert spec["method"][0].startswith("Number months") and spec["review_points"] == ["forecast is within the range of monthly totals"]
    assert [check["type"] for check in spec["checks"]] == ["plausible_range"]
    assert json.loads(tasks["Forecast"]["deliverables_json"]) == ["forecast.csv"]  # derived from outputs
    assert (tasks["Forecast"]["id"], tasks["Monthly totals"]["id"]) in edges  # from inputs[].source
    assert approach == "Per-month trend."


def _specs(names=None):
    with database.connect() as conn:
        rows = conn.execute("SELECT name,spec_json FROM sys_tasks WHERE project_id=? AND status!='cancelled'", (PID,)).fetchall()
    return {row["name"]: json.loads(row["spec_json"] or "{}") for row in rows}


def test_only_a_plan_that_cannot_run_is_sent_back_v22500(project):
    """V2.22.5.0: an input nobody produces blocks; a vague method or output description does not."""
    thin = [{"task_key": "T1", "name": "Analyse", "description": "Analyse the data", "deliverables": ["report.pdf"]},
            _task("T2", "Report", goal="g", inputs=[{"file": "summary.csv", "source": "T1"}],
                  method=["Read summary.csv and write a pdf report with reportlab and the key numbers"], outputs=[{"file": "r.pdf", "must_contain": "x"}],
                  checks=["ok"])]
    with pytest.raises(HTTPException) as caught:
        project.create_project_task_plan(PID, thin, [], require_spec=True)
    detail = caught.value.detail
    assert "input summary.csv comes from T1, so add it to T1's outputs" in detail
    assert "method needs" not in detail and "must contain" not in detail


def test_vague_parts_of_a_runnable_plan_become_notes_v22500(project):
    plan = [{"task_key": "T1", "name": "Analyse", "description": "Analyse the data", "deliverables": ["summary.csv"]},
            _task("T2", "Report", goal="g", inputs=[{"file": "summary.csv", "source": "T1"}],
                  method=["Read summary.csv and write a pdf report"], outputs=[{"file": "r.pdf", "must_contain": "x"}])]
    assert project.create_project_task_plan(PID, plan, [], require_spec=True)["success"]
    notes = _specs()["Report"]["planning_notes"]
    assert any(note.startswith("method needs 2-8 concrete steps") for note in notes)
    assert any("say what r.pdf must contain" in note for note in notes)


def test_counts_that_do_not_match_the_data_are_a_note_not_a_refusal_v22500(project):
    plan = json.loads(json.dumps(GOOD))
    plan[0]["method"][1] = "Write monthly_totals.csv with month and revenue for each of the 36 months"
    assert project.create_project_task_plan(PID, plan, [], require_spec=True)["success"]
    assert any("says 36 months, but the data covers 12 months" in note for note in _specs()["Monthly totals"]["planning_notes"])


def test_plans_without_specs_still_work_where_specs_are_not_required(project):
    result = project.create_project_task_plan(PID, [{"task_key": "a", "name": "A", "deliverables": ["a.csv"]}], [])
    assert result["success"]


def test_editing_a_task_spec_and_resetting_it_to_run_again(project, tmp_path):
    project.create_project_task_plan(PID, json.loads(json.dumps(GOOD)), [], require_spec=True)
    with database.connect() as conn:
        task_id = conn.execute("SELECT id FROM sys_tasks WHERE name='Forecast'").fetchone()[0]
        conn.execute("UPDATE sys_tasks SET status='blocked', retry_count=2, qa_status='failed' WHERE id=?", (task_id,))
    scripts = tmp_path / "ws" / "workspaces" / PID / "artifacts" / ".scripts" / task_id
    scripts.mkdir(parents=True)
    (scripts / "last_script.py").write_text("old approach")
    updated = project.update_task(task_id, project.TaskUpdate(
        description="Forecast by month.", reset_for_rerun=True, change_reason="Edited on the Tasks page",
        spec={"goal": "Forecast 2026-11", "method": "Fit on month index\nPredict t = 23", "outputs": [{"file": "forecast_2026_11.csv", "must_contain": "one row"}], "checks": ["one row"]}))
    assert updated["status"] == "not_started" and updated["retry_count"] == 0 and updated["qa_status"] == "not_tested"
    spec = json.loads(updated["spec_json"])
    assert spec["method"] == ["Fit on month index", "Predict t = 23"]
    assert json.loads(updated["deliverables_json"]) == ["forecast_2026_11.csv"]
    assert not scripts.exists() and any(p.name.startswith(f"{task_id}-retired-") for p in scripts.parent.iterdir())


def test_a_running_task_cannot_be_reset(project):
    project.create_project_task_plan(PID, json.loads(json.dumps(GOOD)), [], require_spec=True)
    with database.connect() as conn:
        task_id = conn.execute("SELECT id FROM sys_tasks WHERE name='Forecast'").fetchone()[0]
        conn.execute("UPDATE sys_tasks SET status='in_progress' WHERE id=?", (task_id,))
    with pytest.raises(HTTPException) as caught:
        project.update_task(task_id, project.TaskUpdate(reset_for_rerun=True))
    assert caught.value.status_code == 409


def test_the_specialist_receives_the_spec_and_the_approach(project):
    from backend.orchestration.project_orchestrator import _task_spec_context
    project.create_project_task_plan(PID, json.loads(json.dumps(GOOD)), [], approach="Per-month trend; T2 reads T1's totals.", require_spec=True)
    with database.connect() as conn:
        task = dict(conn.execute("SELECT * FROM sys_tasks WHERE name='Forecast'").fetchone())
    block, approach = _task_spec_context(PID, task)
    assert block.startswith("TASK SPECIFICATION")
    assert "monthly_totals.csv — columns: month, revenue (output of 'T1')" in block or "monthly_totals.csv — columns: month, revenue" in block
    assert "1. Number months t = 1..N" in block and "Acceptance checks (the system runs these" in block and "Review points" in block
    assert approach.startswith("Per-month trend")


def test_lenient_normalisation_of_what_small_models_send():
    spec = task_spec.normalize_spec({"goal": " g ", "method": "- step one\n- step two", "inputs": ["a.csv"], "outputs": "b.csv", "checks": "c"})
    assert spec == {"goal": "g", "inputs": [{"file": "a.csv", "columns": [], "source": ""}],
                    "outputs": [{"file": "b.csv", "must_contain": ""}], "method": ["step one", "step two"], "review_points": ["c"]}


def test_missing_or_broken_checks_are_notes_and_broken_ones_are_dropped_v22500(project):
    plan = json.loads(json.dumps(GOOD))
    plan[0]["checks"] = ["one row per month"]
    plan[1]["checks"] = [{"type": "plausible_range", "value": {"file": "forecast.csv", "column": "predicted_revenue"},
                          "reference": {"file": "monthly_totals.csv", "column": "amount_typo"}},
                         {"type": "row_count"}]
    assert project.create_project_task_plan(PID, plan, [], require_spec=True)["success"]
    specs = _specs()
    assert any("it produces data (monthly_totals.csv)" in note for note in specs["Monthly totals"]["planning_notes"])
    assert [check["type"] for check in specs["Forecast"]["checks"]] == ["plausible_range"]   # row_count without file dropped
    assert any(note.startswith("dropped a check the system cannot run") for note in specs["Forecast"]["planning_notes"])


def test_resetting_a_task_resets_the_tasks_that_used_its_output(project):
    project.create_project_task_plan(PID, json.loads(json.dumps(GOOD)), [], require_spec=True)
    with database.connect() as conn:
        ids = {row["name"]: row["id"] for row in conn.execute("SELECT id,name FROM sys_tasks WHERE project_id=?", (PID,))}
        conn.execute("UPDATE sys_tasks SET status='completed', qa_status='passed' WHERE project_id=?", (PID,))
    updated = project.update_task(ids["Monthly totals"], project.TaskUpdate(reset_for_rerun=True, description="Monthly totals, again."))
    reset = {item["name"] for item in updated["downstream_reset"]}
    assert "Forecast" in reset and "Monthly totals" not in reset
    with database.connect() as conn:
        status = conn.execute("SELECT status FROM sys_tasks WHERE id=?", (ids["Forecast"],)).fetchone()[0]
    assert status == "not_started"
