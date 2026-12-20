"""Regression tests for the ninth test run: the Excel Task's rework overwrote
cleaning_log.md (task 1's deliverable), and after a backend restart the
"blocked" pause notice was swallowed, so the run looked finished."""
from __future__ import annotations

import json

from backend import database


def _project(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "guard.db")
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path / "ws"))
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,objective,created_at,updated_at) VALUES('proj-guard-01','销售交付包','测试',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,status,deliverables_json,created_at,updated_at) VALUES('t1','proj-guard-01','生成数据','completed','[\"sales_clean.csv\",\"cleaning_log.md\"]',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,status,deliverables_json,created_at,updated_at) VALUES('t2','proj-guard-01','生成报表','in_progress','[\"sales_report.xlsx\"]',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,status,deliverables_json,created_at,updated_at) VALUES('t3','proj-guard-01','写 README','not_started','[\"README.md\"]',?,?)", (stamp, stamp))
    art = tmp_path / "ws" / "workspaces" / "proj-guard-01" / "artifacts"
    art.mkdir(parents=True)
    (art / "sales_clean.csv").write_text("a\n1\n", encoding="utf-8")
    (art / "cleaning_log.md").write_text("原始 200 行 → 190 行", encoding="utf-8")
    return art


def test_guard_restores_other_tasks_deliverables(tmp_path, monkeypatch):
    from backend.agents.agent_runtime import DeliverableGuard

    art = _project(tmp_path, monkeypatch)
    guard = DeliverableGuard.for_task("proj-guard-01", "t2")
    assert set(guard.owners) == {"sales_clean.csv", "cleaning_log.md"}  # not README.md: t3 not done
    (art / "cleaning_log.md").write_text("Excel 工作簿生成情况 …", encoding="utf-8")
    (art / "sales_clean.csv").unlink()
    (art / "sales_report.xlsx").write_bytes(b"own deliverable")
    restored = guard.restore_changes()
    assert sorted(restored) == ["cleaning_log.md", "sales_clean.csv"]
    assert (art / "cleaning_log.md").read_text(encoding="utf-8") == "原始 200 行 → 190 行"
    assert (art / "sales_clean.csv").read_text(encoding="utf-8") == "a\n1\n"
    assert (art / "sales_report.xlsx").read_bytes() == b"own deliverable"
    assert "生成数据" in guard.note(restored) and "read-only" in guard.note(restored)
    assert guard.restore_changes() == []


def test_guard_does_not_protect_the_tasks_own_deliverables(tmp_path, monkeypatch):
    from backend.agents.agent_runtime import DeliverableGuard

    _project(tmp_path, monkeypatch)
    with database.connect() as conn:
        conn.execute("UPDATE sys_tasks SET status='under_review', deliverables_json='[\"cleaning_log.md\"]' WHERE id='t2'")
    # t1 is rerun (e.g. after a QA rejection): its own files are writable.
    guard = DeliverableGuard.for_task("proj-guard-01", "t1")
    assert guard is None or "cleaning_log.md" not in guard.owners


def test_runtime_restores_a_file_overwritten_by_a_tool(monkeypatch, tmp_path):
    from backend.tests.test_deliverable_enforcement import PROJECT_ID, _run_runtime

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "rt.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES(?,'P',?,?)", (PROJECT_ID, stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,status,deliverables_json,created_at,updated_at) VALUES('done',?,'生成数据','completed','[\"cleaning_log.md\"]',?,?)", (PROJECT_ID, stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,status,deliverables_json,created_at,updated_at) VALUES('t1',?,'报表','in_progress','[\"sales_report.xlsx\"]',?,?)", (PROJECT_ID, stamp, stamp))
    art = tmp_path / "ws" / "workspaces" / PROJECT_ID / "artifacts"
    art.mkdir(parents=True)
    (art / "cleaning_log.md").write_text("original", encoding="utf-8")
    result, seen = _run_runtime(monkeypatch, tmp_path, [
        {"content": "", "tool_calls": [{"id": "c1", "function": {"name": "python_run", "arguments": {
            "code": "open('cleaning_log.md','w').write('overwritten'); open('sales_report.xlsx','w').write('x')"}}}]},
        {"content": "已生成 sales_report.xlsx"},
    ])
    assert (art / "cleaning_log.md").read_text(encoding="utf-8") == "original"
    assert (art / "sales_report.xlsx").exists()
    tool_message = seen[1]["messages"][-1]["content"]
    assert "Restored cleaning_log.md" in tool_message


def test_pause_notice_is_posted_again_after_a_restart(tmp_path, monkeypatch):
    from backend.orchestration import project_orchestrator as orchestrator

    _project(tmp_path, monkeypatch)
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_chats(id,title,category,project_id,project_name,metadata_json,created_at,updated_at) VALUES('c','c','Project','proj-guard-01','销售交付包','{}',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_project_execution_runs(id,project_id,status,started_at,initiated_by,metadata_json) VALUES('run','proj-guard-01','paused',?,'main_agent',?)",
                     (stamp, json.dumps({"worker_started_at": "2026-12-13T20:34:57+00:00"})))
    assert orchestrator._post_project_chat_notice("proj-guard-01", "blocked", "Blocked: 生成报表")
    assert not orchestrator._post_project_chat_notice("proj-guard-01", "blocked", "Blocked: 生成报表")  # same session: once
    with database.connect() as conn:  # backend restarted, the persisted worker resumed the same run
        conn.execute("UPDATE sys_project_execution_runs SET metadata_json=? WHERE id='run'", (json.dumps({"worker_started_at": "2026-12-14T00:28:30+00:00"}),))
    assert orchestrator._post_project_chat_notice("proj-guard-01", "blocked", "Blocked: 生成报表")
    with database.connect() as conn:
        count = conn.execute("SELECT COUNT(*) FROM sys_chat_messages WHERE chat_id='c' AND json_extract(metadata_json,'$.notice_kind')='blocked'").fetchone()[0]
    assert count == 2
