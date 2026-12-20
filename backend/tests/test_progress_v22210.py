"""V2.22.1.0: progress decides, the clock is only a ceiling. A Specialist that is stuck is
stopped early; one that is still moving when its budget runs out continues once from a
checkpoint; the next attempt starts from the saved progress; budgets follow effort."""
from __future__ import annotations

import json
import time

import pytest

from backend import database
from backend.agents.progress import ProgressTracker, error_signature, note_from_summary
from backend.tests.test_deliverable_enforcement import _run_runtime


def _py(code: str, call_id: str = "c") -> dict:
    return {"content": "", "tool_calls": [{"id": call_id, "function": {"name": "python_run", "arguments": {"code": code}}}]}


# --- The tracker ----------------------------------------------------------------------------

def test_error_signatures_ignore_line_numbers_and_tools():
    a = error_signature("python_run", {"success": False, "result": {"stderr": 'File "s.py", line 12\nKeyError: \'date\''}}, "")
    b = error_signature("python_patch_run", {"success": False, "result": {"stderr": 'File "s.py", line 40\nKeyError: \'date\''}}, "")
    assert a == b
    assert error_signature("python_run", {"result": {"stderr": "ModuleNotFoundError: No module named 'fitz.utils'"}}, "") == "missing module fitz"


def test_the_checkpoint_note_says_what_is_done_and_what_to_avoid(tmp_path):
    tracker = ProgressTracker.for_project(tmp_path, "proj-prog-0001")
    folder = tmp_path / "workspaces" / "proj-prog-0001" / "artifacts"
    folder.mkdir(parents=True)
    tracker.record("workspace_read", {"path": "artifacts/orders.csv"}, json.dumps({"success": True, "result": {}}))
    tracker.record("python_run", {}, json.dumps({"success": False, "result": {"stderr": "ModuleNotFoundError: No module named 'fitz'"}}))
    (folder / "report.pdf").write_text("x", encoding="utf-8")
    tracker.record("python_run", {}, json.dumps({"success": True, "result": {"stdout": "forecast 6750.89"}}))
    tracker.record("run_task_checks", {}, json.dumps({"success": True, "result": {"passed": 2, "failed": 0, "checks": ["PASS report.pdf exists"]}}))
    note = tracker.checkpoint_note()
    assert "artifacts/orders.csv" in note and "report.pdf" in note and "forecast 6750.89" in note
    assert "fitz is not installed" in note and "give your final answer now" in note
    assert tracker.moving and not tracker.stuck
    again = note_from_summary(tracker.summary(), "budget_exhausted")
    assert again.startswith("PREVIOUS ATTEMPT RAN OUT OF BUDGET") and "report.pdf" in again and "fitz is not installed" in again


# --- The real loop, with a scripted model ------------------------------------------------------

def test_a_stuck_specialist_is_stopped_early(monkeypatch, tmp_path):
    replies = [_py("import fitz", "1"), _py("import fitz.utils", "2"), _py("print('never reached')", "3"), {"content": "x"}]
    result, seen = _run_runtime(monkeypatch, tmp_path, replies)
    assert not result.success and result.failure_kind == "stalled"
    assert "Specialist is stuck" in result.error and "missing module fitz" in result.error and "fitz is not installed" in result.error
    assert len(seen) == 2


def test_a_moving_specialist_continues_once_from_a_checkpoint(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCAL_AGENT_SPECIALIST_MAX_TOOL_ROUNDS", "4")
    replies = [_py(f"open('artifacts/part_{n}.csv','w').write('a,b\\n{n},2\\n')", str(n)) for n in range(4)]
    replies.append({"content": "Done: part_0.csv … part_3.csv written."})
    result, seen = _run_runtime(monkeypatch, tmp_path, replies)
    assert result.success and "Done" in result.content
    after = seen[4]["messages"]
    assert "CHECKPOINT" in after[-1]["content"] and "part_3.csv" in after[-1]["content"]
    # The model now sees the task, the checkpoint and what follows — not the old rounds.
    assert len(after) == 3


def test_running_out_again_after_the_continuation_keeps_the_progress(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCAL_AGENT_SPECIALIST_MAX_TOOL_ROUNDS", "4")
    replies = [_py(f"open('artifacts/part_{n}.csv','w').write('{n}')", str(n)) for n in range(8)] + [{"content": "x"}]
    result, seen = _run_runtime(monkeypatch, tmp_path, replies)
    assert not result.success and result.failure_kind == "budget_exhausted"
    assert "after one continuation from a checkpoint" in result.error and "Progress so far is saved" in result.error
    assert len(seen) == 8 and len(result.progress["files_written"]) == 8


def test_a_budget_ran_out_without_progress_is_not_continued(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCAL_AGENT_SPECIALIST_MAX_TOOL_ROUNDS", "4")
    reads = [{"content": "", "tool_calls": [{"id": str(n), "function": {"name": "workspace_list", "arguments": {"directory": "."}}}]} for n in range(4)]
    result, seen = _run_runtime(monkeypatch, tmp_path, reads + [{"content": "x"}])
    assert not result.success and result.failure_kind == "budget_exhausted" and "continuation" not in result.error
    assert len(seen) == 4


# --- Budgets follow effort --------------------------------------------------------------------

@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "p.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('proj-prog-0001','p',?,?)", (stamp, stamp))
        for task_id, effort in (("small", "small"), ("large", "large"), ("none", None)):
            spec = {"goal": "x", **({"effort": effort} if effort else {})}
            conn.execute("INSERT INTO sys_tasks(id,project_id,name,status,completion_criteria,spec_json,created_at,updated_at) "
                         "VALUES(?,'proj-prog-0001',?,'not_started','x',?,?,?)", (task_id, task_id, json.dumps(spec), stamp, stamp))
    return conn


def test_budgets_follow_the_tasks_effort(db, monkeypatch):
    from backend.agents.agent_runtime import specialist_budget
    monkeypatch.setenv("LOCAL_AGENT_SPECIALIST_MAX_TOOL_ROUNDS", "12")
    monkeypatch.setenv("LOCAL_AGENT_SPECIALIST_TASK_BUDGET_SECONDS", "1800")
    assert specialist_budget("small") == (8, 1200, "small")
    assert specialist_budget("none") == (12, 1800, "medium")
    assert specialist_budget("large") == (18, 2700, "large")


def test_effort_is_part_of_the_contract():
    from backend.services.task_spec import normalize_spec, render_spec
    spec = normalize_spec({"goal": "g", "effort": "Large"})
    assert spec["effort"] == "large" and "Effort: large" in render_spec(spec)
    assert "effort" not in normalize_spec({"goal": "g", "effort": "huge"})


def test_the_next_attempt_starts_from_the_saved_progress(db):
    from backend.orchestration.project_orchestrator import _previous_progress_note
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_task_execution_contexts(id,project_id,task_id,context_version,context_payload_json,created_at,updated_at) VALUES('c','proj-prog-0001','large',1,'{}',?,?)", (stamp, stamp))
        for job in ("old", "new"):
            conn.execute("INSERT INTO sys_task_execution_jobs(id,project_id,task_id,execution_id,context_id,status,attempt_number,created_at) VALUES(?,'proj-prog-0001','large',?,'c','failed',1,?)", (job, job, stamp))
        conn.execute("INSERT INTO sys_task_execution_checkpoints(id,execution_job_id,checkpoint_type,state_json,created_at) VALUES('k','old','stalled',?,?)",
                     (json.dumps({"stuck_reason": "the same error 2 times: missing module fitz", "files_written": {"chart.png": 7000},
                                  "errors": {"missing module fitz": 2}}), stamp))
    note = _previous_progress_note("large", "new")
    assert note.startswith("PREVIOUS ATTEMPT GOT STUCK") and "chart.png" in note and "fitz is not installed" in note
    assert _previous_progress_note("small", "new") == ""


def test_recovery_names_stalled_and_budget_exhausted():
    from backend.main import _failure_kind_of
    assert _failure_kind_of("blocked", {}, "Specialist is stuck: the same error 3 times") == "stalled"
    assert _failure_kind_of("blocked", {}, "Specialist used its 30-minute time budget") == "budget_exhausted"
