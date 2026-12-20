"""Regression tests for the sixth test run (project 8376d188, resumed): the
Specialist kept failing the same Task because python_run and the file tools
disagreed about 'artifacts/' paths, retries were told about a stale QA verdict,
and repeated QA rejection never reached the Main Agent."""
from __future__ import annotations

import asyncio
import json

from backend import database


# ---------------------------------------------------------------------------
# 1. 'artifacts/<name>' works for reads and writes inside python_run
# ---------------------------------------------------------------------------

def test_python_run_reads_and_writes_artifacts_prefixed_paths(tmp_path):
    from backend.tools.python_tools import run_python_in_project

    workspace = tmp_path / "ws"
    art = workspace / "workspaces" / "proj-alias-01" / "artifacts"
    art.mkdir(parents=True)
    (art / "sales_clean.csv").write_text("a\n1\n2\n", encoding="utf-8")
    code = (
        "rows = open('artifacts/sales_clean.csv').read().splitlines()\n"
        "open('artifacts/cleaning_log.md','w').write(f'rows={len(rows)-1}')\n"
        "print(len(rows) - 1)\n"
    )
    result = run_python_in_project(workspace, "proj-alias-01", code)
    assert result["success"] is True, result
    assert result["stdout"].strip() == "2"
    assert (art / "cleaning_log.md").read_text() == "rows=2"
    assert "cleaning_log.md" in result["files_written"]
    assert not (art / "artifacts").exists() and not (art / "artifacts").is_symlink()


def test_alias_is_removed_even_when_the_script_fails(tmp_path):
    from backend.tools.python_tools import run_python_in_project

    workspace = tmp_path / "ws"
    result = run_python_in_project(workspace, "proj-alias-02", "raise SystemExit(3)")
    art = workspace / "workspaces" / "proj-alias-02" / "artifacts"
    assert result["success"] is False
    assert not (art / "artifacts").is_symlink()


def test_file_tools_explain_that_artifacts_already_exists(tmp_path):
    from backend.tools.file_management_tools import WorkspaceFileManager

    root = tmp_path / "root"
    root.mkdir()
    (tmp_path / "state").mkdir()
    manager = WorkspaceFileManager(root, tmp_path / "state", root_aliases=("artifacts",))
    try:
        manager.resolve("artifacts")
    except ValueError as exc:
        assert "already exists" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("resolving the root alias must be refused")


# ---------------------------------------------------------------------------
# 2. Retry feedback describes only the latest earlier attempt
# ---------------------------------------------------------------------------

def _seed(conn):
    stamp = "2026-12-13T07:00:00+00:00"
    conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('p','Feedback',?,?)", (stamp, stamp))
    conn.execute("INSERT INTO sys_tasks(id,project_id,name,created_at,updated_at) VALUES('t','p','Generate',?,?)", (stamp, stamp))
    agent = conn.execute("SELECT id FROM sys_agents WHERE role='data_analyst'").fetchone()["id"]
    qa = conn.execute("SELECT id FROM sys_agents WHERE role='qa_agent'").fetchone()["id"]
    return agent, qa


def _job(conn, job_id, agent, status, created, error=""):
    ctx = f"ctx-{job_id}"
    version = conn.execute("SELECT COALESCE(MAX(context_version),0)+1 FROM sys_task_execution_contexts WHERE task_id='t'").fetchone()[0]
    conn.execute("INSERT INTO sys_task_execution_contexts(id,project_id,task_id,execution_id,context_version,context_payload_json,created_at,updated_at) VALUES(?,?,?,?,?,'{}',?,?)",
                 (ctx, "p", "t", job_id, version, created, created))
    conn.execute("INSERT INTO sys_task_execution_jobs(id,project_id,task_id,execution_id,context_id,assigned_agent_id,status,execution_mode,attempt_number,error_message,created_at,started_at) VALUES(?,?,?,?,?,?,?,'serial',1,?,?,?)",
                 (job_id, "p", "t", job_id, ctx, agent, status, error, created, created))


def test_stale_qa_verdict_is_not_repeated_after_a_newer_failure(tmp_path, monkeypatch):
    from backend.orchestration.project_orchestrator import _latest_attempt_feedback

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "feedback.db")
    database.initialize_database()
    with database.connect() as conn:
        agent, qa = _seed(conn)
        _job(conn, "j1", agent, "succeeded", "2026-12-13T07:01:00+00:00")
        _job(conn, "q1", qa, "succeeded", "2026-12-13T07:02:00+00:00")
        conn.execute("INSERT INTO sys_task_quality_reviews(id,project_id,task_id,test_level,status,summary,findings_json,created_at) VALUES('r1','p','t','task','failed','196 records instead of 190','[]','2026-12-13T07:03:00+00:00')")
        _job(conn, "j2", agent, "failed", "2026-12-13T07:10:00+00:00", "ReadTimeout: ")
        _job(conn, "j3", agent, "running", "2026-12-13T07:20:00+00:00")
        feedback = _latest_attempt_feedback(conn, "t", "j3")
    assert "ReadTimeout" in feedback
    assert "196" not in feedback
    assert "earlier failed attempts" in feedback


def test_qa_verdict_on_the_latest_result_is_passed_on(tmp_path, monkeypatch):
    from backend.orchestration.project_orchestrator import _latest_attempt_feedback

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "feedback-qa.db")
    database.initialize_database()
    with database.connect() as conn:
        agent, qa = _seed(conn)
        _job(conn, "j1", agent, "failed", "2026-12-13T07:01:00+00:00", "old error")
        _job(conn, "j2", agent, "succeeded", "2026-12-13T07:10:00+00:00")
        _job(conn, "q2", qa, "succeeded", "2026-12-13T07:11:00+00:00")
        conn.execute("INSERT INTO sys_task_quality_reviews(id,project_id,task_id,test_level,status,summary,findings_json,created_at) VALUES('r2','p','t','task','failed','200 rows instead of 190','[\"no rows removed\"]','2026-12-13T07:12:00+00:00')")
        _job(conn, "j3", agent, "running", "2026-12-13T07:20:00+00:00")
        feedback = _latest_attempt_feedback(conn, "t", "j3")
    assert "200 rows instead of 190" in feedback and "no rows removed" in feedback
    assert "old error" not in feedback


# ---------------------------------------------------------------------------
# 3. Repeated QA rejection is handed to the Main Agent with the facts
# ---------------------------------------------------------------------------

def test_qa_rejection_pause_starts_a_main_agent_recovery_turn(tmp_path, monkeypatch):
    from backend.orchestration import project_orchestrator as orchestrator

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "qa-recovery.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('p','QA',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,status,retry_count,created_at,updated_at) VALUES('t1','p','Generate','under_review',2,?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_project_execution_runs(id,project_id,status,started_at,initiated_by) VALUES('run','p','active',?,'main_agent')", (stamp,))
        conn.execute("INSERT INTO sys_workflow_runs(id,project_id,status,current_step,initiated_by,request_summary,state_json,created_at,updated_at) VALUES('wf','p','active','specialist_dispatch_queued','main_agent','start','{}',?,?)", (stamp, stamp))

    async def advance(_pid):
        return {"next_action": "task_level_qa_required", "task_id": "t1", "execution": {}}

    async def qa(_task_id, _execution):
        return {"decision": "fail", "summary": "200 rows instead of 190", "findings": ["no rows removed"]}

    recoveries = []
    monkeypatch.setattr(orchestrator, "advance_project_execution", advance)
    monkeypatch.setattr(orchestrator, "_run_independent_task_qa", qa)
    monkeypatch.setattr(orchestrator, "_pending_qa_targets", lambda _pid: [])
    monkeypatch.setattr(orchestrator, "plan_task_assignments", lambda *_a, **_k: {"assigned": [], "unresolved": []})
    monkeypatch.setattr(orchestrator, "_post_project_chat_notice", lambda *a, **k: True)
    monkeypatch.setattr(orchestrator, "_request_main_agent_recovery", lambda pid, kind, reason, details=None: recoveries.append((kind, details)) or True)
    asyncio.run(orchestrator._run_execution_worker("p"))
    assert recoveries and recoveries[0][0] == "qa_failed"
    assert recoveries[0][1]["task_id"] == "t1" and recoveries[0][1]["qa_result"]["findings"] == ["no rows removed"]


def test_qa_recovery_instruction_lists_findings_report_and_how_to_clarify(tmp_path, monkeypatch):
    from backend import main
    from backend.intent_router import classify_conversation_intent

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "qa-text.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('p','QA',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,status,created_at,updated_at) VALUES('t1','p','Generate','rework_required',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_task_executions(id,task_id,attempt_number,execution_status,started_at,result_summary) VALUES('e','t1',5,'succeeded',?,'包含 190 条唯一记录')", (stamp,))
    monkeypatch.setattr(main, "_specialists_for_planning", lambda: {"items": [
        {"agent_id": "data_analyst", "name": "Data Analyst", "enabled": True, "capabilities": ["data_analysis"]}]})
    text = main._recovery_instruction("p", "qa_failed", "200 rows instead of 190",
                                      {"task_id": "t1", "qa_result": {"summary": "s", "findings": ["no rows removed"]}}, 1)
    assert "QA 发现" in text and "no rows removed" in text
    assert "190 条唯一记录" in text  # the Specialist's own claim, to compare with QA
    assert "歧义" in text and "update_project_task" in text and "not_started" in text
    route = classify_conversation_intent(text, active_project_id="p")
    assert route.intent == "existing_project_operation"


# ---------------------------------------------------------------------------
# 4. Specialists must report the numbers their tools printed
# ---------------------------------------------------------------------------

def test_specialist_rules_require_numbers_from_tool_output():
    from backend.prompts.prompt_manager import assemble_runtime_prompt
    import inspect

    from backend.prompts import prompt_store
    source = prompt_store.default_text("process.specialist_rules")
    assert "照抄工具输出里的数字" in source
    assert "照抄工具输出里的数字" in assemble_runtime_prompt(agent_id="data_analyst", compact_specialist=True, current_instruction="x")
