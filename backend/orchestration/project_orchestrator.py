from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..database import connect, new_id, now_iso
from ..agents.agent_registry import AgentRegistry
from ..agents.agent_runtime import AgentRuntime
from ..agents.agent_dispatcher import AgentDispatcher
from ..agents.agent_result_manager import AgentResultManager
from ..project_prompts import get_project_prompt
from ..project_api import is_project_execution_authorized
from ..services.resource_registry import project_data_readiness

router = APIRouter(prefix="/api/v1", tags=["Autonomous Project Execution"])


def _agent_registry() -> AgentRegistry:
    workspace = Path(os.getenv("AGENT_WORKSPACE", str(Path.home() / "AgentWorkspace"))).expanduser()
    return AgentRegistry(config_path=workspace / ".agent_state" / "specialist_agents.json")


def _require_project(conn, project_id: str):
    project = conn.execute("SELECT * FROM sys_projects WHERE id=?", (project_id,)).fetchone()
    if not project:
        raise HTTPException(404, "Project not found")
    return project


def _require_authorized(project_id: str) -> None:
    if not is_project_execution_authorized(project_id):
        raise HTTPException(403, "Project execution requires Product Owner authorisation and an active Project Prompt (P4).")


def _ready_tasks(conn, project_id: str) -> list[dict[str, Any]]:
    rows = conn.execute("""
        SELECT t.*,
          (SELECT a.agent_id FROM sys_task_assignments a WHERE a.task_id=t.id AND a.assignment_type='primary' AND a.unassigned_at IS NULL ORDER BY a.assigned_at DESC LIMIT 1) AS assigned_agent_id,
          (SELECT ag.name FROM sys_task_assignments a JOIN sys_agents ag ON ag.id=a.agent_id WHERE a.task_id=t.id AND a.assignment_type='primary' AND a.unassigned_at IS NULL ORDER BY a.assigned_at DESC LIMIT 1) AS assigned_agent_name
        FROM sys_tasks t
        WHERE t.project_id=? AND t.status IN ('not_started','rework_required')
          AND NOT EXISTS (
            SELECT 1 FROM sys_task_dependencies d JOIN sys_tasks dep ON dep.id=d.depends_on_task_id
            WHERE d.task_id=t.id AND dep.status!='completed'
          )
        ORDER BY CASE t.priority WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END,
                 t.created_at,t.id
    """, (project_id,)).fetchall()
    return [dict(row) for row in rows]


class ReviewPayload(BaseModel):
    decision: str = Field(pattern="^(accept|revise|reject)$")
    comment: str = Field(default="", max_length=4000)


class AssignmentPlanPayload(BaseModel):
    overwrite_existing: bool = False


def recover_interrupted_executions() -> dict[str, int]:
    """Reconcile persisted running attempts left behind by a process shutdown."""
    stamp = now_iso()
    recovered = 0
    blocked = 0
    with connect() as conn:
        rows = conn.execute("SELECT e.*,t.project_id,t.retry_count FROM sys_task_executions e JOIN sys_tasks t ON t.id=e.task_id WHERE e.execution_status='running'").fetchall()
        for row in rows:
            next_retry = int(row["retry_count"]) + 1
            terminal = next_retry >= 3
            task_status = "blocked" if terminal else "rework_required"
            conn.execute("UPDATE sys_task_executions SET execution_status='interrupted',completed_at=?,error_message='Execution was interrupted by application shutdown or process failure.' WHERE id=?", (stamp, row["id"]))
            conn.execute("UPDATE sys_tasks SET status=?,retry_count=?,updated_at=? WHERE id=?", (task_status, min(next_retry, 2), stamp, row["task_id"]))
            if row["agent_id"]:
                conn.execute("UPDATE sys_agents SET status='available',updated_at=? WHERE id=? AND status!='disabled'", (stamp, row["agent_id"]))
            conn.execute("INSERT INTO sys_activity_logs(id,project_id,task_id,agent_id,actor_type,action,details_json,created_at) VALUES(?,?,?,?,'system','task.execution_interrupted',?,?)", (new_id(), row["project_id"], row["task_id"], row["agent_id"], json.dumps({"execution_id": row["id"], "task_status": task_status, "retry_count": min(next_retry, 2)}), stamp))
            recovered += 1
            blocked += int(terminal)
    return {"recovered": recovered, "blocked": blocked}


def execution_overview(project_id: str) -> dict[str, Any]:
    with connect() as conn:
        project = _require_project(conn, project_id)
        lifecycle = conn.execute("SELECT lifecycle_status FROM sys_project_lifecycle WHERE project_id=?", (project_id,)).fetchone()
        counts = {row["status"]: row["n"] for row in conn.execute("SELECT status,COUNT(*) AS n FROM sys_tasks WHERE project_id=? GROUP BY status", (project_id,)).fetchall()}
        total = sum(counts.values())
        completed = counts.get("completed", 0)
        active_run = conn.execute("SELECT * FROM sys_project_execution_runs WHERE project_id=? AND status='active' ORDER BY started_at DESC LIMIT 1", (project_id,)).fetchone()
        recent = conn.execute("""SELECT e.id AS execution_id,e.task_id,e.agent_id,e.attempt_number,e.execution_status,e.started_at,e.completed_at,e.error_message,r.id AS result_id,r.review_status,r.result_text,r.review_comment
            FROM sys_task_executions e LEFT JOIN sys_task_execution_results r ON r.execution_id=e.id
            JOIN sys_tasks t ON t.id=e.task_id WHERE t.project_id=? ORDER BY e.started_at DESC LIMIT 30""", (project_id,)).fetchall()
        ready = _ready_tasks(conn, project_id)
    prompt_active = False
    try:
        prompt_active = bool(get_project_prompt(project_id).get("active_version"))
    except (OSError, ValueError):
        pass
    return {
        "project_id": project_id, "project_name": project["name"], "project_status": project["status"],
        "lifecycle_status": lifecycle["lifecycle_status"] if lifecycle else None,
        "execution_authorized": bool(lifecycle and lifecycle["lifecycle_status"] in {"execution_authorized", "in_progress"}) and prompt_active,
        "active_project_prompt": prompt_active, "active_run": dict(active_run) if active_run else None,
        "task_counts": counts, "task_total": total, "completed_tasks": completed,
        "progress_percent": round(completed / total * 100, 1) if total else 0,
        "ready_tasks": ready, "recent_executions": [dict(row) for row in recent],
        "execution_mode": "single_model_serial",
    }




def _workflow_event(conn, workflow_id: str, event_type: str, details: dict[str, Any] | None = None, actor: str = "system") -> None:
    conn.execute(
        "INSERT INTO sys_workflow_events(id,workflow_run_id,event_type,actor_type,details_json,created_at) VALUES(?,?,?,?,?,?)",
        (new_id(), workflow_id, event_type, actor, json.dumps(details or {}, ensure_ascii=False, default=str), now_iso()),
    )


def _workflow_step(conn, workflow_id: str, step_key: str, step_order: int, status: str, output: dict[str, Any] | None = None, error: str = "") -> None:
    stamp = now_iso()
    existing = conn.execute("SELECT id FROM sys_workflow_steps WHERE workflow_run_id=? AND step_key=?", (workflow_id, step_key)).fetchone()
    if existing:
        conn.execute("UPDATE sys_workflow_steps SET status=?,output_json=?,started_at=COALESCE(started_at,?),completed_at=?,error_message=? WHERE id=?",
                      (status, json.dumps(output or {}, ensure_ascii=False, default=str), stamp if status == "running" else None, stamp if status in {"completed", "skipped", "failed", "blocked"} else None, error, existing["id"]))
    else:
        conn.execute("INSERT INTO sys_workflow_steps(id,workflow_run_id,step_key,step_order,status,output_json,started_at,completed_at,error_message) VALUES(?,?,?,?,?,?,?,?,?)",
                     (new_id(), workflow_id, step_key, step_order, status, json.dumps(output or {}, ensure_ascii=False, default=str), stamp if status == "running" else None, stamp if status in {"completed", "skipped", "failed", "blocked"} else None, error))


def workflow_snapshot(project_id: str) -> dict[str, Any]:
    with connect() as conn:
        _require_project(conn, project_id)
        run = conn.execute("SELECT * FROM sys_workflow_runs WHERE project_id=? ORDER BY created_at DESC LIMIT 1", (project_id,)).fetchone()
        if not run:
            return {"project_id": project_id, "workflow": None, "steps": [], "events": []}
        workflow = dict(run)
        steps = [dict(row) for row in conn.execute("SELECT * FROM sys_workflow_steps WHERE workflow_run_id=? ORDER BY step_order", (run["id"],)).fetchall()]
        events = [dict(row) for row in conn.execute("SELECT * FROM sys_workflow_events WHERE workflow_run_id=? ORDER BY created_at DESC LIMIT 50", (run["id"],)).fetchall()]
    workflow["state"] = json.loads(workflow.pop("state_json") or "{}")
    for item in steps:
        item["input"] = json.loads(item.pop("input_json") or "{}")
        item["output"] = json.loads(item.pop("output_json") or "{}")
    for item in events:
        item["details"] = json.loads(item.pop("details_json") or "{}")
    return {"project_id": project_id, "workflow": workflow, "steps": steps, "events": events}


@router.get("/projects/{project_id}/workflow")
def get_project_workflow(project_id: str):
    return workflow_snapshot(project_id)


@router.post("/projects/{project_id}/workflow/start-or-resume")
async def start_or_resume_project_workflow(project_id: str, payload: dict[str, Any] | None = None):
    """Persist a workflow run and advance it through the existing governed execution pipeline.

    This is idempotent for active workflows: repeated user messages resume the existing
    run instead of creating another execution run or duplicating task dispatch.
    """
    payload = payload or {}
    # Resource readiness is surfaced before the Main Agent reports execution progress.
    # It is advisory: non-data tasks may continue while data-dependent tasks wait.
    resource_preflight = project_data_readiness(project_id)
    conversation_id = str(payload.get("conversation_id") or "").strip() or None
    request_summary = str(payload.get("request_summary") or "Project execution requested by Product Owner")[:2000]
    with connect() as conn:
        _require_project(conn, project_id)
        existing = conn.execute("SELECT * FROM sys_workflow_runs WHERE project_id=? AND status IN ('active','waiting_approval','waiting_review') ORDER BY created_at DESC LIMIT 1", (project_id,)).fetchone()
        if existing:
            workflow_id = existing["id"]
            if existing["status"] == "waiting_review":
                return {"success": True, "resumed": True, "workflow": workflow_snapshot(project_id), "next_action": "review_pending_specialist_result"}
            conn.execute("UPDATE sys_workflow_runs SET status='active',updated_at=?,conversation_id=COALESCE(conversation_id,?) WHERE id=?", (now_iso(), conversation_id, workflow_id))
            _workflow_event(conn, workflow_id, "workflow.resumed", {"source": "user_request"}, "user")
            resumed = True
        else:
            workflow_id = new_id(); stamp = now_iso()
            conn.execute("INSERT INTO sys_workflow_runs(id,project_id,conversation_id,status,current_step,initiated_by,request_summary,state_json,created_at,updated_at) VALUES(?,?,?,'active','project_execution_start','main_agent',?,'{}',?,?)", (workflow_id, project_id, conversation_id, request_summary, stamp, stamp))
            _workflow_event(conn, workflow_id, "workflow.started", {"request_summary": request_summary}, "user")
            _workflow_step(conn, workflow_id, "validate_governance", 10, "running")
            _workflow_step(conn, workflow_id, "project_execution_start", 20, "running")
            resumed = False
    try:
        result = await start_project_execution(project_id)
        first_dispatch = result.get("first_dispatch") or {}
        next_action = str(result.get("next_action") or first_dispatch.get("next_action") or "continue_project_execution")
        if next_action == "review_result":
            status, step = "waiting_review", "specialist_result_review"
        elif first_dispatch.get("advanced") is False and first_dispatch.get("reason"):
            status, step = "active", "awaiting_ready_task_or_assignment"
        elif result.get("success"):
            status, step = "active", "project_execution"
        else:
            status, step = "failed", "project_execution"
        with connect() as conn:
            _workflow_step(conn, workflow_id, "validate_governance", 10, "completed", {"authorised": True})
            _workflow_step(conn, workflow_id, "project_execution_start", 20, "completed", {"already_running": result.get("already_running"), "execution_run_id": (result.get("run") or {}).get("id")})
            _workflow_step(conn, workflow_id, "specialist_dispatch", 30, "completed" if first_dispatch.get("advanced") else "skipped", first_dispatch)
            conn.execute("UPDATE sys_workflow_runs SET execution_run_id=?,status=?,current_step=?,state_json=?,updated_at=?,completed_at=? WHERE id=?",
                         ((result.get("run") or {}).get("id"), status, step, json.dumps({"last_result": result}, ensure_ascii=False, default=str), now_iso(), now_iso() if status in {"completed", "failed"} else None, workflow_id))
            _workflow_event(conn, workflow_id, "workflow.advanced", {"status": status, "next_action": next_action, "first_dispatch": first_dispatch})
        return {"success": bool(result.get("success")), "resumed": resumed, "workflow": workflow_snapshot(project_id), "execution": result, "next_action": next_action, "data_readiness": resource_preflight, "data_readiness_warning": "Project data requirements or resource bindings are incomplete. Data-dependent tasks must wait; non-data tasks may continue." if resource_preflight.get("status") in {"not_assessed", "missing", "partial"} else None}
    except Exception as exc:
        with connect() as conn:
            _workflow_step(conn, workflow_id, "project_execution_start", 20, "failed", error=str(exc))
            conn.execute("UPDATE sys_workflow_runs SET status='failed',current_step='project_execution_start',updated_at=?,state_json=? WHERE id=?", (now_iso(), json.dumps({"error": str(exc)}), workflow_id))
            _workflow_event(conn, workflow_id, "workflow.failed", {"error": str(exc)})
        raise


@router.post("/projects/{project_id}/workflow/pause")
def pause_project_workflow(project_id: str):
    with connect() as conn:
        run = conn.execute("SELECT * FROM sys_workflow_runs WHERE project_id=? AND status IN ('active','waiting_review') ORDER BY created_at DESC LIMIT 1", (project_id,)).fetchone()
        if not run:
            raise HTTPException(404, "No active workflow run exists for this project.")
        conn.execute("UPDATE sys_workflow_runs SET status='paused',updated_at=? WHERE id=?", (now_iso(), run["id"]))
        _workflow_event(conn, run["id"], "workflow.paused", {}, "user")
    return workflow_snapshot(project_id)


@router.get("/projects/{project_id}/execution/overview")
def get_execution_overview(project_id: str):
    return execution_overview(project_id)


@router.post("/projects/{project_id}/execution/start")
async def start_project_execution(project_id: str):
    """Start a project and immediately assign/dispatch its first dependency-ready task.

    Calling this endpoint is an explicit Product Owner instruction to begin execution.
    For a formally approved project, that instruction records the one-time execution
    authorisation; the active P4 Project Prompt remains a mandatory governance check.
    """
    with connect() as conn:
        project = _require_project(conn, project_id)
        lifecycle = conn.execute("SELECT lifecycle_status FROM sys_project_lifecycle WHERE project_id=?", (project_id,)).fetchone()
        if not lifecycle:
            raise HTTPException(409, "Project lifecycle record is missing.")
        lifecycle_status = lifecycle["lifecycle_status"]
        if lifecycle_status == "formal_project_approved":
            stamp = now_iso()
            conn.execute("UPDATE sys_project_lifecycle SET lifecycle_status='execution_authorized',transition_comment='Execution explicitly authorised by Product Owner start command.',updated_at=? WHERE project_id=?", (stamp, project_id))
            conn.execute("INSERT INTO sys_activity_logs(id,project_id,actor_type,action,details_json,created_at) VALUES(?,?, 'user','project.execution_authorized',?,?)", (new_id(), project_id, json.dumps({"source": "explicit_start_command"}), stamp))
        elif lifecycle_status not in {"execution_authorized", "in_progress"}:
            raise HTTPException(403, f"Project lifecycle '{lifecycle_status}' must be formally approved before execution.")
    if not is_project_execution_authorized(project_id):
        raise HTTPException(409, "An active Project Prompt (P4) is required before execution can start.")

    with connect() as conn:
        project = _require_project(conn, project_id)
        active = conn.execute("SELECT * FROM sys_project_execution_runs WHERE project_id=? AND status='active' ORDER BY started_at DESC LIMIT 1", (project_id,)).fetchone()
        if active:
            run = dict(active)
            already_running = True
        else:
            if project["status"] not in {"planning", "active", "on_hold"}:
                raise HTTPException(409, f"Project status '{project['status']}' cannot be started.")
            stamp = now_iso(); run_id = new_id()
            conn.execute("INSERT INTO sys_project_execution_runs(id,project_id,status,started_at,initiated_by,summary) VALUES(?,?, 'active',?,'main_agent','Autonomous project execution started.')", (run_id, project_id, stamp))
            conn.execute("UPDATE sys_projects SET status='active',updated_at=? WHERE id=?", (stamp, project_id))
            conn.execute("UPDATE sys_project_lifecycle SET lifecycle_status='in_progress',transition_comment='Execution started by Main Agent orchestration.',updated_at=? WHERE project_id=? AND lifecycle_status='execution_authorized'", (stamp, project_id))
            conn.execute("INSERT INTO sys_activity_logs(id,project_id,actor_type,action,details_json,created_at) VALUES(?,?, 'main_agent','project.execution_started',?,?)", (new_id(), project_id, json.dumps({"run_id": run_id}), stamp))
            run = dict(conn.execute("SELECT * FROM sys_project_execution_runs WHERE id=?", (run_id,)).fetchone())
            already_running = False

    # The Main Agent performs assignment and dispatch as part of the same start action.
    assignment_result = plan_task_assignments(project_id, AssignmentPlanPayload())
    advance_result = await advance_project_execution(project_id)
    return {
        "success": True, "already_running": already_running, "run": run,
        "assignment": assignment_result, "first_dispatch": advance_result,
        "next_action": advance_result.get("next_action") or "resolve_unassigned_or_blocked_tasks",
    }


@router.post("/projects/{project_id}/execution/plan-assignments")
def plan_task_assignments(project_id: str, payload: AssignmentPlanPayload):
    _require_authorized(project_id)
    registry = _agent_registry()
    specialists = [item for item in registry.list_agents() if item.get("enabled") and item.get("model")]
    with connect() as conn:
        _require_project(conn, project_id)
        tasks = conn.execute("SELECT * FROM sys_tasks WHERE project_id=? AND status IN ('not_started','rework_required') ORDER BY created_at,id", (project_id,)).fetchall()
        assigned: list[dict[str, Any]] = []; unresolved: list[dict[str, Any]] = []
        for task in tasks:
            current = conn.execute("SELECT agent_id FROM sys_task_assignments WHERE task_id=? AND assignment_type='primary' AND unassigned_at IS NULL ORDER BY assigned_at DESC LIMIT 1", (task["id"],)).fetchone()
            if current and not payload.overwrite_existing:
                assigned.append({"task_id": task["id"], "agent_id": current["agent_id"], "status": "kept_existing"}); continue
            required = set(json.loads(task["required_capabilities_json"] or "[]"))
            required_tools = set(json.loads(task["required_tools_json"] or "[]"))
            candidates = []
            for agent in specialists:
                caps = set(agent.get("capabilities") or [])
                tools = set(agent.get("effective_tools") or [])
                if required.issubset(caps) and required_tools.issubset(tools):
                    candidates.append(agent)
            if not candidates and (required or required_tools):
                unresolved.append({"task_id": task["id"], "task_name": task["name"], "required_capabilities": sorted(required), "required_tools": sorted(required_tools), "reason": "No enabled configured Specialist satisfies all declared requirements."}); continue
            if not candidates:
                candidates = specialists
            if not candidates:
                unresolved.append({"task_id": task["id"], "task_name": task["name"], "reason": "No enabled Specialist Agent with a configured model."}); continue
            # Deterministic best-fit: prefer the agent covering the most declared capabilities/tools, then stable ID order.
            chosen = sorted(candidates, key=lambda a: (-len(required.intersection(set(a.get("capabilities") or []))) - len(required_tools.intersection(set(a.get("effective_tools") or []))), a["agent_id"]))[0]
            agent_id = chosen["agent_id"]
            db_agent = conn.execute("SELECT id FROM sys_agents WHERE role=? AND status!='disabled' ORDER BY name LIMIT 1", (agent_id,)).fetchone()
            stamp = now_iso()
            if not db_agent:
                # Custom Agent definitions live in the Agent Registry; mirror a minimal identity row
                # so existing task-assignment foreign keys and audit records remain relationally valid.
                try:
                    db_agent_id = new_id()
                    conn.execute("INSERT INTO sys_agents(id,name,role,description,system_prompt,status,permissions_json,is_builtin,created_at,updated_at) VALUES(?,?,?,?,?,'available','[]',0,?,?)", (db_agent_id, str(chosen.get("display_name") or agent_id), agent_id, str(chosen.get("description") or "Custom Specialist Agent"), "", stamp, stamp))
                    db_agent = {"id": db_agent_id}
                except Exception as exc:
                    unresolved.append({"task_id": task["id"], "task_name": task["name"], "agent_id": agent_id, "reason": f"Could not register Specialist identity for task assignment: {exc}"}); continue
            if current:
                conn.execute("UPDATE sys_task_assignments SET unassigned_at=? WHERE task_id=? AND assignment_type='primary' AND unassigned_at IS NULL", (stamp, task["id"]))
            conn.execute("INSERT INTO sys_task_assignments(id,task_id,agent_id,assignment_type,assigned_at) VALUES(?,?,?,'primary',?)", (new_id(), task["id"], db_agent["id"], stamp))
            conn.execute("UPDATE sys_agents SET status='assigned',updated_at=? WHERE id=? AND status='available'", (stamp, db_agent["id"]))
            conn.execute("INSERT INTO sys_activity_logs(id,project_id,task_id,agent_id,actor_type,action,details_json,created_at) VALUES(?,?,?,?,'main_agent','task.auto_assigned',?,?)", (new_id(), project_id, task["id"], db_agent["id"], json.dumps({"runtime_agent_id": agent_id, "capabilities": sorted(required), "tools": sorted(required_tools)}), stamp))
            assigned.append({"task_id": task["id"], "agent_id": agent_id, "agent_name": chosen.get("display_name"), "status": "assigned"})
    return {"project_id": project_id, "assigned": assigned, "unresolved": unresolved}


@router.get("/projects/{project_id}/execution/ready-tasks")
def get_ready_tasks(project_id: str):
    _require_authorized(project_id)
    with connect() as conn:
        _require_project(conn, project_id)
        tasks = _ready_tasks(conn, project_id)
    return {"project_id": project_id, "ready_tasks": tasks, "count": len(tasks)}


@router.post("/tasks/{task_id}/execute")
async def execute_project_task(task_id: str):
    with connect() as conn:
        task = conn.execute("SELECT * FROM sys_tasks WHERE id=?", (task_id,)).fetchone()
        if not task:
            raise HTTPException(404, "Task not found")
        project_id = task["project_id"]
        _require_authorized(project_id)
        active_run = conn.execute("SELECT 1 FROM sys_project_execution_runs WHERE project_id=? AND status='active' LIMIT 1", (project_id,)).fetchone()
        if not active_run:
            raise HTTPException(409, "Start the project execution run before dispatching tasks.")
        assignment = conn.execute("SELECT a.agent_id,ag.role AS runtime_agent_id,ag.name AS agent_name FROM sys_task_assignments a JOIN sys_agents ag ON ag.id=a.agent_id WHERE a.task_id=? AND a.assignment_type='primary' AND a.unassigned_at IS NULL ORDER BY a.assigned_at DESC LIMIT 1", (task_id,)).fetchone()
        incomplete = conn.execute("SELECT COUNT(*) FROM sys_task_dependencies d JOIN sys_tasks dep ON dep.id=d.depends_on_task_id WHERE d.task_id=? AND dep.status!='completed'", (task_id,)).fetchone()[0]
        if incomplete:
            raise HTTPException(409, "Task has incomplete dependencies.")
        if task["status"] not in {"not_started", "rework_required"}:
            raise HTTPException(409, f"Task status '{task['status']}' is not executable.")
        attempt = int(task["retry_count"]) + 1
        if attempt > 3:
            raise HTTPException(409, "Task retry limit reached. Main Agent must replan or request user intervention.")
        if not assignment:
            raise HTTPException(409, "Task has no active primary Specialist assignment.")
        agent_db_id = assignment["agent_id"]
        runtime_agent_id = assignment["runtime_agent_id"]
        agent_row = conn.execute("SELECT name FROM sys_agents WHERE id=? AND status!='disabled'", (agent_db_id,)).fetchone()
        if not agent_row:
            raise HTTPException(409, "Assigned Specialist is missing or disabled in the project database.")
        stamp = now_iso(); execution_id = new_id()
        conn.execute("INSERT INTO sys_task_executions(id,task_id,agent_id,attempt_number,execution_status,started_at) VALUES(?,?,?,?,'running',?)", (execution_id, task_id, agent_db_id, attempt, stamp))
        conn.execute("UPDATE sys_tasks SET status='in_progress',actual_start=COALESCE(actual_start,?),retry_count=?,updated_at=? WHERE id=?", (stamp, attempt-1, stamp, task_id))
        conn.execute("UPDATE sys_agents SET status='working',updated_at=? WHERE id=?", (stamp, agent_db_id))
        conn.execute("INSERT INTO sys_activity_logs(id,project_id,task_id,agent_id,actor_type,action,details_json,created_at) VALUES(?,?,?,?,'main_agent','task.execution_started',?,?)", (new_id(), project_id, task_id, agent_db_id, json.dumps({"execution_id": execution_id, "attempt": attempt, "runtime_agent_id": runtime_agent_id}), stamp))
        task_snapshot = dict(task)
        resource_rows = conn.execute('''SELECT b.resource_id,b.resource_version_id,b.selection_json,b.access_status,
            r.resource_name,r.resource_type,r.source_location,r.file_format,r.schema_json,r.row_count,r.access_status AS resource_access_status,r.inspection_status
            FROM sys_task_resource_bindings b JOIN sys_resources r ON r.resource_id=b.resource_id
            WHERE b.task_id=? ORDER BY r.resource_name''', (task_id,)).fetchall()
        task_resources = []
        for resource_row in resource_rows:
            item = dict(resource_row)
            item["selection"] = json.loads(item.pop("selection_json") or "{}")
            item["schema"] = json.loads(item.pop("schema_json") or "[]")
            item["usable"] = item["access_status"] == "granted" and item["resource_access_status"] == "available" and item["inspection_status"] == "inspected"
            task_resources.append(item)
    registry = _agent_registry()
    runtime = AgentRuntime(os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1"), os.getenv("OLLAMA_MODEL", "qwen3:1.7b"))
    dispatcher = AgentDispatcher(registry, runtime, AgentResultManager())
    agent = registry.get(runtime_agent_id)
    if not agent or not agent.enabled or not agent.model:
        result = {"success": False, "error": "Assigned Specialist is unavailable, disabled, or has no configured model."}
    else:
        context = "PROJECT TASK CONTEXT\n" + json.dumps({"project_id": project_id, "task": task_snapshot, "completion_criteria": task_snapshot.get("completion_criteria", ""), "resources": task_resources, "resource_policy": "Use only resources marked usable. Apply the active Project Prompt data window and processing policy. The selection object contains task-specific filters; do not invent or widen filters."}, ensure_ascii=False, default=str)
        result = await dispatcher.dispatch(agent_id=runtime_agent_id, task=task_snapshot["name"] + "\n\n" + task_snapshot["description"] + "\n\nCompletion criteria: " + task_snapshot["completion_criteria"], context=context, project_id=project_id, task_id=task_id, execution_scope="project")
    stamp = now_iso(); success = bool(result.get("success")); result_text = str(result.get("content") or "")
    with connect() as conn:
        execution_status = "succeeded" if success else "failed"
        conn.execute("UPDATE sys_task_executions SET execution_status=?,completed_at=?,error_message=?,result_summary=? WHERE id=?", (execution_status, stamp, str(result.get("error") or ""), result_text[:4000], execution_id))
        conn.execute("UPDATE sys_agents SET status='available',updated_at=? WHERE id=? AND status!='disabled'", (stamp, agent_db_id))
        if success:
            conn.execute("UPDATE sys_tasks SET status='under_review',output_summary=?,updated_at=? WHERE id=?", (result_text[:4000], stamp, task_id))
        else:
            next_status = "blocked" if attempt >= 3 else "rework_required"
            conn.execute("UPDATE sys_tasks SET status=?,retry_count=?,updated_at=? WHERE id=?", (next_status, min(attempt, 2), stamp, task_id))
        conn.execute("INSERT INTO sys_task_execution_results(id,execution_id,task_id,project_id,agent_id,dispatch_id,result_text,result_json,created_at) VALUES(?,?,?,?,?,?,?,?,?)", (new_id(), execution_id, task_id, project_id, agent_db_id, str(result.get("dispatch_id") or ""), result_text, json.dumps(result, ensure_ascii=False, default=str), stamp))
        conn.execute("INSERT INTO sys_activity_logs(id,project_id,task_id,agent_id,actor_type,action,details_json,created_at) VALUES(?,?,?,?,'main_agent',?,?,?)", (new_id(), project_id, task_id, agent_db_id, "task.execution_succeeded" if success else "task.execution_failed", json.dumps({"execution_id": execution_id, "error": result.get("error")}), stamp))
    return {"success": success, "execution_id": execution_id, "task_id": task_id, "project_id": project_id, "agent_id": runtime_agent_id, "attempt": attempt, "task_status": "under_review" if success else "rework_required", "result": result}


@router.post("/projects/{project_id}/execution/advance")
async def advance_project_execution(project_id: str):
    """Run one dependency-ready assigned task; stop at the result-review boundary."""
    _require_authorized(project_id)
    with connect() as conn:
        _require_project(conn, project_id)
        active = conn.execute("SELECT 1 FROM sys_project_execution_runs WHERE project_id=? AND status='active' LIMIT 1", (project_id,)).fetchone()
        if not active:
            raise HTTPException(409, "Start the project execution run before advancing it.")
        ready = _ready_tasks(conn, project_id)
    assigned = next((item for item in ready if item.get("assigned_agent_id")), None)
    if not assigned:
        return {"success": False, "advanced": False, "reason": "No dependency-ready task with an active primary Specialist assignment is available.", "ready_task_count": len(ready)}
    result = await execute_project_task(assigned["id"])
    return {"success": bool(result.get("success")), "advanced": True, "task_id": assigned["id"], "execution": result, "next_action": "review_result" if result.get("success") else "resolve_execution_failure"}


@router.post("/tasks/{task_id}/review")
def review_task_result(task_id: str, payload: ReviewPayload):
    with connect() as conn:
        task = conn.execute("SELECT * FROM sys_tasks WHERE id=?", (task_id,)).fetchone()
        if not task:
            raise HTTPException(404, "Task not found")
        if task["status"] != "under_review":
            raise HTTPException(409, "Only tasks under review can be reviewed.")
        result = conn.execute("SELECT * FROM sys_task_execution_results WHERE task_id=? AND review_status='pending' ORDER BY created_at DESC LIMIT 1", (task_id,)).fetchone()
        if not result:
            raise HTTPException(409, "No pending Specialist result exists for this task.")
        stamp = now_iso()
        if payload.decision == "accept":
            if not task["completion_criteria"].strip():
                raise HTTPException(409, "Task completion criteria must be defined before acceptance.")
            new_status, review_status = "completed", "accepted"
            conn.execute("UPDATE sys_tasks SET status='completed',actual_completion=?,output_summary=?,updated_at=? WHERE id=?", (stamp, result["result_text"][:4000], stamp, task_id))
        elif payload.decision == "revise":
            review_status = "revision_requested"
            if int(task["retry_count"]) >= 2:
                new_status = "blocked"
                conn.execute("UPDATE sys_tasks SET status='blocked',updated_at=? WHERE id=?", (stamp, task_id))
            else:
                new_status = "rework_required"
                conn.execute("UPDATE sys_tasks SET status='rework_required',retry_count=retry_count+1,updated_at=? WHERE id=?", (stamp, task_id))
        else:
            new_status, review_status = "cancelled", "rejected"
            conn.execute("UPDATE sys_tasks SET status='cancelled',updated_at=? WHERE id=?", (stamp, task_id))
        conn.execute("UPDATE sys_task_execution_results SET review_status=?,review_comment=?,reviewed_at=? WHERE id=?", (review_status, payload.comment, stamp, result["id"]))
        conn.execute("INSERT INTO sys_activity_logs(id,project_id,task_id,agent_id,actor_type,action,details_json,created_at) VALUES(?,?,?,?,'user',?,?,?)", (new_id(), task["project_id"], task_id, result["agent_id"], "task.result_" + payload.decision, json.dumps({"result_id": result["id"], "comment": payload.comment}), stamp))
        # Close an execution run automatically when all tasks are terminal and none are blocked/reviewing.
        remaining = conn.execute("SELECT COUNT(*) FROM sys_tasks WHERE project_id=? AND status NOT IN ('completed','cancelled')", (task["project_id"],)).fetchone()[0]
        if remaining == 0:
            conn.execute("UPDATE sys_project_execution_runs SET status='completed',completed_at=?,summary='All project tasks reached a terminal state.' WHERE project_id=? AND status='active'", (stamp, task["project_id"]))
            conn.execute("UPDATE sys_workflow_runs SET status='completed',current_step='delivery_check',completed_at=?,updated_at=? WHERE project_id=? AND status IN ('active','waiting_review')", (stamp, stamp, task["project_id"]))
        else:
            conn.execute("UPDATE sys_workflow_runs SET status='active',current_step='project_execution',updated_at=? WHERE project_id=? AND status='waiting_review'", (stamp, task["project_id"]))
        wf = conn.execute("SELECT id FROM sys_workflow_runs WHERE project_id=? AND status IN ('active','completed') ORDER BY created_at DESC LIMIT 1", (task["project_id"],)).fetchone()
        if wf:
            _workflow_event(conn, wf["id"], "specialist.result_reviewed", {"task_id": task_id, "decision": payload.decision, "task_status": new_status}, "main_agent")
    return {"success": True, "task_id": task_id, "task_status": new_status, "review_status": review_status}
