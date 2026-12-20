"""A Task stuck with one model may be retried once its Agent uses another model."""
from __future__ import annotations

import json

from backend import database
from backend.tests.test_project_outcome_notice import PROJECT_ID, env  # noqa: F401  (fixture)


def _fail(model: str) -> None:
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("UPDATE sys_tasks SET status='blocked' WHERE id='t1'")
        conn.execute("INSERT INTO sys_task_executions(id,task_id,attempt_number,execution_status,started_at,completed_at,error_message) "
                     "VALUES('e1','t1',2,'failed',?,?,'Invalid tool-call JSON: model x wrote a python_run call')", (stamp, stamp))
        conn.execute("INSERT INTO sys_task_execution_results(id,execution_id,task_id,project_id,agent_id,dispatch_id,result_text,result_json,created_at) "
                     "SELECT 'r1','e1','t1',project_id,NULL,'','',?,? FROM sys_tasks WHERE id='t1'",
                     (json.dumps({"agent_id": "developer", "model": model}), stamp))


def test_model_switch_unsticks_the_task(env, monkeypatch):  # noqa: F811
    orchestrator, _ = env

    class Agent:
        model = "qwen2.5-coder:3b"

    class Registry:
        def get(self, _agent_id):
            return Agent()

    monkeypatch.setattr(orchestrator, "_agent_registry", lambda: Registry())
    _fail("qwen2.5-coder:3b")
    with database.connect() as conn:
        assert orchestrator.task_stuck_reason(conn, "t1")  # same model: still stuck

    Agent.model = "qwen3.5:4b"
    with database.connect() as conn:
        assert orchestrator.task_stuck_reason(conn, "t1") is None
    assert orchestrator.requeue_blocked_tasks(PROJECT_ID)[0]
