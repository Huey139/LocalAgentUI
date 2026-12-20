"""V2.22.5.4: files a Task wrote before an attempt that died on a system fault still count; files from
before a rework (QA rejected, a check failed) or a reset do not, and the Specialist is told which."""
from __future__ import annotations

import os
import time

import pytest

from backend import database
from backend.orchestration import project_orchestrator as orch


def _iso(ts):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "w.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,objective,created_at,updated_at) VALUES('p','P','o',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,description,deliverables_json,created_at,updated_at) "
                     "VALUES('t','p','Trend','d','[\"drivers.csv\"]',?,?)", (stamp, stamp))
    folder = orch._project_artifact_dir("p")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _attempt(n, started, status, error=""):
    with database.connect() as conn:
        agent = conn.execute("SELECT id FROM sys_agents LIMIT 1").fetchone()[0]
        conn.execute("INSERT INTO sys_task_executions(id,task_id,agent_id,attempt_number,execution_status,started_at,error_message) "
                     "VALUES(?,?,?,?,?,?,?)", (f"e{n}", "t", agent, n, status, _iso(started), error))


def _file(folder, written):
    path = folder / "drivers.csv"
    path.write_text("variable,coefficient\nx,1\n")
    os.utime(path, (written, written))


def test_files_from_before_a_system_fault_count(env):
    now = time.time()
    _attempt(1, now - 3000, "failed", "HTTPStatusError: Server error '500 Internal Server Error' for url")
    _attempt(2, now - 2500, "failed", "RemoteProtocolError: Server disconnected without sending a response.")
    _file(env, now - 2000)
    _attempt(3, now, "running")
    start = orch._task_run_started_ts("t", now)
    with database.connect() as conn:
        row = conn.execute("SELECT * FROM sys_tasks WHERE id='t'").fetchone()
    assert start == pytest.approx(now - 3000, abs=2)
    assert orch._verify_deliverables("p", row, start)[1] == []


def test_files_from_before_a_rework_must_be_written_again(env):
    now = time.time()
    _attempt(1, now - 3000, "succeeded")              # QA rejected it afterwards
    _file(env, now - 2800)
    _attempt(2, now, "running")
    start = orch._task_run_started_ts("t", now)
    with database.connect() as conn:
        row = conn.execute("SELECT * FROM sys_tasks WHERE id='t'").fetchone()
    assert start == pytest.approx(now, abs=2)
    assert [name for name, _ in orch.stale_deliverables("p", row, start)] == ["drivers.csv"]


def test_a_reset_starts_a_new_run(env):
    now = time.time()
    _attempt(1, now - 3000, "failed", "RemoteProtocolError: Server disconnected")
    _file(env, now - 2900)
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_activity_logs(id,project_id,task_id,actor_type,action,details_json,created_at) "
                     "VALUES('l','p','t','user','task.reset_for_rerun','{}',?)", (_iso(now - 100),))
    _attempt(2, now, "running")
    assert orch._task_run_started_ts("t", now) == pytest.approx(now, abs=2)
