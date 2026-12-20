"""Regression tests for the seventh test run: QA of sales_report.xlsx used up its
rounds, its evidence ("header not bold") was thrown away, the project paused for
7 hours with qa_status stuck at in_progress and a notice that read as if the
deliverable had failed."""
from __future__ import annotations

import pytest

import asyncio
import json

from backend import database
from backend.tests.test_deliverable_enforcement import PROJECT_ID, _run_runtime


def _tool_round(index: int) -> dict:
    return {"content": "", "tool_calls": [{"id": f"c{index}", "function": {"name": "python_run", "arguments": {"code": "print('bold=False')"}}}]}


# ---------------------------------------------------------------------------
# 1. QA that runs out of rounds gives a verdict from what it already found
# ---------------------------------------------------------------------------

def test_qa_out_of_rounds_is_asked_for_a_verdict_without_tools(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCAL_AGENT_QA_MAX_TOOL_ROUNDS", "3")
    verdict = '{"decision": "fail", "summary": "表头未加粗", "findings": ["header bold=False"], "evidence": ["python_run"]}'
    result, seen = _run_runtime(
        monkeypatch, tmp_path,
        [_tool_round(1), _tool_round(2), _tool_round(3), {"content": verdict}],
        agent_id="qa_agent", capabilities=("quality_assurance", "python_execution"),
    )
    assert result.success is True and json.loads(result.content)["decision"] == "fail"
    assert len(seen) == 4
    assert seen[-1]["tools"] == []  # the verdict call offers no tools
    assert "检查轮数已用完" in seen[-1]["messages"][-1]["content"]


def test_qa_without_any_verdict_reports_qa_failure_not_specialist(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCAL_AGENT_QA_MAX_TOOL_ROUNDS", "3")
    result, _ = _run_runtime(
        monkeypatch, tmp_path,
        # The verdict call is tried with Thinking, then once more without it.
        [_tool_round(1), _tool_round(2), _tool_round(3), {"content": ""}, {"content": ""}],
        agent_id="qa_agent", capabilities=("quality_assurance", "python_execution"),
    )
    assert result.success is False and "QA Agent used its 3 inspection rounds" in result.error


def test_specialists_keep_their_round_limit_and_get_no_forced_answer(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCAL_AGENT_SPECIALIST_MAX_TOOL_ROUNDS", "4")
    result, seen = _run_runtime(monkeypatch, tmp_path, [_tool_round(i) for i in range(1, 5)])
    assert result.success is False and "4-round tool-call limit" in result.error
    assert len(seen) == 4


# ---------------------------------------------------------------------------
# 2. Worker: retry a verdict-less QA once, then pause with an honest notice
# ---------------------------------------------------------------------------

def _qa_worker_env(tmp_path, monkeypatch, decisions, retry_count=0):
    from backend.orchestration import project_orchestrator as orchestrator

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "qa-flow.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('p','销售交付包',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,status,retry_count,created_at,updated_at) VALUES('t1','p','生成销售报表 Excel','under_review',?,?,?)", (retry_count, stamp, stamp))
        conn.execute("INSERT INTO sys_project_execution_runs(id,project_id,status,started_at,initiated_by) VALUES('run','p','active',?,'main_agent')", (stamp,))
        conn.execute("INSERT INTO sys_workflow_runs(id,project_id,status,current_step,initiated_by,request_summary,state_json,created_at,updated_at) VALUES('wf','p','active','specialist_dispatch_queued','main_agent','start','{}',?,?)", (stamp, stamp))

    calls = {"advance": 0, "qa": 0}

    async def advance(_pid):
        calls["advance"] += 1
        if calls["advance"] == 1:
            return {"next_action": "task_level_qa_required", "task_id": "t1", "execution": {}}
        return {"advanced": False, "reason": "done"}

    queue = list(decisions)

    async def qa(_task_id, _execution):
        calls["qa"] += 1
        return queue.pop(0)

    notices, recoveries = [], []
    monkeypatch.setattr(orchestrator, "advance_project_execution", advance)
    monkeypatch.setattr(orchestrator, "_run_independent_task_qa", qa)
    monkeypatch.setattr(orchestrator, "_pending_qa_targets", lambda _pid: [])
    monkeypatch.setattr(orchestrator, "plan_task_assignments", lambda *_a, **_k: {"assigned": [], "unresolved": []})
    monkeypatch.setattr(orchestrator, "_post_project_chat_notice", lambda pid, kind, reason="": notices.append((kind, reason)) or True)
    monkeypatch.setattr(orchestrator, "_request_main_agent_recovery", lambda pid, kind, reason, details=None: recoveries.append(kind) or True)
    asyncio.run(orchestrator._run_execution_worker("p"))
    return calls, notices, recoveries


def test_verdictless_qa_is_retried_once_and_a_pass_continues(tmp_path, monkeypatch):
    calls, notices, recoveries = _qa_worker_env(tmp_path, monkeypatch, [
        {"decision": "blocked", "summary": "QA Agent used its 8 inspection rounds and could not give a verdict."},
        {"decision": "pass", "summary": "ok"},
    ])
    assert calls["qa"] == 2
    assert ("qa_started", "生成销售报表 Excel") in notices
    assert not any(kind in {"qa_blocked", "waiting_review"} for kind, _ in notices)
    assert recoveries == []


def test_twice_verdictless_qa_pauses_with_qa_blocked_notice(tmp_path, monkeypatch):
    calls, notices, recoveries = _qa_worker_env(tmp_path, monkeypatch, [
        {"decision": "blocked", "summary": "no verdict"},
        {"decision": "blocked", "summary": "no verdict again"},
    ])
    assert calls["qa"] == 2
    assert notices[-1][0] == "qa_blocked"
    assert recoveries == []  # changing the Task cannot fix a QA that did not finish


def test_qa_failure_notice_lists_the_findings(tmp_path, monkeypatch):
    calls, notices, recoveries = _qa_worker_env(tmp_path, monkeypatch, [
        {"decision": "fail", "summary": "表头未加粗", "findings": ["明细表表头 bold=False", "月份带空格"]},
    ], retry_count=2)  # rework already used: the pause is reached
    kind, reason = notices[-1]
    assert kind == "waiting_review" and "明细表表头 bold=False" in reason and "月份带空格" in reason
    assert recoveries == ["qa_failed"]


@pytest.mark.zh_ui
def test_qa_notices_render(tmp_path, monkeypatch):
    from backend.orchestration import project_orchestrator as orchestrator

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "notice.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,objective,created_at,updated_at) VALUES('p','销售交付包','测试',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_chats(id,title,category,project_id,project_name,metadata_json,created_at,updated_at) VALUES('c','c','Project','p','销售交付包','{}',?,?)", (stamp, stamp))
    assert orchestrator._post_project_chat_notice("p", "qa_started", "生成销售报表 Excel")
    assert orchestrator._post_project_chat_notice("p", "qa_blocked", "no verdict")
    with database.connect() as conn:
        rows = [(r["content"], json.loads(r["metadata_json"])) for r in conn.execute("SELECT content,metadata_json FROM sys_chat_messages WHERE chat_id='c' ORDER BY sequence")]
    started, blocked = rows
    assert "QA 正在检查" in started[0] and "ui_actions" not in started[1]
    assert "QA 没能完成检查" in blocked[0] and "不代表交付物有问题" in blocked[0]
    assert any(action["type"] == "project.resume" for action in blocked[1]["ui_actions"])


def test_verdictless_qa_does_not_leave_task_in_progress(tmp_path, monkeypatch):
    from backend.orchestration import project_orchestrator as orchestrator

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "qa-status.db")
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path / "ws"))
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('p','QA',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,status,qa_status,deliverables_json,created_at,updated_at) VALUES('t1','p','Excel','under_review','in_progress','[\"report.xlsx\"]',?,?)", (stamp, stamp))
        agent = conn.execute("SELECT id FROM sys_agents WHERE role='excel_specialist'").fetchone()["id"]
        conn.execute("INSERT INTO sys_task_executions(id,task_id,agent_id,attempt_number,execution_status,started_at) VALUES('e1','t1',?,1,'succeeded',?)", (agent, stamp))
        conn.execute("INSERT INTO sys_task_execution_contexts(id,project_id,task_id,execution_id,context_version,context_payload_json,created_at,updated_at) VALUES('ctx','p','t1','e1',1,'{}',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_task_execution_jobs(id,project_id,task_id,execution_id,context_id,assigned_agent_id,status,execution_mode,attempt_number,created_at) VALUES('j1','p','t1','e1','ctx',?,'succeeded','serial',1,?)", (agent, stamp))

    # V2.21.1.0: a Task without any deliverable never reaches QA, so give it one.
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path / "ws"))
    artifacts = orchestrator._project_artifact_dir("p")
    artifacts.mkdir(parents=True)
    (artifacts / "report.xlsx").write_bytes(b"not empty")

    class QaAgent:
        enabled = True
        model = "m"

    class Registry:
        def get(self, _agent_id):
            return QaAgent()

    class Dispatcher:
        async def dispatch(self, **_kwargs):
            return {"success": False, "error": "QA Agent used its 8 inspection rounds and could not give a verdict."}

    monkeypatch.setattr(orchestrator, "_agent_registry", lambda: Registry())
    monkeypatch.setattr(orchestrator, "AgentRuntime", lambda *_a, **_k: object())
    monkeypatch.setattr(orchestrator, "AgentDispatcher", lambda *_a, **_k: Dispatcher())
    result = asyncio.run(orchestrator._run_independent_task_qa("t1", {"execution_id": "e1", "execution_job_id": "j1"}))
    assert result["decision"] == "blocked"
    with database.connect() as conn:
        task = conn.execute("SELECT status,qa_status FROM sys_tasks WHERE id='t1'").fetchone()
    assert task["status"] == "under_review" and task["qa_status"] == "pending"
    assert orchestrator._pending_qa_targets("p")  # "Continue" re-runs it


# ---------------------------------------------------------------------------
# 3. workspaces/<project>/artifacts/<name> works inside python_run
# ---------------------------------------------------------------------------

def test_python_run_accepts_workspace_style_paths(tmp_path):
    from backend.tools.python_tools import run_python_in_project

    workspace = tmp_path / "ws"
    art = workspace / "workspaces" / "proj-path-0001" / "artifacts"
    art.mkdir(parents=True)
    (art / "sales_clean.csv").write_text("a\n1\n", encoding="utf-8")
    code = (
        "rows = open('workspaces/proj-path-0001/artifacts/sales_clean.csv').read().splitlines()\n"
        "open('workspaces/proj-path-0001/artifacts/report.txt','w').write(str(len(rows)))\n"
    )
    result = run_python_in_project(workspace, "proj-path-0001", code)
    assert result["success"] is True, result
    assert (art / "report.txt").read_text() == "2"
    assert not (art / "workspaces").exists() and not (art / "artifacts").exists()


def test_qa_prompt_asks_for_a_method_review_not_a_rerun(monkeypatch):
    import inspect
    from backend.orchestration import project_orchestrator as orchestrator

    from backend.prompts import prompt_store
    source = prompt_store.default_text("process.qa_review")
    # V2.22.0.0: QA reviews the method (the Specialist's script) and the review points;
    # the system already ran the contract checks, so QA does not redo the work.
    assert "you do not redo it" in source and "specialist_script" in source and "review_results" in source
    assert "unknown is not a failure" in source
    assert 'prompt_store.get("process.qa_review")' in inspect.getsource(orchestrator._run_independent_task_qa)
