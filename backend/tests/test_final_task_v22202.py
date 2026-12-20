"""V2.22.0.2: the coffee project's final QA Task (T6) failed although it wrote qa_report.txt.
Attempt 1: its deliverables listed the files it checks (made by T1-T5), and the system
required this Task to have written them. Attempt 2: it wrote the report and its own
contract check passed, then it ran out of time before its final message."""
from __future__ import annotations

import json
import os
import time

import pytest

from backend import database

PID = "proj-final-0001"


@pytest.fixture()
def project(tmp_path, monkeypatch):
    from backend.orchestration import project_orchestrator as orchestrator
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "f.db")
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path / "ws"))
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES(?,'咖啡',?,?)", (PID, stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,status,completion_criteria,deliverables_json,spec_json,created_at,updated_at) "
                     "VALUES('t3',?,'T3','completed','x','[\"forecast.csv\"]','{}',?,?)", (PID, stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,status,completion_criteria,deliverables_json,spec_json,created_at,updated_at) "
                     "VALUES('t5',?,'T5','completed','x','[]',?,?,?)",
                     (PID, json.dumps({"outputs": [{"file": "sales_report.pdf", "must_contain": "x"}]}), stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,status,completion_criteria,deliverables_json,created_at,updated_at) "
                     "VALUES('t6',?,'T6','in_progress','x',?,?,?)",
                     (PID, json.dumps(["forecast.csv", "sales_report.pdf", "qa_report.txt"]), stamp, stamp))
    folder = orchestrator._project_artifact_dir(PID)
    folder.mkdir(parents=True, exist_ok=True)
    old = time.time() - 3600
    for name in ("forecast.csv", "sales_report.pdf"):
        (folder / name).write_text("made by an earlier task\n", encoding="utf-8")
        os.utime(folder / name, (old, old))
    return orchestrator, folder


def _row(task_id):
    with database.connect() as conn:
        return conn.execute("SELECT * FROM sys_tasks WHERE id=?", (task_id,)).fetchone()


def test_files_made_by_other_tasks_are_inputs_not_missing_deliverables(project):
    orchestrator, folder = project
    started = time.time() - 5
    found, missing = orchestrator._verify_deliverables(PID, _row("t6"), started)
    assert missing == ["qa_report.txt"]
    (folder / "qa_report.txt").write_text("PASS\n", encoding="utf-8")
    found, missing = orchestrator._verify_deliverables(PID, _row("t6"), started)
    assert [path.name for path in found] == ["qa_report.txt"] and missing == []


def test_a_task_that_only_lists_upstream_files_still_has_to_refresh_them(project):
    orchestrator, _folder = project
    with database.connect() as conn:
        conn.execute("UPDATE sys_tasks SET deliverables_json='[\"forecast.csv\"]' WHERE id='t6'")
    _found, missing = orchestrator._verify_deliverables(PID, _row("t6"), time.time() - 5)
    assert missing == ["forecast.csv"]


def test_running_out_after_a_passing_self_check_counts_the_files(project):
    from backend.orchestration.contracts import run_contract
    orchestrator, folder = project
    started = time.time() - 5
    (folder / "qa_report.txt").write_text("PASS\n", encoding="utf-8")
    files = [folder / "qa_report.txt"]
    assert not orchestrator._self_check_passed_after("t6", files, started)
    spec = {"outputs": [{"file": "qa_report.txt", "must_contain": "results"}]}
    run_contract(PID, "t6", spec, folder, execution_id=None, stage="self_check")
    assert orchestrator._self_check_passed_after("t6", files, started)
    # Written again after the check: the check no longer covers what is on disk.
    later = time.time() + 5
    os.utime(folder / "qa_report.txt", (later, later))
    assert not orchestrator._self_check_passed_after("t6", files, started)


def test_a_failed_self_check_is_not_accepted(project):
    from backend.orchestration.contracts import run_contract
    orchestrator, folder = project
    (folder / "qa_report.txt").write_text("PASS\n", encoding="utf-8")
    spec = {"outputs": [{"file": "qa_report.txt", "must_contain": "x"}], "checks": [{"type": "row_count", "file": "forecast.csv", "equals": 25}]}
    run_contract(PID, "t6", spec, folder, execution_id=None, stage="self_check")
    assert not orchestrator._self_check_passed_after("t6", [folder / "qa_report.txt"], time.time() - 5)
