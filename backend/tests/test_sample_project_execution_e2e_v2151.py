from __future__ import annotations

import asyncio
import csv
import json
from pathlib import Path

from backend import database
from backend.agents.agent_registry import AgentRegistry
from backend.agents.agent_runtime import AgentRuntime
from backend.orchestration import project_orchestrator as orchestrator


def test_project_worker_executes_specialist_chain_and_persists_terminal_state(tmp_path, monkeypatch):
    """Full backend orchestration/tool/file/QA path with deterministic local model substitute."""
    db_path = tmp_path / "e2e.db"
    workspace = tmp_path / "AgentWorkspace"
    workspace.mkdir()
    state = workspace / ".agent_state"
    state.mkdir()
    (state / "project_permissions.json").write_text(json.dumps({
        "project_root": str(workspace), "read_enabled": True, "write_enabled": True,
    }), encoding="utf-8")
    monkeypatch.setattr(database, "DB_PATH", db_path)
    monkeypatch.setenv("AGENT_WORKSPACE", str(workspace))
    database.initialize_database()
    monkeypatch.setattr(orchestrator, "is_project_execution_authorized", lambda _project_id: True)
    monkeypatch.setattr(orchestrator, "_require_authorized", lambda _project_id: None)

    project_id = "e2e-project-2151"
    task_ids = ["e2e-task-analyst", "e2e-task-summary", "e2e-task-excel", "e2e-task-qa"]
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,status,created_at,updated_at) VALUES(?,?,'planning',?,?)", (project_id, "Sample Sales Workbook", stamp, stamp))
        conn.execute("INSERT INTO sys_project_lifecycle(id,project_id,lifecycle_status,created_at,updated_at) VALUES(?,?, 'formal_project_approved',?,?)", ("e2e-life", project_id, stamp, stamp))
        conn.execute("INSERT INTO sys_project_plan_versions(id,project_id,version,plan_type,status,snapshot_json,created_at,approved_at) VALUES(?,?,1,'task_plan','approved','{}',?,?)", ("e2e-plan", project_id, stamp, stamp))
        specs = [
            (task_ids[0], "Generate sample CSV", "Generate the provided 20-row sample sales CSV in the project artifacts folder.", ["data_export"], False),
            (task_ids[1], "Calculate category summary", "Read the CSV, calculate category totals and write summary CSV.", ["data_analysis", "data_export"], False),
            (task_ids[2], "Create Excel workbook", "Create sales_analysis.xlsx with Raw Data and Category Summary sheets.", ["excel_processing"], False),
            (task_ids[3], "Independent deliverable QA", "Inspect the workbook and verify row counts and category totals.", ["quality_assurance"], False),
        ]
        for index, (task_id, name, description, caps, qa_required) in enumerate(specs):
            conn.execute("INSERT INTO sys_tasks(id,project_id,name,description,status,priority,completion_criteria,required_capabilities_json,qa_required,qa_status,created_at,updated_at) VALUES(?,?,?,?,'not_started','medium',?,?,?,'not_required',?,?)",
                         (task_id, project_id, name, description, f"Evidence for {name}", json.dumps(caps), int(qa_required), stamp, stamp))
            if index:
                conn.execute("INSERT INTO sys_task_dependencies(id,task_id,depends_on_task_id,created_at) VALUES(?,?,?,?)", (f"e2e-dep-{index}", task_id, task_ids[index-1], stamp))

    registry = AgentRegistry(role_directory=Path(__file__).parents[1] / "prompts" / "roles", config_path=state / "specialist_agents.json")
    runtime = AgentRuntime("http://127.0.0.1:11434/v1", "deterministic-test-model")
    tool_calls = []

    async def deterministic_dispatch(self, *, agent_id, task, context="", project_id=None, task_id=None, **kwargs):
        agent = registry.get(agent_id)
        manager = runtime._tool_manager(agent, project_id)
        if task_id == task_ids[0]:
            for directory in ("workspaces", f"workspaces/{project_id}", f"workspaces/{project_id}/artifacts"):
                result = manager.execute_result("workspace_create_directory", {"path": directory})
                if not result["success"]:
                    return {"success": False, "error": result["error"]}
            sample = Path(__file__).parents[2] / "examples/sample_excel_project/input/sales_data.csv"
            result = manager.execute_result("workspace_write", {"path": f"workspaces/{project_id}/artifacts/sales_data.csv", "content": sample.read_text(encoding="utf-8")})
            tool_calls.append("workspace_write")
        elif task_id == task_ids[1]:
            csv_path = f"workspaces/{project_id}/artifacts/sales_data.csv"
            result = manager.execute_result("workspace_inspect_csv", {"path": csv_path, "sample_rows": 20})
            if result["success"]:
                with (workspace / csv_path).open(newline="", encoding="utf-8") as handle:
                    records = list(csv.DictReader(handle))
                totals = {}
                for row in records:
                    totals[row["category"]] = totals.get(row["category"], 0.0) + float(row["revenue"])
                lines = ["category,total_revenue"] + [f"{key},{value:.2f}" for key, value in sorted(totals.items())]
                result = manager.execute_result("workspace_write", {"path": f"workspaces/{project_id}/artifacts/category_summary.csv", "content": "\n".join(lines)+"\n"})
            tool_calls.extend(["workspace_inspect_csv", "workspace_write"])
        elif task_id == task_ids[2]:
            with (workspace / f"workspaces/{project_id}/artifacts/sales_data.csv").open(newline="", encoding="utf-8") as handle:
                records = list(csv.DictReader(handle))
            with (workspace / f"workspaces/{project_id}/artifacts/category_summary.csv").open(newline="", encoding="utf-8") as handle:
                summary = list(csv.DictReader(handle))
            raw_rows = [[r["date"], r["region"], r["category"], float(r["revenue"])] for r in records]
            summary_rows = [[r["category"], float(r["total_revenue"])] for r in summary]
            result = manager.execute_result("excel_create_workbook", {"filename": "sales_analysis.xlsx", "sheets": [
                {"name": "Raw Data", "headers": ["date", "region", "category", "revenue"], "rows": raw_rows},
                {"name": "Category Summary", "headers": ["category", "total_revenue"], "rows": summary_rows},
            ]})
            tool_calls.append("excel_create_workbook")
        else:
            result = manager.execute_result("excel_inspect_workbook", {"filename": "sales_analysis.xlsx"})
            tool_calls.append("excel_inspect_workbook")
            if result["success"]:
                sheets = {item["name"]: item for item in result["result"]["sheets"]}
                if sheets.get("Raw Data", {}).get("max_row") != 21 or sheets.get("Category Summary", {}).get("max_row") != 4:
                    return {"success": False, "error": "QA failed: workbook dimensions mismatch."}
        if not result["success"]:
            return {"success": False, "error": result.get("error", "Tool execution failed")}
        return {"success": True, "agent_id": agent_id, "content": f"Task completed using actual local tools: {', '.join(tool_calls[-3:])}. Evidence: {json.dumps(result.get('result', {}), ensure_ascii=False)[:1000]}"}

    monkeypatch.setattr(orchestrator.AgentDispatcher, "dispatch", deterministic_dispatch)

    async def run():
        started = await orchestrator.start_project_execution(project_id)
        assert started["success"] is True
        # The real call_soon/create_task worker runs and dispatches all dependent tasks.
        for _ in range(100):
            await asyncio.sleep(0.05)
            with database.connect() as conn:
                status = conn.execute("SELECT status FROM sys_project_execution_runs WHERE project_id=? ORDER BY started_at DESC LIMIT 1", (project_id,)).fetchone()
            if status and status["status"] == "completed":
                break
        return started, status

    started, status = asyncio.run(run())
    assert status and status["status"] == "completed"
    with database.connect() as conn:
        task_rows = conn.execute("SELECT id,status FROM sys_tasks WHERE project_id=? ORDER BY created_at,id", (project_id,)).fetchall()
        job_rows = conn.execute("SELECT status FROM sys_task_execution_jobs WHERE project_id=?", (project_id,)).fetchall()
        execution_rows = conn.execute("SELECT execution_status FROM sys_task_executions WHERE task_id IN (SELECT id FROM sys_tasks WHERE project_id=?)", (project_id,)).fetchall()
    assert len(task_rows) == 4 and all(row["status"] == "completed" for row in task_rows)
    assert len(job_rows) == 4 and all(row["status"] == "succeeded" for row in job_rows)
    assert len(execution_rows) == 4 and all(row["execution_status"] == "succeeded" for row in execution_rows)
    assert set(tool_calls) >= {"workspace_write", "workspace_inspect_csv", "excel_create_workbook", "excel_inspect_workbook"}
    assert (workspace / "workspaces" / project_id / "artifacts" / "sales_analysis.xlsx").is_file()
