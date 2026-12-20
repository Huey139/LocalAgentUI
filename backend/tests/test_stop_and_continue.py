"""V2.19.2: Stop and Continue are one pair."""
from __future__ import annotations

import pytest

import asyncio

from backend import database
from backend.tests.test_project_outcome_notice import PROJECT_ID, _chat_messages, env  # noqa: F401  (fixture)


def _row(sql, *args):
    with database.connect() as conn:
        row = conn.execute(sql, args).fetchone()
    return dict(row) if row else None


def _hang_specialist(orchestrator, monkeypatch, started):
    class SlowDispatcher:
        async def dispatch(self, **kwargs):
            started.set()
            await asyncio.sleep(300)
            return {"success": True, "content": "never"}
    monkeypatch.setattr(orchestrator, "AgentDispatcher", lambda *_a, **_k: SlowDispatcher())


@pytest.mark.zh_ui
def test_stop_interrupts_the_running_task_without_counting_a_failure(env, monkeypatch):  # noqa: F811
    orchestrator, _state = env

    async def scenario():
        started = asyncio.Event()
        _hang_specialist(orchestrator, monkeypatch, started)
        assert orchestrator._schedule_execution_worker(PROJECT_ID)
        await asyncio.wait_for(started.wait(), timeout=10)
        assert _row("SELECT status FROM sys_tasks WHERE id='t1'")["status"] == "in_progress"
        return await orchestrator.stop_project_execution(PROJECT_ID)

    result = asyncio.run(scenario())
    assert result["stopped"] and result["interrupted_tasks"] == ["生成销售数据并计算汇总"]
    assert _row("SELECT status,retry_count FROM sys_tasks WHERE id='t1'") == {"status": "not_started", "retry_count": 0}
    assert _row("SELECT status FROM sys_project_execution_runs WHERE id='run-1'")["status"] == "paused"
    assert _row("SELECT execution_status FROM sys_task_executions WHERE task_id='t1'")["execution_status"] == "cancelled"
    assert _row("SELECT COUNT(*) AS n FROM sys_task_execution_jobs WHERE status IN ('queued','running')")["n"] == 0
    assert not orchestrator._execution_workers.get(PROJECT_ID)
    # A backend restart does not pick a stopped project up again.
    assert orchestrator.recover_interrupted_executions()["recovered"] == 0
    assert orchestrator.resume_active_project_executions() == 0
    notice = [m for m in _chat_messages() if m["metadata"].get("notice_kind") == "stopped"][-1]
    assert "已停止执行" in notice["content"] and "生成销售数据并计算汇总" in notice["content"]
    assert [a["type"] for a in notice["metadata"]["ui_actions"]][0] == "project.resume"


def test_continue_after_stop_runs_again_and_offers_stop(env, monkeypatch):  # noqa: F811
    orchestrator, state = env
    asyncio.run(orchestrator.stop_project_execution(PROJECT_ID))
    assert _row("SELECT status FROM sys_project_execution_runs WHERE id='run-1'")["status"] == "paused"

    async def started(project_id, payload):
        # What the real start does after a stop: a new active run and a worker.
        with database.connect() as conn:
            conn.execute("INSERT INTO sys_project_execution_runs(id,project_id,status,started_at,initiated_by) VALUES('run-2',?,'active',?,'main_agent')",
                         (project_id, database.now_iso()))
        orchestrator._schedule_execution_worker(project_id)
        return {"success": True, "next_action": "continue_project_execution"}
    monkeypatch.setattr(orchestrator, "start_or_resume_project_workflow", started)

    async def resume():
        result = await orchestrator.resume_project_from_chat(PROJECT_ID)
        # While it runs, the newest notice offers Stop.
        resumed = [m for m in _chat_messages() if m["metadata"].get("notice_kind") == "resumed"][-1]
        assert any(action["type"] == "project.stop" for action in resumed["metadata"]["ui_actions"])
        worker = orchestrator._execution_workers.get(PROJECT_ID)
        if worker:
            await worker
        return result

    asyncio.run(resume())
    # Once finished, the Stop button is retired again.
    resumed = [m for m in _chat_messages() if m["metadata"].get("notice_kind") == "resumed"][-1]
    assert not any(a["type"] == "project.stop" for a in resumed["metadata"].get("ui_actions", []))
    assert _row("SELECT status FROM sys_tasks WHERE id='t1'")["status"] == "completed"
    # Only the newest notice keeps a live Stop/Continue button.
    stopped = [m for m in _chat_messages() if m["metadata"].get("notice_kind") == "stopped"][-1]
    assert not any(a["type"] in {"project.resume", "project.stop"} for a in stopped["metadata"].get("ui_actions", []))


@pytest.mark.zh_ui
def test_stopping_an_idle_project_says_so(env):  # noqa: F811
    orchestrator, _ = env
    with database.connect() as conn:
        conn.execute("UPDATE sys_project_execution_runs SET status='completed'")
    result = asyncio.run(orchestrator.stop_project_execution(PROJECT_ID, post_notice=False))
    assert result["stopped"] is False and "没有在执行" in result["message"]


def test_short_stop_messages_are_recognised():
    from backend.main import _is_stop_request
    for text in ("停止", "停止执行", "请先暂停这个项目", "暂停一下", "stop", "Stop the project.", "pause execution"):
        assert _is_stop_request(text), text
    for text in ("停止使用 pandas 并改用 statsmodels", "stop using pandas", "先别停", "为什么停止了"):
        assert not _is_stop_request(text), text


def test_stop_endpoint(env):  # noqa: F811
    from fastapi.testclient import TestClient
    from backend import main
    response = TestClient(main.app).post(f"/api/v1/projects/{PROJECT_ID}/stop")
    assert response.status_code == 200 and response.json()["success"] is True
    assert _row("SELECT status FROM sys_project_execution_runs WHERE id='run-1'")["status"] == "paused"


def test_in_progress_task_without_a_live_attempt_is_still_named(env):  # noqa: F811
    orchestrator, _ = env
    with database.connect() as conn:
        conn.execute("UPDATE sys_tasks SET status='in_progress' WHERE id='t1'")
    result = asyncio.run(orchestrator.stop_project_execution(PROJECT_ID, post_notice=False))
    assert result["interrupted_tasks"] == ["生成销售数据并计算汇总"]
    assert _row("SELECT status FROM sys_tasks WHERE id='t1'")["status"] == "not_started"
