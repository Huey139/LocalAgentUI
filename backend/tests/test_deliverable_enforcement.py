"""Regression tests for A–D: backend-verified deliverables, tool nudge,
python_run, plan validation, compact Specialist prompt and QA file scope."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
import types

import pytest
from fastapi import HTTPException

from backend import database


PROJECT_ID = "deliv-project-0001"


def _seed_task(conn, task_id, *, deliverables, status="not_started", retry_count=0, role="developer"):
    stamp = database.now_iso()
    agent = conn.execute("SELECT id FROM sys_agents WHERE role=? LIMIT 1", (role,)).fetchone()
    conn.execute(
        "INSERT INTO sys_tasks(id,project_id,name,description,status,completion_criteria,deliverables_json,retry_count,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (task_id, PROJECT_ID, f"Task {task_id}", "Build the report", status, "File exists", json.dumps(deliverables), retry_count, stamp, stamp),
    )
    conn.execute("INSERT INTO sys_task_assignments(id,task_id,agent_id,assignment_type,assigned_at) VALUES(?,?,?,'primary',?)", (f"asg-{task_id}", task_id, agent["id"], stamp))


@pytest.fixture()
def project_env(tmp_path, monkeypatch):
    from backend.orchestration import project_orchestrator as orchestrator

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "deliverables.db")
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path / "ws"))
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,status,created_at,updated_at) VALUES(?,?,'active',?,?)", (PROJECT_ID, "Deliverables", stamp, stamp))
        conn.execute("INSERT INTO sys_project_execution_runs(id,project_id,status,started_at,initiated_by) VALUES('run-1',?,'active',?,'main_agent')", (PROJECT_ID, stamp))

    class RuntimeAgent:
        enabled = True
        model = "local-model"

    class Registry:
        def get(self, agent_id):
            return RuntimeAgent()

        def list_agents(self):
            return []

    state = {"calls": [], "writer": None}

    class Dispatcher:
        async def dispatch(self, **kwargs):
            state["calls"].append(kwargs)
            if state["writer"]:
                state["writer"]()
            return {"success": True, "content": "## 方案\n1. 创建工作簿\n2. 写入数据", "dispatch_id": "d"}

    monkeypatch.setattr(orchestrator, "_require_authorized", lambda _pid: None)
    monkeypatch.setattr(orchestrator, "_agent_registry", lambda: Registry())
    monkeypatch.setattr(orchestrator, "AgentRuntime", lambda *_a, **_k: object())
    monkeypatch.setattr(orchestrator, "AgentDispatcher", lambda *_a, **_k: Dispatcher())
    art_dir = tmp_path / "ws" / "workspaces" / PROJECT_ID / "artifacts"
    art_dir.mkdir(parents=True)
    return orchestrator, state, art_dir


def test_text_only_result_without_file_is_failed(project_env):
    orchestrator, state, _ = project_env
    with database.connect() as conn:
        _seed_task(conn, "t1", deliverables=["sales_report.xlsx（含汇总表）"])
    result = asyncio.run(orchestrator.execute_project_task("t1"))
    assert result["success"] is False
    assert "Missing deliverables: sales_report.xlsx" in result["result"]["error"]   # V2.22.5.4: follows the language setting
    with database.connect() as conn:
        task = conn.execute("SELECT status FROM sys_tasks WHERE id='t1'").fetchone()
        job = conn.execute("SELECT status,error_message FROM sys_task_execution_jobs WHERE task_id='t1'").fetchone()
    assert task["status"] == "rework_required"
    assert job["status"] == "failed" and "Missing deliverables" in job["error_message"]


def test_stale_file_does_not_count(project_env):
    orchestrator, _, art_dir = project_env
    old = art_dir / "sales_report.xlsx"
    old.write_bytes(b"old")
    past = time.time() - 3600
    os.utime(old, (past, past))
    with database.connect() as conn:
        _seed_task(conn, "t1", deliverables=["sales_report.xlsx"])
    result = asyncio.run(orchestrator.execute_project_task("t1"))
    assert result["success"] is False


def test_fresh_file_is_registered_and_visible_downstream(project_env):
    orchestrator, state, art_dir = project_env
    state["writer"] = lambda: _real_xlsx(art_dir / "sales_report.xlsx")
    with database.connect() as conn:
        _seed_task(conn, "t1", deliverables=["sales_report.xlsx"])
        _seed_task(conn, "qa", deliverables=[], role="qa_agent")
        conn.execute("INSERT INTO sys_task_dependencies(id,task_id,depends_on_task_id,created_at) VALUES('dep','qa','t1',?)", (database.now_iso(),))
    result = asyncio.run(orchestrator.execute_project_task("t1"))
    assert result["success"] is True
    assert result["result"]["verified_deliverables"] == ["sales_report.xlsx"]
    with database.connect() as conn:
        artifact = conn.execute("SELECT artifact_id,artifact_name,status,task_id,workspace_id FROM sys_artifacts WHERE task_id='t1'").fetchone()
        job = conn.execute("SELECT output_artifacts_json FROM sys_task_execution_jobs WHERE task_id='t1'").fetchone()
        conn.execute("UPDATE sys_tasks SET status='completed' WHERE id='t1'")
    assert artifact["artifact_name"] == "sales_report.xlsx" and artifact["status"] == "validated"
    assert json.loads(job["output_artifacts_json"]) == [artifact["artifact_id"]]
    state["writer"] = None
    qa_result = asyncio.run(orchestrator.execute_project_task("qa"))
    assert qa_result["success"] is True  # QA tasks are not checked for their own files
    qa_context = json.loads(state["calls"][-1]["context"].split("\n", 1)[1])
    assert [a["artifact_name"] for a in qa_context["dependency_artifacts"]] == ["sales_report.xlsx"]


def test_retry_carries_previous_attempt_error(project_env):
    orchestrator, state, _ = project_env
    with database.connect() as conn:
        _seed_task(conn, "t1", deliverables=["out.csv"])
    asyncio.run(orchestrator.execute_project_task("t1"))
    asyncio.run(orchestrator.execute_project_task("t1"))
    retry_context = json.loads(state["calls"][-1]["context"].split("\n", 1)[1])
    assert "Missing deliverables: out.csv" in retry_context["previous_attempt_error"]
    first_context = json.loads(state["calls"][0]["context"].split("\n", 1)[1])
    assert "previous_attempt_error" not in first_context


# --- B: nudge once when the model only writes text -------------------------

def _run_runtime(monkeypatch, tmp_path, replies, *, agent_id="excel_specialist", capabilities=("excel_processing", "python_execution")):
    from backend.agents import agent_runtime as rt
    from backend.agents.agent_registry import AgentDefinition

    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path / "ws"))
    fake_main = types.ModuleType("backend.main")

    async def ensure(_model):
        return {"status": "applied"}

    async def verify(*_args):
        return None

    fake_main._ensure_ollama_model_runtime = ensure
    fake_main._get_model_runtime_config = lambda _m: {"num_ctx": 4096}
    fake_main._verify_post_inference_runtime_context = verify
    monkeypatch.setitem(sys.modules, "backend.main", fake_main)
    monkeypatch.setattr(rt.AgentRuntime, "_persist_task_messages", staticmethod(lambda *_a: None))
    from backend.prompts import prompt_manager as pm
    monkeypatch.setattr(pm, "load_project_prompt", lambda _pid: ("# Project Instructions\n\n## Project Scope\nQ1 sales\n\n## Risks\nnone", {"status": "active", "version": 1}))
    seen = []
    queue = list(replies)

    async def fake_chat(_client, _url, body, num_ctx):
        seen.append({"messages": [dict(m) for m in body["messages"]], "tools": [t["function"]["name"] for t in body.get("tools", [])],
                     "stream": body.get("stream")})
        return {"choices": [{"message": queue.pop(0)}]}

    monkeypatch.setattr(rt, "ollama_native_chat", fake_chat)
    agent = AgentDefinition(agent_id, agent_id, "Role prompt", "", "m", tuple(capabilities), (), (), True, (), ())
    result = asyncio.run(rt.AgentRuntime("http://x", "m").execute(agent, "Make sales_report.xlsx", "{}", project_id=PROJECT_ID, task_id="t1", execution_job_id="job1"))
    return result, seen


def test_runtime_nudges_once_when_no_tool_called(monkeypatch, tmp_path):
    result, seen = _run_runtime(monkeypatch, tmp_path, [
        {"content": "计划：先建表再写数据"},
        {"content": "", "tool_calls": [{"id": "c1", "function": {"name": "python_run", "arguments": {"code": "open('sales_report.xlsx','w').write('x')"}}}]},
        {"content": "已生成 sales_report.xlsx"},
    ])
    assert result.success is True
    assert len(seen) == 3
    assert "你还没有调用任何工具" in seen[1]["messages"][-1]["content"]
    assert (tmp_path / "ws" / "workspaces" / PROJECT_ID / "artifacts" / "sales_report.xlsx").is_file()


def test_specialist_requests_are_streamed(monkeypatch, tmp_path):
    # Streaming makes the 600 s HTTP timeout apply between chunks, so a long
    # Thinking round is not cut off as ReadTimeout.
    _, seen = _run_runtime(monkeypatch, tmp_path, [{"content": "x"}, {"content": "y"}])
    assert all(call["stream"] is True for call in seen)


def test_runtime_nudges_only_once(monkeypatch, tmp_path):
    result, seen = _run_runtime(monkeypatch, tmp_path, [{"content": "计划 A"}, {"content": "计划 B"}])
    assert len(seen) == 2
    assert result.success is True and result.content == "计划 B"  # A1 in the orchestrator then rejects it


def test_project_task_tools_exclude_sqlite_and_include_python(monkeypatch, tmp_path):
    _, seen = _run_runtime(monkeypatch, tmp_path, [{"content": "x"}, {"content": "y"}])
    tools = set(seen[0]["tools"])
    assert "python_run" in tools and "excel_create_workbook" in tools
    assert not any(name.startswith("sqlite") for name in tools)
    system_prompt = seen[0]["messages"][0]["content"]
    assert "artifacts/" in system_prompt and "不要做项目规划" in system_prompt
    assert "# P0.5" not in system_prompt and "# P1" not in system_prompt and "# P3" not in system_prompt
    assert "Q1 sales" in system_prompt and "Risks" not in system_prompt
    assert len(system_prompt) < 4000


# --- C: python_run ----------------------------------------------------------

def test_python_run_writes_in_artifacts_and_reports_errors(tmp_path):
    from backend.tools.python_tools import run_python_in_project

    ok = run_python_in_project(tmp_path, PROJECT_ID, "import openpyxl\nwb=openpyxl.Workbook(); wb.save('r.xlsx'); print('done')")
    assert ok["success"] is True and ok["files_written"] == ["r.xlsx"] and "done" in ok["stdout"]
    assert (tmp_path / "workspaces" / PROJECT_ID / "artifacts" / "r.xlsx").is_file()
    bad = run_python_in_project(tmp_path, PROJECT_ID, "raise ValueError('boom')")
    assert bad["success"] is False and "boom" in bad["stderr"]


def test_python_execution_capability_grants_python_run():
    from backend.capability_catalog import resolve_agent_tool_permissions, get_assignable_capability_ids

    assert "python_execution" in get_assignable_capability_ids()
    assert "python_run" in resolve_agent_tool_permissions(["python_execution"])["effective_tools"]


# --- D1: plan validation ----------------------------------------------------

@pytest.fixture()
def plan_db(tmp_path, monkeypatch):
    from backend import project_api

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "plan.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,status,created_at,updated_at) VALUES('p1','P','planning',?,?)", (stamp, stamp))
    return project_api


def test_plan_over_the_limit_gets_concrete_merges(plan_db, monkeypatch):
    from backend.core import language
    language.update_settings(language="zh-CN")
    monkeypatch.setenv("LOCAL_AGENT_MAX_PLAN_TASKS", "3")
    tasks = [{"task_key": f"t{i}", "name": f"T{i}", "deliverables": [f"f{i}.csv"]} for i in range(4)]
    with pytest.raises(HTTPException) as exc:
        plan_db.create_project_task_plan("p1", tasks)
    assert exc.value.status_code == 400 and "只需要减少 1 个" in exc.value.detail and "不要把所有任务合成一个" in exc.value.detail


def test_plan_rejects_non_qa_task_without_file(plan_db):
    with pytest.raises(HTTPException) as exc:
        plan_db.create_project_task_plan("p1", [
            {"task_key": "env", "name": "环境准备与工具检查", "deliverables": ["环境就绪"]},
            {"task_key": "build", "name": "生成报表", "deliverables": ["sales_report.xlsx"]},
        ])
    assert exc.value.status_code == 400 and "环境准备与工具检查" in exc.value.detail
    assert plan_db.list_project_tasks("p1") == []


def test_plan_auto_links_qa_to_all_work_tasks(plan_db):
    result = plan_db.create_project_task_plan("p1", [
        {"task_key": "data", "name": "生成数据", "deliverables": ["data.csv"]},
        {"task_key": "report", "name": "生成报表", "deliverables": ["sales_report.xlsx"]},
        {"task_key": "qa", "name": "QA 检查", "required_capabilities": ["quality_assurance"]},
    ])
    assert result["dependency_count"] == 2
    with database.connect() as conn:
        edges = {(r[0], r[1]) for r in conn.execute("SELECT t.name,dep.name FROM sys_task_dependencies d JOIN sys_tasks t ON t.id=d.task_id JOIN sys_tasks dep ON dep.id=d.depends_on_task_id")}
    assert edges == {("QA 检查", "生成数据"), ("QA 检查", "生成报表")}


# --- D2: compact Specialist prompt -------------------------------------------

def test_scope_and_deliverables_extraction():
    from backend.prompts.prompt_manager import project_scope_and_deliverables

    p4 = "# Project Instructions\n\n## Project Identity\n- Project ID: x\n\n## Project Scope\nSales report for Q1\n\n## Deliverables\n[\"sales_report.xlsx\"]\n\n## Risks\nLots of text\n"
    short = project_scope_and_deliverables(p4)
    assert "Sales report for Q1" in short and "sales_report.xlsx" in short
    assert "Risks" not in short and "Project ID" not in short
    assert len(project_scope_and_deliverables(p4.replace("Sales report for Q1", "x" * 5000))) <= 800 + len("\n[truncated]")


def test_empty_final_reply_gets_one_nudge_then_succeeds(monkeypatch, tmp_path):
    result, seen = _run_runtime(monkeypatch, tmp_path, [
        {"content": "", "tool_calls": [{"id": "c1", "function": {"name": "python_run", "arguments": {"code": "open('sales_report.xlsx','w').write('x')"}}}]},
        {"content": ""},
        {"content": "已生成 sales_report.xlsx"},
    ])
    assert result.success is True
    assert "你的回复是空的" in seen[2]["messages"][-1]["content"]


def test_empty_final_reply_fails_after_single_nudge(monkeypatch, tmp_path):
    result, seen = _run_runtime(monkeypatch, tmp_path, [
        {"content": "", "tool_calls": [{"id": "c1", "function": {"name": "python_run", "arguments": {"code": "print(1)"}}}]},
        {"content": ""},
        {"content": ""},
    ])
    assert result.success is False
    assert len(seen) == 3


def test_project_file_tools_accept_paths_copied_from_other_tools(tmp_path):
    from backend.tools.file_management_tools import WorkspaceFileManager

    root = tmp_path / "ws" / "workspaces" / PROJECT_ID / "artifacts"
    root.mkdir(parents=True)
    (root / "sales_report.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    fm = WorkspaceFileManager(root, tmp_path / "ws" / ".agent_state",
                              root_aliases=(f"workspaces/{PROJECT_ID}/artifacts", "artifacts"))
    for spelling in ("artifacts", f"workspaces/{PROJECT_ID}/artifacts", ".", "./artifacts/"):
        listing = fm.list(spelling)
        assert "sales_report.csv" in json.dumps(listing), spelling
    assert fm.resolve(f"workspaces/{PROJECT_ID}/artifacts/sales_report.csv") == (root / "sales_report.csv").resolve()
    assert fm.resolve("artifacts/sales_report.csv") == (root / "sales_report.csv").resolve()
    with pytest.raises(ValueError):
        fm.resolve("../../secret.txt")


def _real_xlsx(path, rows=3):
    from openpyxl import Workbook
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["region", "amount"])
    for index in range(rows):
        sheet.append([f"r{index}", index + 1])
    workbook.save(path)
