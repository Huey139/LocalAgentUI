from __future__ import annotations

import json
import os
import re
import sqlite3
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from .database import connect, new_id, now_iso
from .project_prompts import (initialise_project_prompt, get_project_prompt, update_project_prompt, activate_project_prompt, list_project_prompt_versions, read_project_prompt_version, rollback_project_prompt)
from .governance.approval_manager import ApprovalManager, ProjectLifecycle
from .agents.agent_registry import AgentRegistry

router = APIRouter(prefix="/api/v1", tags=["Project Management"])

PROJECT_STATUSES = {"planning", "active", "on_hold", "completed", "closed", "cancelled"}
TASK_STATUSES = {"not_started", "in_progress", "blocked", "under_review", "rework_required", "completed", "cancelled"}
AGENT_STATUSES = {"available", "assigned", "working", "waiting", "reviewing", "error", "disabled"}
PRIORITIES = {"low", "medium", "high", "critical"}

class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    objective: str = ""
    priority: str = "medium"
    baseline_due_date: str | None = None
    current_due_date: str | None = None

class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    objective: str | None = None
    status: str | None = None
    priority: str | None = None
    baseline_due_date: str | None = None
    current_due_date: str | None = None
    forecast_due_date: str | None = None

class TaskCreate(BaseModel):
    project_id: str
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    parent_task_id: str | None = None
    priority: str = "medium"
    planned_start: str | None = None
    planned_due: str | None = None
    estimated_duration_minutes: int | None = Field(default=None, ge=0)
    completion_criteria: str = ""
    deliverables: list[str] = Field(default_factory=list, max_length=30)
    required_capabilities: list[str] = Field(default_factory=list, max_length=30)
    required_tools: list[str] = Field(default_factory=list, max_length=30)
    qa_required: bool = True

class TaskUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    parent_task_id: str | None = None
    status: str | None = None
    priority: str | None = None
    planned_start: str | None = None
    planned_due: str | None = None
    forecast_due: str | None = None
    estimated_duration_minutes: int | None = Field(default=None, ge=0)
    completion_criteria: str | None = None
    deliverables: list[str] | None = Field(default=None, max_length=30)
    required_capabilities: list[str] | None = Field(default=None, max_length=30)
    required_tools: list[str] | None = Field(default=None, max_length=30)
    output_summary: str | None = None
    change_reason: str | None = Field(default=None, max_length=1200)

class TaskQualityReviewPayload(BaseModel):
    decision: str = Field(pattern="^(pass|fail|blocked)$")
    test_level: str = Field(default="task", pattern="^(task|integration|system|regression|delivery)$")
    reviewer_agent_id: str = Field(min_length=1)
    summary: str = Field(min_length=1, max_length=4000)
    findings: list[str] = Field(default_factory=list, max_length=100)
    evidence: list[str] = Field(default_factory=list, max_length=100)


class ProjectQualityReviewPayload(BaseModel):
    decision: str = Field(pattern="^(pass|fail|blocked)$")
    test_level: str = Field(pattern="^(integration|system|regression|delivery)$")
    reviewer_agent_id: str = Field(min_length=1)
    summary: str = Field(min_length=1, max_length=4000)
    findings: list[str] = Field(default_factory=list, max_length=100)
    evidence: list[str] = Field(default_factory=list, max_length=100)


class AgentUpdate(BaseModel):
    status: str | None = None
    description: str | None = None
    system_prompt: str | None = None
    permissions: list[str] | None = None

class AssignmentCreate(BaseModel):
    agent_id: str | None = None
    team_member_id: str | None = None
    assignment_type: str = "primary"

class DependencyCreate(BaseModel):
    depends_on_task_id: str

class PlanVersionCreate(BaseModel):
    change_summary: str = Field(default="Rolling plan snapshot", max_length=1200)
    status: str = Field(default="draft", pattern="^(draft|pending_approval)$")

class TeamCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    team_lead_agent_id: str | None = None
    source_team_plan_id: str | None = None

class TeamMemberCreate(BaseModel):
    agent_id: str
    role: str = Field(default="specialist", max_length=100)
    responsibilities: str = Field(default="", max_length=2000)
    selection_rationale: str = Field(default="", max_length=2000)

class ProjectPromptUpdate(BaseModel):
    content: str = Field(min_length=1, max_length=80000)
    change_summary: str = Field(default="Project prompt updated by Product Owner.", max_length=1200)

class ProjectKnowledgeCreate(BaseModel):
    knowledge_type: str = Field(default="technical", pattern="^(business|technical|data|decision|process|other)$")
    title: str = Field(min_length=1, max_length=240)
    content: str = Field(min_length=1, max_length=12000)
    source_chat_id: str | None = None
    source_message_id: str | None = None
    status: str = Field(default="active", pattern="^(proposed|active)$")

class ProjectKnowledgeUpdate(BaseModel):
    knowledge_type: str | None = Field(default=None, pattern="^(business|technical|data|decision|process|other)$")
    title: str | None = Field(default=None, min_length=1, max_length=240)
    content: str | None = Field(default=None, min_length=1, max_length=12000)
    status: str | None = Field(default=None, pattern="^(proposed|active|superseded|archived)$")


def _dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row else None


def _log(conn: sqlite3.Connection, action: str, project_id: str | None = None, task_id: str | None = None, agent_id: str | None = None, details: dict[str, Any] | None = None) -> None:
    conn.execute(
        "INSERT INTO sys_activity_logs(id,project_id,task_id,agent_id,actor_type,action,details_json,created_at) VALUES(?,?,?,?,?,?,?,?)",
        (new_id(), project_id, task_id, agent_id, "user", action, json.dumps(details or {}, ensure_ascii=False), now_iso()),
    )


def _check_priority(value: str) -> None:
    if value not in PRIORITIES:
        raise HTTPException(400, "priority 必须是 low、medium、high 或 critical")



@router.post("/projects/{project_id}/prompt/initialize")
def create_project_prompt_baseline(project_id: str):
    with connect() as conn:
        row = conn.execute("SELECT * FROM sys_projects WHERE id=?", (project_id,)).fetchone()
        if not row:
            raise HTTPException(404, "项目不存在")
    return initialise_project_prompt(project_id, dict(row), {})


@router.get("/projects/{project_id}/prompt")
def read_project_prompt(project_id: str):
    with connect() as conn:
        if not conn.execute("SELECT 1 FROM sys_projects WHERE id=?", (project_id,)).fetchone():
            raise HTTPException(404, "项目不存在")
    result = get_project_prompt(project_id)
    if result.get("status") == "missing":
        raise HTTPException(404, "项目 Prompt 尚未初始化")
    return result


@router.patch("/projects/{project_id}/prompt")
def edit_project_prompt(project_id: str, payload: ProjectPromptUpdate):
    with connect() as conn:
        if not conn.execute("SELECT 1 FROM sys_projects WHERE id=?", (project_id,)).fetchone():
            raise HTTPException(404, "项目不存在")
    try:
        return update_project_prompt(project_id, payload.content, payload.change_summary)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/projects/{project_id}/prompt/versions")
def get_project_prompt_versions(project_id: str):
    with connect() as conn:
        if not conn.execute("SELECT 1 FROM sys_projects WHERE id=?", (project_id,)).fetchone():
            raise HTTPException(404, "项目不存在")
    return list_project_prompt_versions(project_id)


@router.get("/projects/{project_id}/prompt/versions/{version}")
def get_project_prompt_version(project_id: str, version: int):
    try:
        return {"project_id": project_id, "version": version, "content": read_project_prompt_version(project_id, version)}
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/projects/{project_id}/prompt/rollback/{version}")
def create_prompt_rollback_candidate(project_id: str, version: int):
    try:
        return rollback_project_prompt(project_id, version)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get("/projects/{project_id}/knowledge")
def list_project_knowledge(project_id: str, status: str = "active"):
    with connect() as conn:
        if not conn.execute("SELECT 1 FROM sys_projects WHERE id=?", (project_id,)).fetchone():
            raise HTTPException(404, "项目不存在")
        if status == "all":
            rows = conn.execute("SELECT * FROM sys_project_knowledge WHERE project_id=? ORDER BY updated_at DESC", (project_id,)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM sys_project_knowledge WHERE project_id=? AND status=? ORDER BY updated_at DESC", (project_id, status)).fetchall()
    return [dict(row) for row in rows]


@router.post("/projects/{project_id}/knowledge")
def create_project_knowledge(project_id: str, payload: ProjectKnowledgeCreate):
    with connect() as conn:
        if not conn.execute("SELECT 1 FROM sys_projects WHERE id=?", (project_id,)).fetchone():
            raise HTTPException(404, "项目不存在")
        if payload.source_chat_id and not conn.execute("SELECT 1 FROM sys_chats WHERE id=? AND project_id=?", (payload.source_chat_id, project_id)).fetchone():
            raise HTTPException(400, "来源 Chat 不属于当前 Project")
        stamp = now_iso(); item_id = new_id()
        conn.execute("INSERT INTO sys_project_knowledge(id,project_id,knowledge_type,title,content,source_chat_id,source_message_id,status,created_by,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)", (item_id, project_id, payload.knowledge_type, payload.title.strip(), payload.content.strip(), payload.source_chat_id, payload.source_message_id, payload.status, "user", stamp, stamp))
        _log(conn, "project.knowledge.created", project_id, details={"knowledge_id": item_id, "knowledge_type": payload.knowledge_type})
        return dict(conn.execute("SELECT * FROM sys_project_knowledge WHERE id=?", (item_id,)).fetchone())


@router.patch("/projects/{project_id}/knowledge/{knowledge_id}")
def update_project_knowledge(project_id: str, knowledge_id: str, payload: ProjectKnowledgeUpdate):
    updates = payload.model_dump(exclude_unset=True)
    if not updates:
        raise HTTPException(400, "没有可更新的字段")
    with connect() as conn:
        row = conn.execute("SELECT * FROM sys_project_knowledge WHERE id=? AND project_id=?", (knowledge_id, project_id)).fetchone()
        if not row:
            raise HTTPException(404, "Project Knowledge 不存在")
        updates["updated_at"] = now_iso()
        assignments = ",".join(f"{key}=?" for key in updates)
        conn.execute(f"UPDATE sys_project_knowledge SET {assignments} WHERE id=? AND project_id=?", (*updates.values(), knowledge_id, project_id))
        return dict(conn.execute("SELECT * FROM sys_project_knowledge WHERE id=?", (knowledge_id,)).fetchone())


@router.delete("/projects/{project_id}/knowledge/{knowledge_id}")
def archive_project_knowledge(project_id: str, knowledge_id: str):
    with connect() as conn:
        cur = conn.execute("UPDATE sys_project_knowledge SET status='archived',updated_at=? WHERE id=? AND project_id=?", (now_iso(), knowledge_id, project_id))
        if not cur.rowcount:
            raise HTTPException(404, "Project Knowledge 不存在")
    return {"success": True, "knowledge_id": knowledge_id, "status": "archived"}


@router.post("/projects/{project_id}/prompt/activate")
def approve_project_prompt(project_id: str):
    """Activate the current candidate Project Prompt version."""
    with connect() as conn:
        if not conn.execute("SELECT 1 FROM sys_projects WHERE id=?", (project_id,)).fetchone():
            raise HTTPException(404, "项目不存在")
    try:
        return activate_project_prompt(project_id)
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/projects/{project_id}/prompt/versions/{version}/activate")
def activate_specific_project_prompt_version(project_id: str, version: int):
    """Set a selected immutable version as the sole active P4 version."""
    with connect() as conn:
        if not conn.execute("SELECT 1 FROM sys_projects WHERE id=?", (project_id,)).fetchone():
            raise HTTPException(404, "项目不存在")
    try:
        return activate_project_prompt(project_id, version=version)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


def is_project_execution_authorized(project_id: str) -> bool:
    with connect() as conn:
        row = conn.execute(
            "SELECT lifecycle_status FROM sys_project_lifecycle WHERE project_id=?",
            (project_id,),
        ).fetchone()
    if not row or row["lifecycle_status"] not in {
        ProjectLifecycle.EXECUTION_AUTHORIZED.value,
        ProjectLifecycle.IN_PROGRESS.value,
    }:
        return False
    try:
        prompt = get_project_prompt(project_id)
    except (OSError, ValueError):
        return False
    return bool(prompt.get("active_version"))


@router.get("/database/status")
def database_status():
    with connect() as conn:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        agent_count = conn.execute("SELECT COUNT(*) FROM sys_agents").fetchone()[0]
        project_count = conn.execute("SELECT COUNT(*) FROM sys_projects").fetchone()[0]
        task_count = conn.execute("SELECT COUNT(*) FROM sys_tasks").fetchone()[0]
        schema_version = conn.execute("SELECT COALESCE(MAX(version),0) FROM sys_schema_migrations").fetchone()[0]
    return {"database": "sqlite", "status": "ready", "schema_version": schema_version, "tables": tables, "table_count": len(tables), "agents": agent_count, "projects": project_count, "tasks": task_count}

@router.post("/projects/{project_id}/authorize-execution")
def authorize_project_execution(project_id: str):
    """Product Owner explicitly authorises execution after formal project approval."""
    with connect() as conn:
        lifecycle = conn.execute("SELECT * FROM sys_project_lifecycle WHERE project_id=?", (project_id,)).fetchone()
        if not lifecycle:
            raise HTTPException(404, "项目生命周期记录不存在")
        try:
            ApprovalManager.validate_transition(lifecycle["lifecycle_status"], ProjectLifecycle.EXECUTION_AUTHORIZED)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        stamp = now_iso()
        conn.execute("UPDATE sys_project_lifecycle SET lifecycle_status=?,transition_comment=?,updated_at=? WHERE project_id=?", (ProjectLifecycle.EXECUTION_AUTHORIZED.value, "Execution explicitly authorised by Product Owner.", stamp, project_id))
        _log(conn, "project.execution_authorized", project_id, details={"lifecycle_status": ProjectLifecycle.EXECUTION_AUTHORIZED.value})
        return {"project_id": project_id, "lifecycle_status": ProjectLifecycle.EXECUTION_AUTHORIZED.value, "execution_authorized": True}


@router.post("/projects/{project_id}/submit-for-acceptance")
def submit_project_for_acceptance(project_id: str):
    with connect() as conn:
        lifecycle = conn.execute("SELECT * FROM sys_project_lifecycle WHERE project_id=?", (project_id,)).fetchone()
        if not lifecycle:
            raise HTTPException(404, "项目生命周期记录不存在")
        incomplete = conn.execute("SELECT COUNT(*) FROM sys_tasks WHERE project_id=? AND status NOT IN ('completed','cancelled')", (project_id,)).fetchone()[0]
        pending_deliverables = conn.execute("SELECT COUNT(*) FROM sys_deliverables WHERE project_id=? AND status!='accepted'", (project_id,)).fetchone()[0]
        if incomplete:
            raise HTTPException(409, "仍有未完成任务，不能提交最终验收")
        if pending_deliverables:
            raise HTTPException(409, "仍有未验收的交付物，不能提交最终验收")
        try:
            ApprovalManager.validate_transition(lifecycle["lifecycle_status"], ProjectLifecycle.PENDING_ACCEPTANCE)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        stamp = now_iso()
        conn.execute("UPDATE sys_project_lifecycle SET lifecycle_status=?,updated_at=? WHERE project_id=?", (ProjectLifecycle.PENDING_ACCEPTANCE.value, stamp, project_id))
        conn.execute("UPDATE sys_projects SET status='completed',completed_at=?,updated_at=? WHERE id=?", (stamp, stamp, project_id))
        _log(conn, "project.pending_acceptance", project_id)
        return {"project_id": project_id, "lifecycle_status": ProjectLifecycle.PENDING_ACCEPTANCE.value, "accepted": False}


@router.post("/projects/{project_id}/accept")
def accept_project(project_id: str):
    """Final project acceptance is reserved for the Product Owner."""
    with connect() as conn:
        lifecycle = conn.execute("SELECT * FROM sys_project_lifecycle WHERE project_id=?", (project_id,)).fetchone()
        if not lifecycle:
            raise HTTPException(404, "项目生命周期记录不存在")
        try:
            ApprovalManager.validate_transition(lifecycle["lifecycle_status"], ProjectLifecycle.ACCEPTED)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        stamp = now_iso()
        conn.execute("UPDATE sys_project_lifecycle SET lifecycle_status=?,transition_comment='Final acceptance confirmed by Product Owner.',updated_at=? WHERE project_id=?", (ProjectLifecycle.ACCEPTED.value, stamp, project_id))
        conn.execute("UPDATE sys_projects SET status='closed',closed_at=?,updated_at=? WHERE id=?", (stamp, stamp, project_id))
        _log(conn, "project.accepted", project_id)
        return {"project_id": project_id, "lifecycle_status": ProjectLifecycle.ACCEPTED.value, "accepted": True}


@router.get("/projects")
def list_projects(status: str | None = None):
    with connect() as conn:
        where = "WHERE p.status=?" if status else ""
        if status and status not in PROJECT_STATUSES:
            raise HTTPException(400, "无效的项目状态")
        sql = f"""SELECT p.*,
            (SELECT COUNT(*) FROM sys_tasks t WHERE t.project_id=p.id) AS task_count,
            (SELECT COUNT(*) FROM sys_tasks t WHERE t.project_id=p.id AND t.status='completed') AS completed_task_count,
            (SELECT COUNT(*) FROM sys_chats c WHERE c.project_id=p.id) AS chat_count,
            (SELECT COUNT(*) FROM (SELECT tm.agent_id FROM sys_team_members tm JOIN sys_teams team ON team.id=tm.team_id WHERE team.project_id=p.id AND tm.status='active' UNION SELECT x.agent_id FROM sys_task_assignments x JOIN sys_tasks t ON t.id=x.task_id WHERE t.project_id=p.id AND x.assignment_type='primary' AND x.unassigned_at IS NULL)) AS team_count,
            (SELECT lifecycle_status FROM sys_project_lifecycle l WHERE l.project_id=p.id ORDER BY l.updated_at DESC LIMIT 1) AS lifecycle_status,
            (SELECT id FROM sys_project_execution_runs r WHERE r.project_id=p.id AND r.status='active' ORDER BY r.started_at DESC LIMIT 1) AS active_execution_run,
            (SELECT COUNT(*) FROM sys_tasks t WHERE t.project_id=p.id AND t.status='blocked') AS blocked_task_count,
            (SELECT COUNT(*) FROM sys_task_executions e JOIN sys_tasks t ON t.id=e.task_id WHERE t.project_id=p.id AND e.execution_status='failed') AS failed_execution_count
            FROM sys_projects p {where} ORDER BY p.updated_at DESC"""
        rows = conn.execute(sql, (status,) if status else ()).fetchall()
    return [dict(r) for r in rows]

@router.get("/projects/{project_id}/chats")
def list_project_chats(project_id: str):
    """Return project-owned Chats without loading their full message histories."""
    with connect() as conn:
        project = conn.execute("SELECT id FROM sys_projects WHERE id=?", (project_id,)).fetchone()
        if not project:
            raise HTTPException(404, "项目不存在")
        rows = conn.execute(
            """SELECT c.id,c.title,c.category,c.project_id,c.project_name,c.metadata_json,c.created_at,c.updated_at,
                      COUNT(m.id) AS message_count
               FROM sys_chats c LEFT JOIN sys_chat_messages m ON m.chat_id=c.id
               WHERE c.project_id=? GROUP BY c.id
               ORDER BY c.updated_at DESC,c.created_at DESC""",
            (project_id,),
        ).fetchall()
        state = conn.execute("SELECT last_opened_chat_id FROM sys_project_workspace_state WHERE project_id=?", (project_id,)).fetchone()
    chats = []
    for row in rows:
        item = dict(row)
        metadata = json.loads(item.pop("metadata_json", "{}") or "{}")
        item["is_pinned"] = bool(metadata.get("is_pinned", False))
        chats.append(item)
    chats.sort(key=lambda item: item["updated_at"] or "", reverse=True)
    chats.sort(key=lambda item: not item["is_pinned"])
    return {"project_id": project_id, "last_opened_chat_id": state["last_opened_chat_id"] if state else None, "chats": chats}


@router.get("/projects/{project_id}/chats/{chat_id}")
def get_project_chat(project_id: str, chat_id: str):
    """Load one Project Chat and its messages without scanning every Chat in the database."""
    with connect() as conn:
        chat_row = conn.execute(
            "SELECT * FROM sys_chats WHERE id=? AND project_id=?",
            (chat_id, project_id),
        ).fetchone()
        if not chat_row:
            raise HTTPException(404, "项目对话不存在")
        message_rows = conn.execute(
            "SELECT * FROM sys_chat_messages WHERE chat_id=? ORDER BY sequence ASC",
            (chat_id,),
        ).fetchall()

    metadata = json.loads(chat_row["metadata_json"] or "{}")
    chat = {
        **(metadata if isinstance(metadata, dict) else {}),
        "id": str(chat_row["id"]),
        "title": str(chat_row["title"]),
        "category": str(chat_row["category"]),
        "project_id": chat_row["project_id"],
        "project_name": chat_row["project_name"],
        "created_at": str(chat_row["created_at"]),
        "updated_at": str(chat_row["updated_at"]),
        "messages": [],
    }
    for row in message_rows:
        message_metadata = json.loads(row["metadata_json"] or "{}")
        message = {
            **(message_metadata if isinstance(message_metadata, dict) else {}),
            "id": str(row["id"]),
            "sequence": int(row["sequence"]),
            "role": str(row["role"]),
            "content": str(row["content"] or ""),
            "created_at": str(row["created_at"]),
        }
        if row["tool_calls_json"]:
            message["tool_calls"] = json.loads(row["tool_calls_json"])
        if row["tool_call_id"]:
            message["tool_call_id"] = str(row["tool_call_id"])
        if row["name"]:
            message["name"] = str(row["name"])
        chat["messages"].append(message)
    return chat


class ProjectLastChatUpdate(BaseModel):
    chat_id: str | None = None


@router.patch("/projects/{project_id}/last-opened-chat")
def update_project_last_opened_chat(project_id: str, payload: ProjectLastChatUpdate):
    with connect() as conn:
        if not conn.execute("SELECT 1 FROM sys_projects WHERE id=?", (project_id,)).fetchone():
            raise HTTPException(404, "项目不存在")
        if payload.chat_id and not conn.execute(
            "SELECT 1 FROM sys_chats WHERE id=? AND project_id=?", (payload.chat_id, project_id)
        ).fetchone():
            raise HTTPException(400, "Chat 不属于当前 Project")
        conn.execute("""INSERT INTO sys_project_workspace_state(project_id,last_opened_chat_id,updated_at)
            VALUES(?,?,?) ON CONFLICT(project_id) DO UPDATE SET
            last_opened_chat_id=excluded.last_opened_chat_id,updated_at=excluded.updated_at""",
            (project_id, payload.chat_id, now_iso()))
    return {"project_id": project_id, "last_opened_chat_id": payload.chat_id}


@router.post("/projects", status_code=201)
def create_project(payload: ProjectCreate):
    _check_priority(payload.priority)
    project_id, stamp = new_id(), now_iso()
    with connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,description,objective,priority,baseline_due_date,current_due_date,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)", (project_id,payload.name.strip(),payload.description,payload.objective,payload.priority,payload.baseline_due_date,payload.current_due_date or payload.baseline_due_date,stamp,stamp))
        # Direct project creation is treated as explicit formal creation by the user,
        # but it does not grant execution permission.
        conn.execute("INSERT INTO sys_project_lifecycle(id,proposal_id,project_id,lifecycle_status,transition_comment,created_at,updated_at) VALUES(?,NULL,?,'formal_project_approved','Project created directly by Product Owner.',?,?)", (new_id(), project_id, stamp, stamp))
        _log(conn, "project.created", project_id, details={"name": payload.name, "lifecycle_status": "formal_project_approved"})
        row = conn.execute("SELECT * FROM sys_projects WHERE id=?", (project_id,)).fetchone()
        project_result = dict(row)
    try:
        prompt_result = initialise_project_prompt(project_id, project_result, {})
        project_result["project_prompt"] = {
            "status": prompt_result.get("status"),
            "version": prompt_result.get("version"),
        }
    except Exception as exc:
        # The Project row is already committed. Report prompt materialisation as
        # a secondary initialisation issue instead of obscuring the DB write.
        project_result["project_prompt"] = {
            "status": "initialisation_failed",
            "error": f"{type(exc).__name__}: {exc}",
        }
    return project_result

def create_project_from_discovery(
    discovery_id: str,
    chat_id: str,
    authorization_text: str,
    approved_plan_snapshot: str,
) -> dict[str, Any]:
    """Create a formal Project from an explicitly authorised Discovery without a Proposal.

    Proposal records remain supported as optional governance artifacts. This path
    persists the Product Owner's Project-creation decision and the approved plan
    snapshot, while leaving execution unauthorised.
    """
    discovery_id = str(discovery_id or "").strip()
    chat_id = str(chat_id or "").strip()
    authorization_text = str(authorization_text or "").strip()
    approved_plan_snapshot = str(approved_plan_snapshot or "").strip()
    if not discovery_id or not chat_id or not authorization_text:
        raise HTTPException(400, "Discovery, Chat and explicit Product Owner authorization are required.")
    if not approved_plan_snapshot:
        raise HTTPException(409, "A persisted project-plan approval snapshot is required before Project creation.")

    stamp = now_iso()
    project_id: str | None = None
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        discovery = conn.execute(
            "SELECT * FROM sys_project_discoveries WHERE discovery_id=? AND current_chat_id=?",
            (discovery_id, chat_id),
        ).fetchone()
        if not discovery:
            raise HTTPException(404, "The active Discovery was not found in this Chat.")
        if discovery["project_id"]:
            existing = conn.execute("SELECT * FROM sys_projects WHERE id=?", (discovery["project_id"],)).fetchone()
            if not existing:
                raise HTTPException(409, "Discovery references a Project that no longer exists.")
            return dict(existing)
        workflow_row = conn.execute(
            "SELECT workflow_state,context_json FROM sys_conversation_workflows WHERE chat_id=?",
            (chat_id,),
        ).fetchone()
        workflow_context = json.loads(workflow_row["context_json"] or "{}") if workflow_row else {}
        if (
            not workflow_row
            or workflow_row["workflow_state"] != "awaiting_project_authorization"
            or workflow_context.get("pending_decision") != "project_creation_authorization"
            or workflow_context.get("discovery_id") != discovery_id
        ):
            raise HTTPException(409, "No persisted Product Owner Project-creation authorization is pending for this Discovery.")

        original_request = str(discovery["original_request"] or "").strip()
        raw_title = str(discovery["title"] or "").strip().splitlines()[0][:200]
        if not raw_title or len(raw_title) > 120:
            raw_title = original_request.splitlines()[0][:200] if original_request else "New Project"
        name = re.sub(r"^(?:请|帮我|希望|准备)?\s*(?:创建|建立|做|开发|启动)\s*(?:一个|一项|新)?\s*", "", raw_title).strip(" 。.!！")
        if not name:
            name = raw_title or "New Project"
        name = name[:200]
        objective = str(discovery["business_objective"] or original_request).strip()
        requirements = json.loads(discovery["requirements_json"] or "[]")
        outputs = json.loads(discovery["expected_outputs_json"] or "[]")
        planning = json.loads(discovery["planning_json"] or "{}")
        team_recommendation = json.loads(discovery["team_recommendation_json"] or "{}")
        priority = str(planning.get("priority") or "medium").lower() if isinstance(planning, dict) else "medium"
        if priority not in PRIORITIES:
            priority = "medium"
        description_payload = {
            "source": "project_discovery",
            "discovery_id": discovery_id,
            "original_request": original_request,
            "requirements": requirements,
            "expected_outputs": outputs,
            "planning": planning,
            "team_recommendation": team_recommendation,
            "approved_plan_snapshot": approved_plan_snapshot,
            "product_owner_authorization": authorization_text,
        }
        description = json.dumps(description_payload, ensure_ascii=False, indent=2)
        project_id = new_id()
        conn.execute(
            "INSERT INTO sys_projects(id,name,description,objective,status,priority,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
            (project_id, name, description, objective, "planning", priority, stamp, stamp),
        )
        conn.execute(
            "INSERT INTO sys_project_lifecycle(id,proposal_id,project_id,lifecycle_status,transition_comment,created_at,updated_at) VALUES(?,NULL,?,'formal_project_approved',?,?,?)",
            (new_id(), project_id, "Product Owner explicitly authorised Project creation in Chat; Proposal is optional. Execution remains unauthorised.", stamp, stamp),
        )
        conn.execute(
            "UPDATE sys_project_discoveries SET project_id=?,updated_at=? WHERE discovery_id=?",
            (project_id, stamp, discovery_id),
        )
        conn.execute(
            "UPDATE sys_chats SET project_id=?,project_name=?,category='Project',updated_at=? WHERE id=?",
            (project_id, name, stamp, chat_id),
        )
        conn.execute(
            """INSERT INTO sys_business_contexts(chat_id,object_type,object_id,project_id,proposal_id,context_json,created_at,updated_at)
               VALUES(?,'project',?,?,NULL,?,?,?)
               ON CONFLICT(chat_id) DO UPDATE SET object_type='project',object_id=excluded.object_id,
                 project_id=excluded.project_id,proposal_id=NULL,context_json=excluded.context_json,updated_at=excluded.updated_at""",
            (chat_id, project_id, project_id, json.dumps({"discovery_id": discovery_id}, ensure_ascii=False), stamp, stamp),
        )
        workflow = conn.execute("SELECT context_json FROM sys_conversation_workflows WHERE chat_id=?", (chat_id,)).fetchone()
        context = json.loads(workflow["context_json"] or "{}") if workflow else {}
        context.update({
            "pending_decision": None,
            "project_authorization_status": "approved",
            "project_id": project_id,
            "discovery_id": discovery_id,
            "authorized_by": "product_owner",
            "authorization_text": authorization_text,
            "approved_plan_snapshot": approved_plan_snapshot,
        })
        conn.execute(
            """INSERT INTO sys_conversation_workflows(chat_id,intent,workflow_state,discovery_id,context_json,updated_at)
               VALUES(?,'project_initiation','project_authorized',?,?,?)
               ON CONFLICT(chat_id) DO UPDATE SET intent='project_initiation',workflow_state='project_authorized',
                 discovery_id=excluded.discovery_id,context_json=excluded.context_json,updated_at=excluded.updated_at""",
            (chat_id, discovery_id, json.dumps(context, ensure_ascii=False), stamp),
        )
        conn.execute(
            "INSERT INTO sys_activity_logs(id,project_id,actor_type,action,details_json,created_at) VALUES(?,?,'user','project.initiation_authorized',?,?)",
            (new_id(), project_id, json.dumps({
                "chat_id": chat_id, "discovery_id": discovery_id,
                "proposal_id": None, "authorized_by": "product_owner",
                "authorization_text": authorization_text,
                "approved_plan_snapshot": approved_plan_snapshot,
                "execution_authorized": False,
            }, ensure_ascii=False), stamp),
        )
        row = conn.execute("SELECT * FROM sys_projects WHERE id=?", (project_id,)).fetchone()
        project_result = dict(row)

    try:
        prompt_result = initialise_project_prompt(project_id, project_result, {})
        project_result["project_prompt"] = {"status": prompt_result.get("status"), "version": prompt_result.get("version")}
    except Exception as exc:
        project_result["project_prompt"] = {"status": "initialisation_failed", "error": f"{type(exc).__name__}: {exc}"}
    project_result["proposal_id"] = None
    project_result["execution_authorized"] = False
    project_result["discovery_id"] = discovery_id
    return project_result


@router.get("/projects/{project_id}")
def get_project(project_id: str):
    with connect() as conn:
        row = conn.execute("SELECT * FROM sys_projects WHERE id=?", (project_id,)).fetchone()
        if not row: raise HTTPException(404, "项目不存在")
        task_count = conn.execute("SELECT COUNT(*) FROM sys_tasks WHERE project_id=?", (project_id,)).fetchone()[0]
        completed_count = conn.execute("SELECT COUNT(*) FROM sys_tasks WHERE project_id=? AND status='completed'", (project_id,)).fetchone()[0]
        lifecycle = conn.execute("SELECT lifecycle_status FROM sys_project_lifecycle WHERE project_id=?", (project_id,)).fetchone()
    result = dict(row)
    result.update({"task_count": task_count, "completed_task_count": completed_count, "task_progress": round(completed_count / task_count * 100, 1) if task_count else 0, "lifecycle_status": lifecycle["lifecycle_status"] if lifecycle else None})
    return result

@router.get("/projects/{project_id}/baseline")
def get_project_baseline(project_id: str):
    from .services.project_initiation_service import get_active_project_baseline
    with connect() as conn:
        if not conn.execute("SELECT 1 FROM sys_projects WHERE id=?", (project_id,)).fetchone():
            raise HTTPException(404, "项目不存在")
    baseline = get_active_project_baseline(project_id)
    if not baseline:
        raise HTTPException(404, "该项目尚未建立正式 Project Baseline")
    return baseline


@router.get("/projects/{project_id}/overview")
def get_project_overview(project_id: str):
    """Return a single, read-only aggregate for the Project Workspace overview."""
    with connect() as conn:
        project_row = conn.execute("SELECT * FROM sys_projects WHERE id=?", (project_id,)).fetchone()
        if not project_row:
            raise HTTPException(404, "项目不存在")

        lifecycle_row = conn.execute(
            "SELECT lifecycle_status,transition_comment,created_at,updated_at,proposal_id "
            "FROM sys_project_lifecycle WHERE project_id=?", (project_id,)
        ).fetchone()
        task_rows = conn.execute(
            "SELECT status,COUNT(*) AS count FROM sys_tasks WHERE project_id=? GROUP BY status",
            (project_id,),
        ).fetchall()
        team_row = conn.execute(
            "SELECT t.id,t.name,t.status,COUNT(tm.id) AS member_count "
            "FROM sys_teams t LEFT JOIN sys_team_members tm "
            "ON tm.team_id=t.id AND tm.status='active' WHERE t.project_id=? "
            "GROUP BY t.id", (project_id,)
        ).fetchone()
        specialist_row = conn.execute(
            "SELECT COUNT(DISTINCT x.agent_id) AS count FROM sys_task_assignments x "
            "JOIN sys_tasks t ON t.id=x.task_id WHERE t.project_id=? "
            "AND x.assignment_type='primary' AND x.unassigned_at IS NULL", (project_id,),
        ).fetchone()
        chat_row = conn.execute(
            "SELECT COUNT(*) AS chat_count,COALESCE(SUM(message_count),0) AS message_count "
            "FROM (SELECT c.id,COUNT(m.id) AS message_count FROM sys_chats c "
            "LEFT JOIN sys_chat_messages m ON m.chat_id=c.id WHERE c.project_id=? GROUP BY c.id)",
            (project_id,),
        ).fetchone()
        execution_rows = conn.execute(
            "SELECT status,COUNT(*) AS count FROM sys_project_execution_runs "
            "WHERE project_id=? GROUP BY status", (project_id,),
        ).fetchall()
        approval_rows = conn.execute(
            "SELECT id,subject_type,subject_id,status,request_payload_json,created_at "
            "FROM sys_approval_requests WHERE status='pending' "
            "AND (subject_id=? OR subject_id IN (SELECT id FROM sys_tasks WHERE project_id=?) "
            "OR subject_id=(SELECT proposal_id FROM sys_project_lifecycle WHERE project_id=?)) "
            "ORDER BY created_at DESC LIMIT 10", (project_id, project_id, project_id),
        ).fetchall()
        event_rows = conn.execute(
            "SELECT id,action,actor_type,details_json,created_at,task_id,agent_id "
            "FROM sys_activity_logs WHERE project_id=? ORDER BY created_at DESC LIMIT 8",
            (project_id,),
        ).fetchall()
        plan_row = conn.execute(
            "SELECT version,status,change_summary,created_at FROM sys_project_plan_versions "
            "WHERE project_id=? AND plan_type='task_plan' ORDER BY version DESC LIMIT 1",
            (project_id,),
        ).fetchone()
        milestones_row = None
        if lifecycle_row and lifecycle_row["proposal_id"]:
            milestones_row = conn.execute(
                "SELECT milestones_json FROM sys_project_proposals WHERE id=?",
                (lifecycle_row["proposal_id"],),
            ).fetchone()

    project = dict(project_row)
    task_counts = {str(row["status"]): int(row["count"]) for row in task_rows}
    total_tasks = sum(task_counts.values())
    completed_tasks = task_counts.get("completed", 0)
    events = []
    for row in event_rows:
        item = dict(row)
        try:
            item["details"] = json.loads(item.pop("details_json") or "{}")
        except (TypeError, json.JSONDecodeError):
            item["details"] = {}
        events.append(item)
    approvals = []
    for row in approval_rows:
        item = dict(row)
        try:
            item["request_payload"] = json.loads(item.pop("request_payload_json") or "{}")
        except (TypeError, json.JSONDecodeError):
            item["request_payload"] = {}
        approvals.append(item)
    try:
        milestones = json.loads(milestones_row["milestones_json"] or "[]") if milestones_row else []
    except (TypeError, json.JSONDecodeError):
        milestones = []
    return {
        "project": {
            **project,
            "task_count": total_tasks,
            "completed_task_count": completed_tasks,
            "task_progress": round(completed_tasks / total_tasks * 100, 1) if total_tasks else 0,
        },
        "lifecycle": dict(lifecycle_row) if lifecycle_row else None,
        "tasks": {"total": total_tasks, "by_status": task_counts},
        "team": {**(dict(team_row) if team_row else {}),
                 "assigned_specialist_count": int(specialist_row["count"] or 0) if specialist_row else 0},
        "conversations": {"chat_count": int(chat_row["chat_count"] or 0), "message_count": int(chat_row["message_count"] or 0)},
        "execution_runs": {str(row["status"]): int(row["count"]) for row in execution_rows},
        "pending_approvals": approvals,
        "recent_events": events,
        "latest_task_plan": dict(plan_row) if plan_row else None,
        "milestones": milestones if isinstance(milestones, list) else [],
    }


@router.patch("/projects/{project_id}")
def update_project(project_id: str, payload: ProjectUpdate):
    values = payload.model_dump(exclude_unset=True)
    if "status" in values and values["status"] not in PROJECT_STATUSES: raise HTTPException(400, "无效的项目状态")
    if "priority" in values: _check_priority(values["priority"])
    if values.get("status") == "active":
        with connect() as conn:
            lifecycle = conn.execute("SELECT lifecycle_status FROM sys_project_lifecycle WHERE project_id=?", (project_id,)).fetchone()
            if not lifecycle or lifecycle["lifecycle_status"] not in {ProjectLifecycle.EXECUTION_AUTHORIZED.value, ProjectLifecycle.IN_PROGRESS.value}:
                raise HTTPException(403, "项目尚未获得明确的执行授权，不能设为 active")
    if not values: raise HTTPException(400, "没有提供需要更新的字段")
    values["updated_at"] = now_iso()
    if values.get("status") == "completed":
        raise HTTPException(409, "请使用 submit-for-acceptance 接口提交项目验收")
    if values.get("status") == "closed":
        raise HTTPException(409, "最终验收必须通过 accept 接口完成")
    assignments = ",".join(f"{key}=?" for key in values)
    with connect() as conn:
        cur = conn.execute(f"UPDATE sys_projects SET {assignments} WHERE id=?", (*values.values(), project_id))
        if not cur.rowcount: raise HTTPException(404, "项目不存在")
        _log(conn, "project.updated", project_id, details=values)
        row = conn.execute("SELECT * FROM sys_projects WHERE id=?", (project_id,)).fetchone()
        project_result = dict(row)
    return project_result


_PLAN_FILE_RE = re.compile(r"[^\s/\\:*?\"<>|，。；、（）()\[\]]+\.(?:xlsx|csv|json|txt|md)\b", re.IGNORECASE)
_QA_CAPABILITIES = {"quality_assurance", "data_validation", "quality_check", "file_validation", "excel_inspect", "final_review", "deliverable_review"}
_QA_NAME_RE = re.compile(r"(\bqa\b|quality|质检|质量|验收|校验|审核|测试)", re.IGNORECASE)


def _max_plan_tasks() -> int:
    try:
        value = int(os.getenv("LOCAL_AGENT_MAX_PLAN_TASKS", "6"))
    except (TypeError, ValueError):
        value = 6
    return max(1, value)


def _is_qa_plan_item(item: dict[str, Any]) -> bool:
    capabilities = {str(value).strip().lower() for value in (item.get("required_capabilities") or [])}
    if capabilities & _QA_CAPABILITIES:
        return True
    return bool(_QA_NAME_RE.search(f"{item.get('task_key', '')} {item.get('name', '')}"))


def _validate_plan_shape(normalized: list[dict[str, Any]], dependency_rows: list[dict[str, Any]], skip_keys: set[str] | None = None) -> None:
    """D1: reject plans small local models get wrong; auto-repair what is safe to repair.

    Mutates dependency_rows in place to add missing QA dependencies.
    """
    limit = _max_plan_tasks()
    if len(normalized) > limit:
        raise HTTPException(400, f"任务数 {len(normalized)} 超过上限。请合并为不超过 {limit} 个任务：同一个文件由一个任务一次生成，数据生成、计算和写文件合并为一个任务，最后加一个 QA 任务。")
    qa_keys = {item["task_key"] for item in normalized if _is_qa_plan_item(item)}
    no_output = [
        item["name"] for item in normalized
        if item["task_key"] not in qa_keys and item["task_key"] not in (skip_keys or set()) and not any(_PLAN_FILE_RE.search(str(value)) for value in (item.get("deliverables") or []))
    ]
    if no_output:
        raise HTTPException(400, "以下非 QA 任务的 deliverables 没有具体文件名（如 sales_report.xlsx）：" + "、".join(no_output) + "。没有文件产出的任务（如环境准备、工具检查）请删除或合并到生成文件的任务里。")
    # A QA task with no dependency would run first and find nothing. Make it
    # depend on every non-QA task (except any that already depend on it).
    for qa_key in qa_keys:
        if any(edge.get("task_key") == qa_key for edge in dependency_rows):
            continue
        downstream: set[str] = set()
        frontier = [qa_key]
        while frontier:
            current = frontier.pop()
            for edge in dependency_rows:
                if edge.get("depends_on") == current and edge.get("task_key") not in downstream:
                    downstream.add(edge.get("task_key"))
                    frontier.append(edge.get("task_key"))
        for item in normalized:
            key = item["task_key"]
            if key in qa_keys or key in downstream:
                continue
            dependency_rows.append({"task_key": qa_key, "depends_on": key})


def create_project_task_plan(project_id: str, tasks_payload: list[dict[str, Any]], dependencies_payload: list[dict[str, str]] | None = None, change_summary: str = "Initial project task breakdown", replace_existing: bool = False) -> dict[str, Any]:
    """Persist a task plan atomically; explicit full replans supersede old tasks without deleting history."""
    if not project_id:
        raise HTTPException(400, "当前 Chat 未绑定正式 Project，不能写入项目 Task 表")
    if not tasks_payload:
        raise HTTPException(400, "Task Plan 至少需要包含一个任务")
    if len(tasks_payload) > 100:
        raise HTTPException(400, "单次 Task Plan 最多支持 100 个任务")

    normalized: list[dict[str, Any]] = []
    keys: set[str] = set()
    for index, raw in enumerate(tasks_payload):
        item = dict(raw or {})
        key = str(item.get("task_key") or item.get("name") or f"task_{index+1}").strip()
        name = str(item.get("name") or key).strip()
        if not key or key in keys:
            raise HTTPException(400, f"任务标识重复或无效：{key}")
        if not name:
            raise HTTPException(400, f"第 {index+1} 个任务缺少名称")
        item["task_key"] = key
        item["name"] = name
        # Smaller/local models frequently omit fields even when the schema requests them.
        item["description"] = str(item.get("description") or "")
        item["completion_criteria"] = str(item.get("completion_criteria") or f"Complete the {name} task and provide its agreed deliverables.")
        item["deliverables"] = item.get("deliverables") or []
        item["required_capabilities"] = item.get("required_capabilities") or []
        item["required_tools"] = item.get("required_tools") or []
        keys.add(key)
        normalized.append(item)

    dependency_rows = list(dependencies_payload or [])
    if not dependency_rows:
        # Smaller local models often express sequencing with parent_task_key but omit
        # the separate dependency array. Preserve the hierarchy and materialise those
        # explicit parent links as finish-to-start dependencies for execution.
        dependency_rows = [
            {"task_key": item["task_key"], "depends_on": str(item.get("parent_task_key"))}
            for item in normalized if item.get("parent_task_key")
        ]
    for edge in dependency_rows:
        if edge.get("task_key") not in keys or edge.get("depends_on") not in keys:
            raise HTTPException(400, "任务依赖引用了不存在的 task_key")
        if edge.get("task_key") == edge.get("depends_on"):
            raise HTTPException(400, "任务不能依赖自身")
    graph = {key: [] for key in keys}
    indegree = {key: 0 for key in keys}
    for edge in dependency_rows:
        graph[edge["depends_on"]].append(edge["task_key"])
        indegree[edge["task_key"]] += 1
    queue = [key for key, degree in indegree.items() if degree == 0]
    visited = 0
    while queue:
        current = queue.pop(0)
        visited += 1
        for child in graph[current]:
            indegree[child] -= 1
            if indegree[child] == 0:
                queue.append(child)
    if visited != len(keys):
        raise HTTPException(409, "任务依赖关系存在循环")

    created: dict[str, str] = {}
    created_new: list[str] = []
    stamp = now_iso()
    with connect() as conn:
        if not conn.execute("SELECT 1 FROM sys_projects WHERE id=?", (project_id,)).fetchone():
            raise HTTPException(404, "当前 Chat 关联的 Project 不存在")
        existing_rows = conn.execute("SELECT id,name,status FROM sys_tasks WHERE project_id=?", (project_id,)).fetchall()
        if replace_existing:
            # Preserve all historical Task/Job/QA rows. Retire old active Tasks and
            # their assignments; the replacement plan receives fresh Task IDs.
            for old_task in existing_rows:
                if old_task["status"] not in {"completed", "cancelled"}:
                    conn.execute("UPDATE sys_tasks SET status='cancelled',updated_at=? WHERE id=?", (stamp, old_task["id"]))
                    conn.execute("UPDATE sys_task_assignments SET unassigned_at=? WHERE task_id=? AND unassigned_at IS NULL", (stamp, old_task["id"]))
                    _log(conn, "task.superseded_by_replan", project_id, old_task["id"], details={"change_summary": change_summary})
            existing_by_name = {}
        else:
            existing_by_name = {" ".join(str(row["name"]).casefold().split()): row["id"] for row in existing_rows}
        _validate_plan_shape(normalized, dependency_rows, skip_keys={
            item["task_key"] for item in normalized if " ".join(item["name"].casefold().split()) in existing_by_name
        })

        for item in normalized:
            key = item["task_key"]
            name = item["name"]
            existing_id = existing_by_name.get(" ".join(name.casefold().split()))
            if existing_id:
                created[key] = existing_id
                continue
            parent_key = item.get("parent_task_key")
            if parent_key and parent_key not in keys:
                raise HTTPException(400, f"父任务引用不存在：{parent_key}")
            task_id = new_id()
            priority = str(item.get("priority") or "medium")
            _check_priority(priority)
            conn.execute("""INSERT INTO sys_tasks(id,project_id,parent_task_id,name,description,priority,planned_start,planned_due,estimated_duration_minutes,completion_criteria,deliverables_json,required_capabilities_json,required_tools_json,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
                task_id, project_id, None, name, item["description"], priority,
                item.get("planned_start"), item.get("planned_due"), item.get("estimated_duration_minutes"),
                item["completion_criteria"], json.dumps(item["deliverables"], ensure_ascii=False),
                json.dumps(item["required_capabilities"], ensure_ascii=False), json.dumps(item["required_tools"], ensure_ascii=False), stamp, stamp))
            created[key] = task_id
            created_new.append(task_id)
            _log(conn, "task.created_from_plan", project_id, task_id, details={"name": name, "task_key": key})

        # Resolve parent relationships after all task keys have IDs (including existing tasks).
        for item in normalized:
            parent_key = item.get("parent_task_key")
            if parent_key and item["task_key"] in created and parent_key in created:
                conn.execute("UPDATE sys_tasks SET parent_task_id=?,updated_at=? WHERE id=? AND project_id=? AND parent_task_id IS NULL", (created[parent_key], stamp, created[item["task_key"]], project_id))

        existing_edges = {(row["task_id"], row["depends_on_task_id"]) for row in conn.execute("SELECT d.task_id,d.depends_on_task_id FROM sys_task_dependencies d JOIN sys_tasks t ON t.id=d.task_id WHERE t.project_id=?", (project_id,)).fetchall()}
        new_dependency_count = 0
        for edge in dependency_rows:
            pair = (created[edge["task_key"]], created[edge["depends_on"]])
            if pair not in existing_edges:
                conn.execute("INSERT INTO sys_task_dependencies(id,task_id,depends_on_task_id,created_at) VALUES(?,?,?,?)", (new_id(), pair[0], pair[1], stamp))
                existing_edges.add(pair)
                new_dependency_count += 1

        if replace_existing:
            placeholders = ",".join("?" for _ in created_new)
            task_rows = [dict(row) for row in conn.execute(f"SELECT * FROM sys_tasks WHERE id IN ({placeholders}) ORDER BY created_at,id", tuple(created_new)).fetchall()]
        else:
            task_rows = [dict(row) for row in conn.execute("SELECT * FROM sys_tasks WHERE project_id=? ORDER BY created_at,id", (project_id,)).fetchall()]
        dep_rows = [dict(row) for row in conn.execute("SELECT d.* FROM sys_task_dependencies d JOIN sys_tasks t ON t.id=d.task_id WHERE t.project_id=?", (project_id,)).fetchall()]
        previous = conn.execute("SELECT id,version FROM sys_project_plan_versions WHERE project_id=? AND plan_type='task_plan' ORDER BY version DESC LIMIT 1", (project_id,)).fetchone()
        if not created_new and new_dependency_count == 0:
            return {"success": True, "project_id": project_id, "plan_version_id": previous["id"] if previous else None, "version": int(previous["version"]) if previous else None, "status": "unchanged", "task_count": 0, "existing_task_count": len(created), "dependency_count": 0, "tasks": [{"task_key": key, "task_id": value, "created": False} for key, value in created.items()], "message": "No new tasks were created because all requested tasks already exist. Existing project tasks were preserved."}
        version = int(previous["version"])+1 if previous else 1
        if previous:
            conn.execute("UPDATE sys_project_plan_versions SET status='superseded' WHERE id=?", (previous["id"],))
        version_id = new_id()
        snapshot = {"project_id": project_id, "version": version, "tasks": task_rows, "dependencies": dep_rows}
        lifecycle = conn.execute("SELECT lifecycle_status FROM sys_project_lifecycle WHERE project_id=?", (project_id,)).fetchone()
        execution_authorized = bool(lifecycle and lifecycle["lifecycle_status"] in {"execution_authorized", "in_progress"})
        # The execution-start instruction covers the initial executable Task Plan only.
        # Later rolling-plan revisions remain pending for explicit change governance.
        auto_approve_initial_plan = execution_authorized and (previous is None or replace_existing)
        plan_status = "approved" if auto_approve_initial_plan else "pending_approval"
        approval_status = "approved" if auto_approve_initial_plan else "pending"
        conn.execute("INSERT INTO sys_project_plan_versions(id,project_id,version,plan_type,status,snapshot_json,change_summary,created_at,approved_at) VALUES(?,?,?,'task_plan',?,?,?,?,?)", (version_id, project_id, version, plan_status, json.dumps(snapshot, ensure_ascii=False), change_summary, stamp, stamp if auto_approve_initial_plan else None))
        conn.execute("INSERT INTO sys_plan_change_logs(id,project_id,plan_version_id,change_type,reason,impacted_task_ids_json,approval_status,created_at) VALUES(?,?,?,'task_plan_updated',?,?,?,?)", (new_id(), project_id, version_id, change_summary, json.dumps(created_new), approval_status, stamp))
        _log(conn, "task_plan.created", project_id, details={"version": version, "task_count": len(created_new), "existing_task_count": len(created)-len(created_new), "dependency_count": new_dependency_count, "status": plan_status, "authorization_basis": "explicit_execution_start_or_full_replan" if auto_approve_initial_plan else None, "replaced_existing_tasks": bool(replace_existing), "new_task_ids": created_new})
    message = f"Persisted {len(created_new)} new tasks and {new_dependency_count} new dependencies. " + ("Previous tasks were retired with their execution history preserved." if replace_existing else "Existing tasks were reused and preserved.")
    message += " The initial Task Plan was accepted under the previously recorded Project Execution authorization." if auto_approve_initial_plan else " The Task Plan is pending Product Owner approval."
    return {"success": True, "project_id": project_id, "plan_version_id": version_id, "version": version, "status": plan_status, "task_count": len(created_new), "existing_task_count": len(created)-len(created_new), "dependency_count": new_dependency_count, "tasks": [{"task_key": key, "task_id": task_id, "created": task_id in created_new} for key, task_id in created.items()], "message": message}

@router.get("/projects/{project_id}/tasks")
def list_project_tasks(project_id: str):
    with connect() as conn:
        if not conn.execute("SELECT 1 FROM sys_projects WHERE id=?", (project_id,)).fetchone(): raise HTTPException(404, "项目不存在")
        rows = conn.execute("""SELECT t.*, (SELECT a.name FROM sys_task_assignments x JOIN sys_agents a ON a.id=x.agent_id WHERE x.task_id=t.id AND x.assignment_type='primary' AND x.unassigned_at IS NULL LIMIT 1) AS assigned_agent FROM sys_tasks t WHERE t.project_id=? ORDER BY t.created_at""", (project_id,)).fetchall()
    return [dict(r) for r in rows]

@router.post("/tasks", status_code=201)
def create_task(payload: TaskCreate):
    _check_priority(payload.priority)
    task_id, stamp = new_id(), now_iso()
    with connect() as conn:
        if not conn.execute("SELECT 1 FROM sys_projects WHERE id=?", (payload.project_id,)).fetchone(): raise HTTPException(404, "所属项目不存在")
        if payload.parent_task_id and not conn.execute("SELECT 1 FROM sys_tasks WHERE id=? AND project_id=?", (payload.parent_task_id,payload.project_id)).fetchone(): raise HTTPException(400, "父任务必须属于同一个项目")
        conn.execute("INSERT INTO sys_tasks(id,project_id,parent_task_id,name,description,priority,planned_start,planned_due,estimated_duration_minutes,completion_criteria,deliverables_json,required_capabilities_json,required_tools_json,qa_required,qa_status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (task_id,payload.project_id,payload.parent_task_id,payload.name.strip(),payload.description,payload.priority,payload.planned_start,payload.planned_due,payload.estimated_duration_minutes,payload.completion_criteria,json.dumps(payload.deliverables,ensure_ascii=False),json.dumps(payload.required_capabilities,ensure_ascii=False),json.dumps(payload.required_tools,ensure_ascii=False),1 if payload.qa_required else 0,"not_tested" if payload.qa_required else "not_required",stamp,stamp))
        _log(conn, "task.created", payload.project_id, task_id, details={"name": payload.name})
        row = conn.execute("SELECT * FROM sys_tasks WHERE id=?", (task_id,)).fetchone()
    return dict(row)

@router.get("/tasks/{task_id}")
def get_task(task_id: str):
    with connect() as conn:
        row = conn.execute("SELECT * FROM sys_tasks WHERE id=?", (task_id,)).fetchone()
        if not row: raise HTTPException(404, "任务不存在")
        result = dict(row)
        result["assignments"] = [dict(x) for x in conn.execute("SELECT ta.*,a.name AS agent_name,a.role AS agent_role FROM sys_task_assignments ta JOIN sys_agents a ON a.id=ta.agent_id WHERE ta.task_id=? AND ta.unassigned_at IS NULL", (task_id,)).fetchall()]
        result["dependencies"] = [dict(x) for x in conn.execute("SELECT d.*,t.name AS depends_on_name FROM sys_task_dependencies d JOIN sys_tasks t ON t.id=d.depends_on_task_id WHERE d.task_id=?", (task_id,)).fetchall()]
        result["qa_reviews"] = [dict(x) for x in conn.execute("SELECT q.*,a.name AS reviewer_name,a.role AS reviewer_role FROM sys_task_quality_reviews q LEFT JOIN sys_agents a ON a.id=q.reviewer_agent_id WHERE q.task_id=? ORDER BY q.created_at DESC", (task_id,)).fetchall()]
    return result

@router.post("/projects/{project_id}/qa-review")
def create_project_quality_review(project_id: str, payload: ProjectQualityReviewPayload):
    stamp = now_iso()
    with connect() as conn:
        project = conn.execute("SELECT id FROM sys_projects WHERE id=?", (project_id,)).fetchone()
        if not project:
            raise HTTPException(404, "Project not found")
        reviewer = conn.execute("SELECT id,role,status FROM sys_agents WHERE id=?", (payload.reviewer_agent_id,)).fetchone()
        if not reviewer or reviewer["status"] == "disabled" or "qa" not in str(reviewer["role"]).lower():
            raise HTTPException(400, "Reviewer must be an enabled QA Agent.")
        if payload.test_level == "delivery" and payload.decision == "pass":
            outstanding = conn.execute("SELECT COUNT(*) FROM sys_tasks WHERE project_id=? AND status!='cancelled' AND (status!='completed' OR (qa_required=1 AND qa_status!='passed'))", (project_id,)).fetchone()[0]
            if outstanding:
                raise HTTPException(409, "Final delivery QA cannot pass while required project Tasks remain incomplete or unverified.")
        review_id = new_id()
        status = {"pass": "passed", "fail": "failed", "blocked": "blocked"}[payload.decision]
        conn.execute("INSERT INTO sys_task_quality_reviews(id,project_id,task_id,reviewer_agent_id,test_level,status,summary,findings_json,evidence_json,created_at) VALUES(?,?,NULL,?,?,?,?,?,?,?)", (review_id, project_id, payload.reviewer_agent_id, payload.test_level, status, payload.summary, json.dumps(payload.findings, ensure_ascii=False), json.dumps(payload.evidence, ensure_ascii=False), stamp))
        _log(conn, "project.qa_review_recorded", project_id, details={"review_id": review_id, "test_level": payload.test_level, "status": status, "reviewer_agent_id": payload.reviewer_agent_id})
        return {"review_id": review_id, "project_id": project_id, "test_level": payload.test_level, "status": status}


@router.post("/tasks/{task_id}/qa-review")
def create_task_quality_review(task_id: str, payload: TaskQualityReviewPayload):
    stamp = now_iso()
    with connect() as conn:
        task = conn.execute("SELECT * FROM sys_tasks WHERE id=?", (task_id,)).fetchone()
        if not task:
            raise HTTPException(404, "Task not found")
        if task["status"] != "under_review":
            raise HTTPException(409, "Task-level QA can only review a Task that is under review.")
        if not task["qa_required"]:
            raise HTTPException(409, "Task-level QA is not required for this Task.")
        latest = conn.execute("SELECT e.id AS execution_id,e.execution_status,j.id AS execution_job_id,j.status AS job_status FROM sys_task_executions e LEFT JOIN sys_task_execution_jobs j ON j.id=e.execution_job_id WHERE e.task_id=? ORDER BY e.started_at DESC LIMIT 1", (task_id,)).fetchone()
        if not latest or latest["job_status"] != "succeeded" or latest["execution_status"] != "succeeded":
            raise HTTPException(409, "QA cannot pass a Task unless both its latest Execution record and Execution Job succeeded.")
        reviewer_id = payload.reviewer_agent_id
        reviewer = conn.execute("SELECT id,role,status FROM sys_agents WHERE id=?", (reviewer_id,)).fetchone()
        if not reviewer or reviewer["status"] == "disabled" or "qa" not in str(reviewer["role"]).lower():
            raise HTTPException(400, "Reviewer must be an enabled QA Agent.")
        review_status = {"pass": "passed", "fail": "failed", "blocked": "blocked"}[payload.decision]
        review_id = new_id()
        conn.execute("INSERT INTO sys_task_quality_reviews(id,project_id,task_id,execution_id,execution_job_id,reviewer_agent_id,test_level,status,summary,findings_json,evidence_json,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (review_id, task["project_id"], task_id, latest["execution_id"], latest["execution_job_id"], reviewer_id, payload.test_level, review_status, payload.summary, json.dumps(payload.findings, ensure_ascii=False), json.dumps(payload.evidence, ensure_ascii=False), stamp))
        if payload.decision == "pass":
            conn.execute("UPDATE sys_tasks SET qa_status='passed',status='completed',actual_completion=?,updated_at=? WHERE id=?", (stamp, stamp, task_id))
            conn.execute("UPDATE sys_task_execution_results SET review_status='accepted',review_comment=?,reviewed_at=? WHERE execution_id=? AND review_status='pending'", ("Accepted after Task-level QA passed.", stamp, latest["execution_id"]))
        elif payload.decision == "fail":
            conn.execute("UPDATE sys_tasks SET qa_status='failed',status='rework_required',updated_at=? WHERE id=?", (stamp, task_id))
        else:
            conn.execute("UPDATE sys_tasks SET qa_status='in_progress',status='under_review',updated_at=? WHERE id=?", (stamp, task_id))
        _log(conn, "task.qa_review_recorded", task["project_id"], task_id, details={"review_id": review_id, "test_level": payload.test_level, "status": review_status, "reviewer_agent_id": reviewer_id})
        return {"review_id": review_id, "task_id": task_id, "qa_status": "passed" if payload.decision == "pass" else "failed" if payload.decision == "fail" else "in_progress", "task_status": "completed" if payload.decision == "pass" else "rework_required" if payload.decision == "fail" else "under_review"}


@router.patch("/tasks/{task_id}")
def update_task(task_id: str, payload: TaskUpdate):
    values = payload.model_dump(exclude_unset=True)
    if "status" in values and values["status"] not in TASK_STATUSES: raise HTTPException(400, "无效的任务状态")
    if "priority" in values: _check_priority(values["priority"])
    if not values: raise HTTPException(400, "没有提供需要更新的字段")
    with connect() as conn:
        current = conn.execute("SELECT * FROM sys_tasks WHERE id=?", (task_id,)).fetchone()
        if not current: raise HTTPException(404, "任务不存在")
        change_reason = values.pop("change_reason", None) or "Task updated during Rolling Planning"
        planning_fields = {"name", "description", "parent_task_id", "priority", "planned_start", "planned_due", "estimated_duration_minutes", "completion_criteria", "deliverables", "required_capabilities", "required_tools"}
        changed_planning_fields = planning_fields.intersection(values)
        if current["status"] == "completed" and changed_planning_fields:
            raise HTTPException(409, "已完成任务的规划信息和历史记录不可覆盖；请创建后续任务或修订未完成任务")
        before_task = dict(current)
        if values.get("parent_task_id"):
            if values["parent_task_id"] == task_id: raise HTTPException(400, "任务不能成为自己的父任务")
            if not conn.execute("SELECT 1 FROM sys_tasks WHERE id=? AND project_id=?", (values["parent_task_id"],current["project_id"])).fetchone(): raise HTTPException(400, "父任务必须属于同一个项目")
            ancestor = conn.execute("""WITH RECURSIVE ancestors(id,parent_task_id) AS (
                SELECT id,parent_task_id FROM sys_tasks WHERE id=?
                UNION ALL SELECT t.id,t.parent_task_id FROM sys_tasks t JOIN ancestors a ON t.id=a.parent_task_id
            ) SELECT 1 FROM ancestors WHERE id=? LIMIT 1""", (values["parent_task_id"], task_id)).fetchone()
            if ancestor: raise HTTPException(409, "该父子关系会形成层级循环")
        if values.get("status") == "in_progress":
            lifecycle = conn.execute("SELECT lifecycle_status FROM sys_project_lifecycle WHERE project_id=?", (current["project_id"],)).fetchone()
            if not lifecycle or lifecycle["lifecycle_status"] not in {ProjectLifecycle.EXECUTION_AUTHORIZED.value, ProjectLifecycle.IN_PROGRESS.value}:
                raise HTTPException(403, "项目尚未获得明确的执行授权，不能启动任务")
            if lifecycle["lifecycle_status"] == ProjectLifecycle.EXECUTION_AUTHORIZED.value:
                conn.execute("UPDATE sys_project_lifecycle SET lifecycle_status=?,updated_at=? WHERE project_id=?", (ProjectLifecycle.IN_PROGRESS.value, now_iso(), current["project_id"]))
            incomplete = conn.execute("SELECT COUNT(*) FROM sys_task_dependencies d JOIN sys_tasks dep ON dep.id=d.depends_on_task_id WHERE d.task_id=? AND dep.status!='completed'", (task_id,)).fetchone()[0]
            if incomplete: raise HTTPException(409, "存在尚未完成的前置任务")
            if not current["actual_start"]: values["actual_start"] = now_iso()
        if values.get("status") == "completed":
            if not current["completion_criteria"] and not values.get("completion_criteria"):
                raise HTTPException(409, "完成任务前必须设置 completion_criteria")
            if current["qa_required"] and current["qa_status"] != "passed":
                raise HTTPException(409, "Task cannot be completed before its required QA review passes.")
            latest_job = conn.execute("SELECT j.status AS job_status,e.execution_status FROM sys_task_execution_jobs j LEFT JOIN sys_task_executions e ON e.execution_job_id=j.id WHERE j.task_id=? ORDER BY j.created_at DESC LIMIT 1", (task_id,)).fetchone()
            if latest_job and (latest_job["job_status"] != "succeeded" or latest_job["execution_status"] != "succeeded"):
                raise HTTPException(409, f"Task cannot be completed because its latest execution is {latest_job['execution_status']} / {latest_job['job_status']}.")
            values["actual_completion"] = now_iso()
        for field in ("deliverables", "required_capabilities", "required_tools"):
            if field in values:
                values[f"{field}_json"] = json.dumps(values.pop(field), ensure_ascii=False)
        values["updated_at"] = now_iso()
        assignments = ",".join(f"{key}=?" for key in values)
        conn.execute(f"UPDATE sys_tasks SET {assignments} WHERE id=?", (*values.values(), task_id))
        _log(conn, "task.updated", current["project_id"], task_id, details=values)
        if changed_planning_fields:
            all_tasks = [dict(item) for item in conn.execute("SELECT * FROM sys_tasks WHERE project_id=? ORDER BY created_at,id", (current["project_id"],)).fetchall()]
            all_dependencies = [dict(item) for item in conn.execute("SELECT d.* FROM sys_task_dependencies d JOIN sys_tasks t ON t.id=d.task_id WHERE t.project_id=?", (current["project_id"],)).fetchall()]
            task_by_id = {item["id"]: item for item in all_tasks}
            impacted = {task_id}
            changed = True
            while changed:
                changed = False
                for item in all_tasks:
                    if item.get("parent_task_id") in impacted and item["id"] not in impacted:
                        impacted.add(item["id"]); changed = True
                for edge in all_dependencies:
                    if edge["depends_on_task_id"] in impacted and edge["task_id"] not in impacted:
                        impacted.add(edge["task_id"]); changed = True
            previous_version = conn.execute("SELECT id,version FROM sys_project_plan_versions WHERE project_id=? AND plan_type='task_plan' ORDER BY version DESC LIMIT 1", (current["project_id"],)).fetchone()
            next_version = int(previous_version["version"])+1 if previous_version else 1
            if previous_version and previous_version["id"]:
                conn.execute("UPDATE sys_project_plan_versions SET status='superseded' WHERE id=? AND status IN ('draft','pending_approval')", (previous_version["id"],))
            version_id, revision_stamp = new_id(), now_iso()
            snapshot = {"project_id": current["project_id"], "version": next_version, "tasks": all_tasks, "dependencies": all_dependencies}
            high_impact = bool({"parent_task_id", "priority", "planned_start", "planned_due", "estimated_duration_minutes", "required_capabilities", "required_tools"}.intersection(changed_planning_fields))
            revision_status = "pending_approval" if high_impact else "draft"
            conn.execute("INSERT INTO sys_project_plan_versions(id,project_id,version,plan_type,status,snapshot_json,change_summary,created_at) VALUES(?,?,?,'task_plan',?,?,?,?)", (version_id,current["project_id"],next_version,revision_status,json.dumps(snapshot,ensure_ascii=False),change_reason,revision_stamp))
            after_task = dict(conn.execute("SELECT * FROM sys_tasks WHERE id=?", (task_id,)).fetchone())
            conn.execute("INSERT INTO sys_plan_change_logs(id,project_id,plan_version_id,change_type,reason,before_json,after_json,impacted_task_ids_json,approval_status,created_at) VALUES(?,?,?,'rolling_task_revision',?,?,?,?,?,?)", (new_id(),current["project_id"],version_id,change_reason,json.dumps(before_task,ensure_ascii=False),json.dumps(after_task,ensure_ascii=False),json.dumps(sorted(impacted)),"pending" if high_impact else "not_required",revision_stamp))
            _log(conn, "task_plan.rolling_revision", current["project_id"], task_id, details={"version":next_version,"status":revision_status,"impacted_task_ids":sorted(impacted)})
        row = conn.execute("SELECT * FROM sys_tasks WHERE id=?", (task_id,)).fetchone()
    return dict(row)

@router.post("/tasks/{task_id}/assign")
def assign_task(task_id: str, payload: AssignmentCreate):
    if payload.assignment_type not in {"primary", "support"}: raise HTTPException(400, "assignment_type 必须是 primary 或 support")
    with connect() as conn:
        task = conn.execute("SELECT project_id FROM sys_tasks WHERE id=?", (task_id,)).fetchone()
        if not task: raise HTTPException(404, "任务不存在")
        member = None
        agent_id = payload.agent_id
        if payload.team_member_id:
            member = conn.execute("SELECT tm.*,a.status AS agent_status FROM sys_team_members tm JOIN sys_teams t ON t.id=tm.team_id JOIN sys_agents a ON a.id=tm.agent_id WHERE tm.id=? AND t.project_id=? AND tm.status='active'", (payload.team_member_id, task["project_id"])).fetchone()
            if not member: raise HTTPException(404, "项目团队成员不存在或未激活")
            if agent_id and agent_id != member["agent_id"]: raise HTTPException(400, "agent_id 与 team_member_id 不匹配")
            agent_id = member["agent_id"]
        if not agent_id: raise HTTPException(400, "必须提供 team_member_id 或 agent_id")
        agent = conn.execute("SELECT * FROM sys_agents WHERE id=?", (agent_id,)).fetchone()
        if not agent: raise HTTPException(404, "Agent 不存在")
        if agent["status"] == "disabled": raise HTTPException(409, "不能分配已禁用的 Agent")
        if payload.assignment_type == "primary":
            conn.execute("UPDATE sys_task_assignments SET unassigned_at=? WHERE task_id=? AND assignment_type='primary' AND unassigned_at IS NULL", (now_iso(),task_id))
        conn.execute("INSERT INTO sys_task_assignments(id,task_id,agent_id,assignment_type,assigned_at,team_member_id) VALUES(?,?,?,?,?,?)", (new_id(),task_id,agent_id,payload.assignment_type,now_iso(),payload.team_member_id))
        conn.execute("UPDATE sys_agents SET status='assigned',updated_at=? WHERE id=? AND status='available'", (now_iso(),agent_id))
        _log(conn, "task.assigned", task["project_id"], task_id, agent_id, {"assignment_type":payload.assignment_type,"team_member_id":payload.team_member_id})
        rows = conn.execute("SELECT ta.*,a.name AS agent_name,a.role AS agent_role FROM sys_task_assignments ta JOIN sys_agents a ON a.id=ta.agent_id WHERE ta.task_id=? AND ta.unassigned_at IS NULL", (task_id,)).fetchall()
    return [dict(r) for r in rows]

@router.post("/tasks/{task_id}/dependencies", status_code=201)
def add_task_dependency(task_id: str, payload: DependencyCreate):
    with connect() as conn:
        task = conn.execute("SELECT project_id FROM sys_tasks WHERE id=?", (task_id,)).fetchone()
        dependency = conn.execute("SELECT project_id FROM sys_tasks WHERE id=?", (payload.depends_on_task_id,)).fetchone()
        if not task or not dependency: raise HTTPException(404, "任务不存在")
        if task["project_id"] != dependency["project_id"]: raise HTTPException(400, "依赖任务必须属于同一个项目")
        if task_id == payload.depends_on_task_id: raise HTTPException(400, "任务不能依赖自身")
        # If dependency already transitively depends on task, adding this edge creates a cycle.
        cycle = conn.execute("""WITH RECURSIVE reach(id) AS (SELECT depends_on_task_id FROM sys_task_dependencies WHERE task_id=? UNION SELECT d.depends_on_task_id FROM sys_task_dependencies d JOIN reach r ON d.task_id=r.id) SELECT 1 FROM reach WHERE id=? LIMIT 1""", (payload.depends_on_task_id,task_id)).fetchone()
        if cycle: raise HTTPException(409, "该依赖关系会形成循环")
        try:
            conn.execute("INSERT INTO sys_task_dependencies(id,task_id,depends_on_task_id,created_at) VALUES(?,?,?,?)", (new_id(),task_id,payload.depends_on_task_id,now_iso()))
        except sqlite3.IntegrityError as exc: raise HTTPException(409, "该依赖关系已经存在") from exc
        tasks_snapshot = [dict(row) for row in conn.execute("SELECT * FROM sys_tasks WHERE project_id=? ORDER BY created_at,id", (task["project_id"],)).fetchall()]
        dependency_snapshot = [dict(row) for row in conn.execute("SELECT d.* FROM sys_task_dependencies d JOIN sys_tasks t ON t.id=d.task_id WHERE t.project_id=?", (task["project_id"],)).fetchall()]
        previous = conn.execute("SELECT id,version FROM sys_project_plan_versions WHERE project_id=? AND plan_type='task_plan' ORDER BY version DESC LIMIT 1", (task["project_id"],)).fetchone()
        next_version = int(previous["version"])+1 if previous else 1
        if previous:
            conn.execute("UPDATE sys_project_plan_versions SET status='superseded' WHERE id=? AND status IN ('draft','pending_approval')", (previous["id"],))
        version_id, stamp = new_id(), now_iso()
        snapshot = {"project_id":task["project_id"],"version":next_version,"tasks":tasks_snapshot,"dependencies":dependency_snapshot}
        conn.execute("INSERT INTO sys_project_plan_versions(id,project_id,version,plan_type,status,snapshot_json,change_summary,created_at) VALUES(?,?,?,'task_plan','pending_approval',?,?,?)", (version_id,task["project_id"],next_version,json.dumps(snapshot,ensure_ascii=False),"Task dependency added",stamp))
        conn.execute("INSERT INTO sys_plan_change_logs(id,project_id,plan_version_id,change_type,reason,before_json,after_json,impacted_task_ids_json,approval_status,created_at) VALUES(?,?,?,'dependency_added',?,?,?,?,?,?)", (new_id(),task["project_id"],version_id,"Dependency relationship added",None,json.dumps({"task_id":task_id,"depends_on_task_id":payload.depends_on_task_id}),json.dumps([task_id]),"pending",stamp))
        _log(conn, "task.dependency_added", task["project_id"], task_id, details={"depends_on_task_id":payload.depends_on_task_id,"plan_version":next_version})
    return {"success": True}

@router.get("/projects/{project_id}/task-plan/analysis")
def analyze_task_plan(project_id: str):
    """Return a deterministic task/dependency analysis for the current project plan."""
    with connect() as conn:
        if not conn.execute("SELECT 1 FROM sys_projects WHERE id=?", (project_id,)).fetchone():
            raise HTTPException(404, "项目不存在")
        tasks = [dict(row) for row in conn.execute("SELECT * FROM sys_tasks WHERE project_id=? ORDER BY created_at,id", (project_id,)).fetchall()]
        dependencies = [dict(row) for row in conn.execute("SELECT d.* FROM sys_task_dependencies d JOIN sys_tasks t ON t.id=d.task_id WHERE t.project_id=?", (project_id,)).fetchall()]
        assigned_task_ids = {row[0] for row in conn.execute("SELECT DISTINCT task_id FROM sys_task_assignments WHERE unassigned_at IS NULL").fetchall()}
    task_ids = {row["id"] for row in tasks}
    incoming = {task_id: 0 for task_id in task_ids}
    outgoing = {task_id: [] for task_id in task_ids}
    for edge in dependencies:
        incoming[edge["task_id"]] += 1
        outgoing[edge["depends_on_task_id"]].append(edge["task_id"])
    queue = [task_id for task_id, count in incoming.items() if count == 0]
    order = []
    while queue:
        current = queue.pop(0)
        order.append(current)
        for successor in outgoing[current]:
            incoming[successor] -= 1
            if incoming[successor] == 0:
                queue.append(successor)
    cyclic = len(order) != len(task_ids)
    task_map = {row["id"]: row for row in tasks}
    return {
        "project_id": project_id,
        "task_count": len(tasks),
        "dependency_count": len(dependencies),
        "topological_order": order if not cyclic else [],
        "has_dependency_cycle": cyclic,
        "unassigned_task_ids": [row["id"] for row in tasks if row["id"] not in assigned_task_ids],
        "resource_analysis_ready": bool(tasks) and not cyclic,
        "tasks": [{"task_id": row["id"], "name": row["name"], "parent_task_id": row["parent_task_id"], "priority": row["priority"], "estimated_duration_minutes": row["estimated_duration_minutes"], "required_capabilities": json.loads(row.get("required_capabilities_json") or "[]"), "required_tools": json.loads(row.get("required_tools_json") or "[]")} for row in tasks],
        "dependencies": dependencies,
    }



@router.post("/projects/{project_id}/task-plan/versions", status_code=201)
def create_task_plan_version(project_id: str, payload: PlanVersionCreate):
    with connect() as conn:
        if not conn.execute("SELECT 1 FROM sys_projects WHERE id=?", (project_id,)).fetchone():
            raise HTTPException(404, "项目不存在")
        tasks = [dict(row) for row in conn.execute("SELECT * FROM sys_tasks WHERE project_id=? ORDER BY created_at,id", (project_id,)).fetchall()]
        dependencies = [dict(row) for row in conn.execute("SELECT d.* FROM sys_task_dependencies d JOIN sys_tasks t ON t.id=d.task_id WHERE t.project_id=?", (project_id,)).fetchall()]
        if not tasks:
            raise HTTPException(409, "尚无任务，不能创建 Task Plan 版本")
        previous = conn.execute("SELECT id,version FROM sys_project_plan_versions WHERE project_id=? AND plan_type='task_plan' ORDER BY version DESC LIMIT 1", (project_id,)).fetchone()
        version = (int(previous["version"]) + 1) if previous else 1
        if previous:
            conn.execute("UPDATE sys_project_plan_versions SET status='superseded' WHERE id=? AND status IN ('draft','pending_approval')", (previous["id"],))
        version_id, stamp = new_id(), now_iso()
        snapshot = {"project_id": project_id, "version": version, "tasks": tasks, "dependencies": dependencies}
        conn.execute("INSERT INTO sys_project_plan_versions(id,project_id,version,plan_type,status,snapshot_json,change_summary,created_at) VALUES(?,?,?,'task_plan',?,?,?,?)", (version_id,project_id,version,payload.status,json.dumps(snapshot,ensure_ascii=False),payload.change_summary,stamp))
        conn.execute("INSERT INTO sys_plan_change_logs(id,project_id,plan_version_id,change_type,reason,impacted_task_ids_json,approval_status,created_at) VALUES(?,?,?,'plan_snapshot_created',?,?,?,?)", (new_id(),project_id,version_id,payload.change_summary,json.dumps([task["id"] for task in tasks]),'pending' if payload.status=='pending_approval' else 'not_required',stamp))
        _log(conn, "task_plan.version_created", project_id, details={"version":version,"version_id":version_id,"status":payload.status})
    return {"id":version_id,"project_id":project_id,"version":version,"status":payload.status,"task_count":len(tasks),"dependency_count":len(dependencies),"created_at":stamp}


@router.get("/projects/{project_id}/task-plan/versions")
def list_task_plan_versions(project_id: str):
    with connect() as conn:
        if not conn.execute("SELECT 1 FROM sys_projects WHERE id=?", (project_id,)).fetchone():
            raise HTTPException(404, "项目不存在")
        rows = conn.execute("SELECT id,version,status,change_summary,created_by,created_at,approved_at FROM sys_project_plan_versions WHERE project_id=? AND plan_type='task_plan' ORDER BY version DESC", (project_id,)).fetchall()
    return [dict(row) for row in rows]


@router.get("/projects/{project_id}/task-plan/versions/{version_id}")
def get_task_plan_version(project_id: str, version_id: str):
    """Return a read-only historical snapshot for Project Owner review."""
    with connect() as conn:
        row = conn.execute(
            "SELECT id,project_id,version,plan_type,status,snapshot_json,change_summary,created_by,created_at,approved_at "
            "FROM sys_project_plan_versions WHERE id=? AND project_id=? AND plan_type='task_plan'",
            (version_id, project_id),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Task Plan 版本不存在")
    result = dict(row)
    try:
        result["snapshot"] = json.loads(result.pop("snapshot_json") or "{}")
    except (TypeError, json.JSONDecodeError):
        raise HTTPException(500, "Task Plan 历史快照数据损坏")
    return result


@router.post("/projects/{project_id}/task-plan/versions/{version_id}/approve")
def approve_task_plan_version(project_id: str, version_id: str):
    with connect() as conn:
        row = conn.execute("SELECT * FROM sys_project_plan_versions WHERE id=? AND project_id=? AND plan_type='task_plan'", (version_id,project_id)).fetchone()
        if not row: raise HTTPException(404, "Task Plan 版本不存在")
        snapshot = json.loads(row["snapshot_json"])
        if not snapshot.get("tasks"): raise HTTPException(409, "Task Plan 没有任务，不能批准")
        if row["status"] not in {"draft", "pending_approval"}: raise HTTPException(409, "当前版本状态不能批准")
        conn.execute("UPDATE sys_project_plan_versions SET status='superseded' WHERE project_id=? AND plan_type='task_plan' AND status='approved'", (project_id,))
        conn.execute("UPDATE sys_project_plan_versions SET status='approved',approved_at=? WHERE id=?", (now_iso(),version_id))
        conn.execute("UPDATE sys_plan_change_logs SET approval_status='approved' WHERE plan_version_id=? AND approval_status='pending'", (version_id,))
        _log(conn, "task_plan.approved", project_id, details={"version_id":version_id,"version":row["version"]})
    return {"success": True, "version_id":version_id, "status":"approved"}


@router.post("/projects/{project_id}/team", status_code=201)
def create_or_update_project_team(project_id: str, payload: TeamCreate):
    with connect() as conn:
        if not conn.execute("SELECT 1 FROM sys_projects WHERE id=?", (project_id,)).fetchone():
            raise HTTPException(404, "项目不存在")
        if payload.team_lead_agent_id and not conn.execute("SELECT 1 FROM sys_agents WHERE id=? AND status!='disabled'", (payload.team_lead_agent_id,)).fetchone():
            raise HTTPException(400, "Team Lead Agent 不存在或已禁用")
        latest_task_plan = conn.execute("SELECT id,status FROM sys_project_plan_versions WHERE project_id=? AND plan_type='task_plan' ORDER BY version DESC LIMIT 1", (project_id,)).fetchone()
        if not latest_task_plan or latest_task_plan["status"] != "approved":
            raise HTTPException(409, "必须先完成最新 Task Plan 的 Task Decomposition、Dependency Analysis 和 Product Owner 审批，才能组建 Team")
        if not payload.source_team_plan_id:
            raise HTTPException(409, "正式组建 Team 必须关联已批准的 Team Plan")
        plan = conn.execute("SELECT id,status,plan_json FROM sys_team_plans WHERE id=? AND project_id=?", (payload.source_team_plan_id,project_id)).fetchone()
        if not plan: raise HTTPException(404, "Team Plan 不存在或不属于当前项目")
        if plan["status"] != "owner_approved": raise HTTPException(409, "Team Plan 尚未获得批准")
        plan_payload = json.loads(plan["plan_json"])
        source_task_version = (plan_payload.get("source_summary") or {}).get("approved_task_plan_version")
        latest_task_version = conn.execute("SELECT version FROM sys_project_plan_versions WHERE project_id=? AND plan_type='task_plan' AND status='approved' ORDER BY version DESC LIMIT 1", (project_id,)).fetchone()
        if not latest_task_version or int(source_task_version or 0) != int(latest_task_version["version"]):
            raise HTTPException(409, "Team Plan 基于旧版 Task Plan，请重新执行 Resource Analysis 和 Team Plan Approval")
        current = conn.execute("SELECT * FROM sys_teams WHERE project_id=?", (project_id,)).fetchone()
        stamp = now_iso()
        if current:
            conn.execute("UPDATE sys_teams SET name=?,team_lead_agent_id=?,source_team_plan_id=?,updated_at=? WHERE id=?", (payload.name.strip(),payload.team_lead_agent_id,payload.source_team_plan_id,stamp,current["id"]))
            team_id = current["id"]
        else:
            team_id = new_id()
            conn.execute("INSERT INTO sys_teams(id,project_id,name,team_lead_agent_id,source_team_plan_id,created_at,updated_at) VALUES(?,?,?,?,?,?,?)", (team_id,project_id,payload.name.strip(),payload.team_lead_agent_id,payload.source_team_plan_id,stamp,stamp))
        _log(conn, "team.created_or_updated", project_id, details={"team_id":team_id})
        result = dict(conn.execute("SELECT * FROM sys_teams WHERE id=?", (team_id,)).fetchone())
    return result


@router.get("/projects/{project_id}/team")
def get_project_team(project_id: str):
    with connect() as conn:
        if not conn.execute("SELECT 1 FROM sys_projects WHERE id=?", (project_id,)).fetchone():
            raise HTTPException(404, "项目不存在")
        team = conn.execute("SELECT * FROM sys_teams WHERE project_id=?", (project_id,)).fetchone()
        members = conn.execute("SELECT tm.*,a.name AS agent_name,a.role AS agent_role,a.status AS agent_status FROM sys_team_members tm JOIN sys_agents a ON a.id=tm.agent_id WHERE tm.team_id=? ORDER BY tm.joined_at", (team["id"],)).fetchall() if team else []
        assigned = conn.execute("""
            SELECT a.id AS agent_id,a.name AS agent_name,a.role AS agent_role,a.status AS agent_status,
                   COUNT(DISTINCT t.id) AS assigned_task_count,
                   GROUP_CONCAT(t.name, ' · ') AS assigned_task_names
            FROM sys_task_assignments x
            JOIN sys_tasks t ON t.id=x.task_id
            JOIN sys_agents a ON a.id=x.agent_id
            WHERE t.project_id=? AND x.assignment_type='primary' AND x.unassigned_at IS NULL
              AND t.status NOT IN ('cancelled')
            GROUP BY a.id,a.name,a.role,a.status ORDER BY a.name
        """, (project_id,)).fetchall()
        db_status = {str(row["role"]): str(row["status"]) for row in conn.execute("SELECT role,status FROM sys_agents")}
    # Available Specialists come from the actual runtime registry, not from task
    # assignment rows. This keeps the Project Team visible before the first task
    # assignment and makes capability/tool configuration inspectable.
    runtime_agents = [item for item in AgentRegistry().list_agents() if item.get("enabled") and item.get("model")]
    assigned_by_role = {str(item["agent_role"]): dict(item) for item in assigned}
    available = []
    for agent in runtime_agents:
        role = str(agent.get("agent_id") or "")
        assigned_item = assigned_by_role.get(role, {})
        available.append({
            "agent_id": role,
            "agent_name": agent.get("display_name") or role,
            "agent_role": role,
            "agent_status": assigned_item.get("agent_status") or db_status.get(role, "available"),
            "enabled": True,
            "model": agent.get("model"),
            "capabilities": agent.get("capabilities") or [],
            "effective_tools": agent.get("effective_tools") or [],
            "allowed_task_types": agent.get("allowed_task_types") or [],
            "assigned_task_count": assigned_item.get("assigned_task_count", 0),
            "assigned_task_names": assigned_item.get("assigned_task_names"),
        })
    return {"team": dict(team) if team else None, "members": [dict(row) for row in members],
            "available_specialists": available,
            "assigned_specialists": [dict(row) for row in assigned]}


@router.post("/projects/{project_id}/team/members", status_code=201)
def add_project_team_member(project_id: str, payload: TeamMemberCreate):
    with connect() as conn:
        team = conn.execute("SELECT id FROM sys_teams WHERE project_id=?", (project_id,)).fetchone()
        if not team: raise HTTPException(404, "项目尚未组建 Team")
        agent = conn.execute("SELECT id,status FROM sys_agents WHERE id=?", (payload.agent_id,)).fetchone()
        if not agent: raise HTTPException(404, "Agent 不存在")
        if agent["status"] == "disabled": raise HTTPException(409, "不能加入已禁用的 Agent")
        existing = conn.execute("SELECT id FROM sys_team_members WHERE team_id=? AND agent_id=? AND status='active'", (team["id"],payload.agent_id)).fetchone()
        if existing: raise HTTPException(409, "该 Agent 已是当前 Team 成员")
        member_id, stamp = new_id(), now_iso()
        conn.execute("INSERT INTO sys_team_members(id,team_id,agent_id,role,responsibilities,selection_rationale,joined_at) VALUES(?,?,?,?,?,?,?)", (member_id,team["id"],payload.agent_id,payload.role,payload.responsibilities,payload.selection_rationale,stamp))
        _log(conn, "team.member_added", project_id, agent_id=payload.agent_id, details={"team_member_id":member_id})
        row = conn.execute("SELECT tm.*,a.name AS agent_name FROM sys_team_members tm JOIN sys_agents a ON a.id=tm.agent_id WHERE tm.id=?", (member_id,)).fetchone()
    return dict(row)


@router.delete("/projects/{project_id}/team/members/{member_id}")
def remove_project_team_member(project_id: str, member_id: str):
    with connect() as conn:
        row = conn.execute("SELECT tm.*,t.project_id FROM sys_team_members tm JOIN sys_teams t ON t.id=tm.team_id WHERE tm.id=? AND t.project_id=?", (member_id,project_id)).fetchone()
        if not row: raise HTTPException(404, "团队成员不存在")
        active_assignments = conn.execute("SELECT COUNT(*) FROM sys_task_assignments WHERE team_member_id=? AND unassigned_at IS NULL", (member_id,)).fetchone()[0]
        if active_assignments: raise HTTPException(409, "该成员仍有未解除的任务分配，请先调整 Assignment")
        conn.execute("UPDATE sys_team_members SET status='inactive',left_at=? WHERE id=?", (now_iso(),member_id))
        _log(conn, "team.member_removed", project_id, agent_id=row["agent_id"], details={"team_member_id":member_id})
    return {"success": True, "team_member_id": member_id}


@router.get("/agents")
def list_agents(status: str | None = None):
    with connect() as conn:
        if status:
            if status not in AGENT_STATUSES: raise HTTPException(400, "无效的 Agent 状态")
            rows = conn.execute("SELECT * FROM sys_agents WHERE status=? ORDER BY is_builtin DESC,name", (status,)).fetchall()
        else: rows = conn.execute("SELECT * FROM sys_agents ORDER BY is_builtin DESC,name").fetchall()
    return [{**dict(r), "permissions": json.loads(r["permissions_json"])} for r in rows]

@router.patch("/agents/{agent_id}")
def update_agent(agent_id: str, payload: AgentUpdate):
    values = payload.model_dump(exclude_unset=True)
    if "status" in values and values["status"] not in AGENT_STATUSES: raise HTTPException(400, "无效的 Agent 状态")
    if not values: raise HTTPException(400, "没有提供需要更新的字段")
    if "permissions" in values: values["permissions_json"] = json.dumps(values.pop("permissions"), ensure_ascii=False)
    values["updated_at"] = now_iso()
    assignments = ",".join(f"{key}=?" for key in values)
    with connect() as conn:
        cur = conn.execute(f"UPDATE sys_agents SET {assignments} WHERE id=?", (*values.values(),agent_id))
        if not cur.rowcount: raise HTTPException(404, "Agent 不存在")
        _log(conn, "agent.updated", agent_id=agent_id, details=values)
        row = conn.execute("SELECT * FROM sys_agents WHERE id=?", (agent_id,)).fetchone()
    return {**dict(row), "permissions": json.loads(row["permissions_json"])}

@router.get("/activity")
def list_activity(project_id: str | None = None, limit: int = Query(default=100, ge=1, le=500)):
    with connect() as conn:
        if project_id:
            rows = conn.execute("SELECT * FROM sys_activity_logs WHERE project_id=? ORDER BY created_at DESC LIMIT ?", (project_id,limit)).fetchall()
        else: rows = conn.execute("SELECT * FROM sys_activity_logs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    return [{**dict(r), "details": json.loads(r["details_json"])} for r in rows]
