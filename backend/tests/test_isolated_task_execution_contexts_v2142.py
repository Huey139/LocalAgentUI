from __future__ import annotations

import asyncio
import json

from backend import database


def test_v022_migration_creates_separate_orchestration_and_task_contexts(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "isolated-contexts.db")
    database.initialize_database()
    with database.connect() as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {
            "sys_project_orchestration_contexts",
            "sys_task_execution_contexts",
            "sys_task_execution_jobs",
            "sys_task_execution_messages",
            "sys_task_execution_checkpoints",
        }.issubset(tables)
        execution_columns = {row[1] for row in conn.execute("PRAGMA table_info(sys_task_executions)")}
        assert {"execution_job_id", "context_id"}.issubset(execution_columns)


def test_task_transcripts_are_persisted_per_execution_job_without_chat_history(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "task-transcripts.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('p','Project',?,?)", (stamp, stamp))
        for task_id, job_id, context_id in (("t1", "j1", "c1"), ("t2", "j2", "c2")):
            conn.execute("INSERT INTO sys_tasks(id,project_id,name,created_at,updated_at) VALUES(?,?,?, ?,?)", (task_id, "p", task_id, stamp, stamp))
            conn.execute("INSERT INTO sys_task_execution_contexts(id,project_id,task_id,context_version,context_payload_json,created_at,updated_at) VALUES(?,?,?,1,'{}',?,?)", (context_id, "p", task_id, stamp, stamp))
            conn.execute("INSERT INTO sys_task_execution_jobs(id,project_id,task_id,context_id,status,created_at) VALUES(?,?,?,?,'running',?)", (job_id, "p", task_id, context_id, stamp))

    from backend.agents.agent_runtime import AgentRuntime

    AgentRuntime._persist_task_messages("j1", [
        {"role": "system", "content": "Task-specific system prompt"},
        {"role": "user", "content": "Execute T1"},
        {"role": "assistant", "content": "T1 result"},
    ])
    AgentRuntime._persist_task_messages("j2", [
        {"role": "system", "content": "Task-specific system prompt"},
        {"role": "user", "content": "Execute T2"},
    ])

    with database.connect() as conn:
        t1 = conn.execute("SELECT role,content FROM sys_task_execution_messages WHERE execution_job_id='j1' ORDER BY sequence_no").fetchall()
        t2 = conn.execute("SELECT role,content FROM sys_task_execution_messages WHERE execution_job_id='j2' ORDER BY sequence_no").fetchall()
    assert [row["content"] for row in t1] == ["Task-specific system prompt", "Execute T1", "T1 result"]
    assert [row["content"] for row in t2] == ["Task-specific system prompt", "Execute T2"]
    assert all("T1" not in row["content"] for row in t2)
    assert all("T2" not in row["content"] for row in t1)


def test_dispatcher_passes_task_execution_identity_to_runtime():
    from backend.agents.agent_dispatcher import AgentDispatcher

    class Agent:
        agent_id = "analyst"
        enabled = True
        model = "local-model"

    class Registry:
        def get(self, agent_id):
            return Agent() if agent_id == "analyst" else None
        def list_agents(self):
            return []

    class Result:
        def as_dict(self):
            return {"success": True, "content": "done"}

    class Runtime:
        async def execute(self, agent, task, context, model, **kwargs):
            self.kwargs = kwargs
            return Result()

    async def run():
        runtime = Runtime()
        dispatcher = AgentDispatcher(Registry(), runtime)
        result = await dispatcher.dispatch(
            agent_id="analyst", task="Do T1", execution_scope="project",
            project_id="p", task_id="t1", execution_job_id="job-1", context_id="ctx-1",
        )
        assert result["success"] is True
        assert runtime.kwargs["execution_job_id"] == "job-1"
        assert runtime.kwargs["context_id"] == "ctx-1"

    asyncio.run(run())


def test_project_task_execution_creates_its_own_job_context_and_handoff_artifacts(tmp_path, monkeypatch):
    import asyncio
    from backend.orchestration import project_orchestrator as orchestrator

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "task-job-execution.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        project_id, task_id = "job-project", "job-task"
        agent = conn.execute("SELECT id,role FROM sys_agents WHERE role='developer' LIMIT 1").fetchone()
        conn.execute("INSERT INTO sys_projects(id,name,status,created_at,updated_at) VALUES(?,?, 'active',?,?)", (project_id, "Job Project", stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,description,status,completion_criteria,created_at,updated_at) VALUES(?,?,?,?,'not_started',?,?,?)", (task_id, project_id, "Build workbook", "Create an Excel workbook", "Workbook exists and is validated", stamp, stamp))
        conn.execute("INSERT INTO sys_task_assignments(id,task_id,agent_id,assignment_type,assigned_at) VALUES(?,?,?,'primary',?)", ("job-assignment", task_id, agent["id"], stamp))
        conn.execute("INSERT INTO sys_project_execution_runs(id,project_id,status,started_at,initiated_by) VALUES(?,?, 'active',?,'main_agent')", ("job-run", project_id, stamp))

    class RuntimeAgent:
        enabled = True
        model = "local-model"

    class Registry:
        def get(self, agent_id):
            return RuntimeAgent() if agent_id == "developer" else None
        def list_agents(self):
            return []

    class DispatchResult:
        async def dispatch(self, **kwargs):
            assert kwargs["execution_job_id"]
            assert kwargs["context_id"]
            assert "Project Chat history" in kwargs["context"]
            # V2.21.1.0: a reply without any file is rework, so the job writes one.
            folder = orchestrator._project_artifact_dir(kwargs["project_id"])
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "workbook_notes.md").write_text("# Workbook\n\nGenerated for the job test.\n", encoding="utf-8")
            return {"success": True, "content": "Workbook generated.", "dispatch_id": "dispatch-1"}

    monkeypatch.setattr(orchestrator, "_require_authorized", lambda _project_id: None)
    monkeypatch.setattr(orchestrator, "_agent_registry", lambda: Registry())
    monkeypatch.setattr(orchestrator, "AgentRuntime", lambda *_args, **_kwargs: object())
    monkeypatch.setattr(orchestrator, "AgentDispatcher", lambda *_args, **_kwargs: DispatchResult())

    result = asyncio.run(orchestrator.execute_project_task(task_id))
    assert result["success"] is True
    with database.connect() as conn:
        job = conn.execute("SELECT * FROM sys_task_execution_jobs WHERE task_id=?", (task_id,)).fetchone()
        context = conn.execute("SELECT * FROM sys_task_execution_contexts WHERE task_id=?", (task_id,)).fetchone()
        execution = conn.execute("SELECT execution_job_id,context_id FROM sys_task_executions WHERE task_id=?", (task_id,)).fetchone()
        checkpoint = conn.execute("SELECT checkpoint_type FROM sys_task_execution_checkpoints WHERE execution_job_id=?", (job["id"],)).fetchone()
    assert job["status"] == "succeeded"
    assert job["execution_mode"] == "serial"
    assert json.loads(job["input_artifacts_json"]) == []
    assert context["id"] == execution["context_id"]
    assert job["id"] == execution["execution_job_id"]
    assert checkpoint["checkpoint_type"] == "specialist_result"


def test_main_agent_orchestration_context_is_bounded_and_excludes_transcripts(tmp_path, monkeypatch):
    from backend.orchestration.project_orchestrator import get_project_orchestration_context

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "main-agent-context.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('p','Project',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,status,priority,created_at,updated_at) VALUES('t','p','Task A','not_started','high',?,?)", (stamp, stamp))
    context = get_project_orchestration_context("p")
    assert context["project_state"]["project_id"] == "p"
    assert context["project_state"]["tasks"][0]["id"] == "t"
    assert "transcript" not in json.dumps(context["project_state"]).lower()
    assert "excludes Project Chat history" in context["source_policy"]
