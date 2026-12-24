""""Continue execution" retries blocked Tasks whose failure was outside the Task,
and a Project Chat reply that promises a retry without a tool call is flagged."""
from __future__ import annotations

import pytest

import asyncio

from backend import database
from backend.tests.test_project_outcome_notice import CHAT_ID, PROJECT_ID, _chat_messages, env  # noqa: F401  (fixture)

HTTP_400 = "HTTPStatusError: Client error '400 Bad Request' for url 'http://localhost:11434/api/chat'"


def _block(task_id: str, error: str) -> None:
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("UPDATE sys_tasks SET status='blocked',retry_count=2 WHERE id=?", (task_id,))
        conn.execute("INSERT INTO sys_task_executions(id,task_id,attempt_number,execution_status,started_at,completed_at,error_message) "
                     "VALUES(?,?,3,'failed',?,?,?)", (f"exec-{task_id}", task_id, stamp, stamp, error))


def _task(task_id: str):
    with database.connect() as conn:
        return dict(conn.execute("SELECT status,retry_count FROM sys_tasks WHERE id=?", (task_id,)).fetchone())


def test_blocked_by_model_error_is_requeued_stuck_task_is_not(env):  # noqa: F811
    orchestrator, _state = env
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,description,status,completion_criteria,deliverables_json,qa_required,created_at,updated_at) "
                     "VALUES('t2',?,'写数据字典','x','not_started','x','[]',0,?,?)", (PROJECT_ID, stamp, stamp))
    _block("t1", HTTP_400)
    _block("t2", "Specialist reached the tool-call limit without finishing")

    requeued, stuck = orchestrator.requeue_blocked_tasks(PROJECT_ID)
    assert requeued == ["生成销售数据并计算汇总"] and stuck == ["写数据字典"]
    assert _task("t1") == {"status": "not_started", "retry_count": 0}
    assert _task("t2")["status"] == "blocked"


@pytest.mark.zh_ui
def test_resume_button_runs_the_requeued_task_and_says_so(env, monkeypatch):  # noqa: F811
    orchestrator, state = env
    _block("t1", HTTP_400)

    async def started(project_id, payload):
        return {"success": True, "next_action": "continue_project_execution"}
    monkeypatch.setattr(orchestrator, "start_or_resume_project_workflow", started)

    asyncio.run(orchestrator.resume_project_from_chat(PROJECT_ID))
    resumed = [m for m in _chat_messages() if m["metadata"].get("notice_kind") == "resumed"]
    assert resumed and "重新执行被阻塞的任务：生成销售数据并计算汇总" in resumed[-1]["content"]

    # The worker now picks the Task up again (before, it skipped blocked Tasks).
    asyncio.run(orchestrator._run_execution_worker(PROJECT_ID))
    assert state["calls"][0] != "qa_agent"
    assert _task("t1")["status"] == "completed"


@pytest.mark.zh_ui
def test_reply_promising_a_retry_without_a_tool_call_is_flagged(monkeypatch):
    from backend import main

    class Payload:
        origin = None

    chat = {"project_id": "p1"}
    monkeypatch.setattr(main, "project_execution_state", lambda _pid: {"state": "paused", "worker_running": False})
    note = main._unbacked_execution_claim(chat, Payload(), "我现在将立即重试该任务。", [], "生成 Excel 报告 这个步骤再执行一遍")
    assert "没有实际调用任何工具" in note

    # A turn that did call a tool, a system recovery turn, a running worker, or a plain answer: no note.
    assert main._unbacked_execution_claim(chat, Payload(), "已重新启动。", ["start_or_resume_project_execution"], "x") == ""
    system = Payload(); system.origin = "system"
    assert main._unbacked_execution_claim(chat, system, "我会重试。", [], "x") == ""
    assert main._unbacked_execution_claim(chat, Payload(), "任务 2 用的是 excel_report_from_csv 工具。", [], "x") == ""
    monkeypatch.setattr(main, "project_execution_state", lambda _pid: {"state": "running", "worker_running": True})
    assert main._unbacked_execution_claim(chat, Payload(), "我现在将立即重试该任务。", [], "x") == ""


def _live_resume_buttons():
    return [m for m in _chat_messages()
            if any(a.get("type") == "project.resume" for a in m["metadata"].get("ui_actions") or [])]


@pytest.mark.zh_ui
def test_resume_with_nothing_runnable_posts_one_notice_and_starts_nothing(env, monkeypatch):  # noqa: F811
    orchestrator, state = env
    _block("t1", "Specialist reached the tool-call limit without finishing")
    orchestrator._post_project_chat_notice(PROJECT_ID, "blocked", "Blocked: 生成销售数据并计算汇总")
    assert len(_live_resume_buttons()) == 1

    started = []

    async def start(project_id, payload):
        started.append(project_id)
        return {"success": True}
    monkeypatch.setattr(orchestrator, "start_or_resume_project_workflow", start)

    result = asyncio.run(orchestrator.resume_project_from_chat(PROJECT_ID))
    assert result["nothing_to_run"] is True and started == [] and state["calls"] == []
    kinds = [m["metadata"].get("notice_kind") for m in _chat_messages() if m["metadata"].get("notice_kind")]
    assert kinds[-1] == "nothing_to_run" and "resumed" not in kinds
    notice = _chat_messages()[-1]
    assert "没有可以继续执行的任务" in notice["content"] and "生成销售数据并计算汇总" in notice["content"]
    # Exactly one live "Continue execution" button: on the newest notice.
    live = _live_resume_buttons()
    assert len(live) == 1 and live[0]["metadata"]["notice_kind"] == "nothing_to_run"


def test_each_new_notice_retires_older_resume_buttons(env):  # noqa: F811
    orchestrator, _ = env
    orchestrator._post_project_chat_notice(PROJECT_ID, "blocked", "first")
    orchestrator._post_project_chat_notice(PROJECT_ID, "resumed", "")
    assert _live_resume_buttons() == []
    # Folder buttons on the old notice stay.
    first = next(m for m in _chat_messages() if m["metadata"].get("notice_kind") == "blocked")
    assert [a["type"] for a in first["metadata"]["ui_actions"]] == ["project.open_folder", "project.download_zip", "project.open_folder"]
