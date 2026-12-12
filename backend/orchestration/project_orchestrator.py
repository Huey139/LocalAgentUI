from __future__ import annotations

import asyncio
import hashlib
import json
import mimetypes
import os
import logging
import re
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..database import connect, new_id, now_iso
from ..agents.agent_registry import AgentRegistry
from ..agent_config_paths import get_specialist_agents_path, get_agent_workspace
from ..agents.agent_runtime import AgentRuntime
from ..agents.agent_dispatcher import AgentDispatcher
from ..agents.agent_result_manager import AgentResultManager
from ..project_prompts import get_project_prompt, activate_initial_project_prompt
from ..project_api import is_project_execution_authorized
from ..services.resource_registry import project_data_readiness

router = APIRouter(prefix="/api/v1", tags=["Autonomous Project Execution"])
logger = logging.getLogger(__name__)
_execution_workers: dict[str, asyncio.Task] = {}
_execution_worker_locks: dict[str, asyncio.Lock] = {}


def _update_execution_run(project_id: str, *, status: str | None = None, summary: str | None = None, metadata: dict[str, Any] | None = None) -> None:
    """Persist worker liveness and truthful execution state without requiring a schema migration."""
    with connect() as conn:
        row = conn.execute("SELECT id,metadata_json FROM sys_project_execution_runs WHERE project_id=? AND status IN ('active','paused') ORDER BY started_at DESC LIMIT 1", (project_id,)).fetchone()
        if not row:
            return
        try:
            current = json.loads(row["metadata_json"] or "{}")
        except (TypeError, json.JSONDecodeError):
            current = {}
        if metadata:
            current.update(metadata)
        fields, values = [], []
        if status is not None:
            fields.append("status=?"); values.append(status)
            if status in {"completed", "failed", "cancelled"}:
                fields.append("completed_at=?"); values.append(now_iso())
        if summary is not None:
            fields.append("summary=?"); values.append(summary)
        fields.append("metadata_json=?"); values.append(json.dumps(current, ensure_ascii=False, default=str))
        values.append(row["id"])
        conn.execute(f"UPDATE sys_project_execution_runs SET {', '.join(fields)} WHERE id=?", values)
        if status == "paused" or status == "failed":
            conn.execute("UPDATE sys_projects SET status='on_hold',updated_at=? WHERE id=? AND status IN ('active','planning')", (now_iso(), project_id))
        elif status == "completed":
            conn.execute("UPDATE sys_projects SET status='completed',updated_at=? WHERE id=?", (now_iso(), project_id))
        elif status == "active":
            conn.execute("UPDATE sys_projects SET status='active',updated_at=? WHERE id=?", (now_iso(), project_id))


def _set_workflow_execution_state(project_id: str, *, status: str, step: str, reason: str, details: dict[str, Any] | None = None) -> None:
    with connect() as conn:
        workflow = conn.execute("SELECT id FROM sys_workflow_runs WHERE project_id=? AND status IN ('active','waiting_review','paused') ORDER BY created_at DESC LIMIT 1", (project_id,)).fetchone()
        if not workflow:
            return
        payload = {"reason": reason, **(details or {})}
        stamp = now_iso()
        conn.execute("UPDATE sys_workflow_runs SET status=?,current_step=?,state_json=?,updated_at=?,completed_at=? WHERE id=?",
                     (status, step, json.dumps(payload, ensure_ascii=False, default=str), stamp, stamp if status in {"failed", "completed", "cancelled"} else None, workflow["id"]))
        _workflow_step(conn, workflow["id"], "specialist_dispatch", 30, "blocked" if status == "paused" else ("failed" if status == "failed" else "running"), payload, reason if status == "failed" else "")
        _workflow_event(conn, workflow["id"], f"workflow.{step}", payload, "system")


_CJK_RE = re.compile(r"[一-鿿]")


def _format_size(num_bytes: Any) -> str:
    size = float(num_bytes or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def _project_chat_id(conn, project_id: str) -> str | None:
    """The Chat bound to this Project that the user used most recently.

    The user may continue a Project from a new Chat (e.g. after the first one
    grew long), so the Chat that started execution is only a fallback.
    """
    row = conn.execute(
        """SELECT c.id FROM sys_chats c
           LEFT JOIN (SELECT chat_id, MAX(created_at) AS last_at FROM sys_chat_messages WHERE role='user' GROUP BY chat_id) m ON m.chat_id=c.id
           WHERE c.project_id=? ORDER BY COALESCE(m.last_at, c.updated_at) DESC LIMIT 1""",
        (project_id,),
    ).fetchone()
    if row:
        return str(row["id"])
    row = conn.execute(
        "SELECT conversation_id FROM sys_workflow_runs WHERE project_id=? AND conversation_id IS NOT NULL ORDER BY created_at DESC LIMIT 1",
        (project_id,),
    ).fetchone()
    if row and row["conversation_id"] and conn.execute("SELECT 1 FROM sys_chats WHERE id=?", (row["conversation_id"],)).fetchone():
        return str(row["conversation_id"])
    return None


def _project_workspace_dir(project_id: str) -> Path:
    return get_agent_workspace() / "workspaces" / str(project_id)


def _project_output_files(project_id: str, limit: int = 200) -> list[dict[str, Any]]:
    """Every non-hidden file a Project produced (code, data, reports), relative to its artifacts folder."""
    root = _project_artifact_dir(project_id)
    if not root.is_dir():
        return []
    files: list[dict[str, Any]] = []
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if not path.is_file() or any(part.startswith(".") or part == "__pycache__" for part in rel.parts):
            continue
        files.append({"name": rel.as_posix(), "size": path.stat().st_size})
        if len(files) >= limit:
            break
    return files


def _post_project_chat_notice(project_id: str, kind: str, reason: str = "") -> bool:
    """Write the execution outcome back into the Project's Chat.

    Execution runs in a background worker after the chat turn has ended, so
    without this the conversation would stop at "execution started" and the user
    would never see the deliverables there. ``kind`` is completed | waiting_review
    | blocked | failed. Each (execution run, kind) pair is posted at most once.
    Best-effort: a notice failure must never break project execution.
    """
    try:
        with connect() as conn:
            chat_id = _project_chat_id(conn, project_id)
            project = conn.execute("SELECT name,objective FROM sys_projects WHERE id=?", (project_id,)).fetchone()
            if not chat_id or not project:
                return False
            run = conn.execute("SELECT id FROM sys_project_execution_runs WHERE project_id=? ORDER BY started_at DESC LIMIT 1", (project_id,)).fetchone()
            notice_key = f"{run['id'] if run else 'none'}:{kind}"
            if kind == "resumed":
                notice_key += f":{now_iso()}"
            if conn.execute(
                "SELECT 1 FROM sys_chat_messages WHERE chat_id=? AND json_extract(metadata_json,'$.project_notice')=?",
                (chat_id, notice_key),
            ).fetchone():
                return False
            zh = bool(_CJK_RE.search(f"{project['name'] or ''}{project['objective'] or ''}"))
            name = str(project["name"] or project_id)
            tasks = conn.execute(
                """SELECT t.name,t.status,t.qa_status,t.output_summary,
                          (SELECT ag.name FROM sys_task_assignments a JOIN sys_agents ag ON ag.id=a.agent_id
                            WHERE a.task_id=t.id AND a.assignment_type='primary' AND a.unassigned_at IS NULL
                            ORDER BY a.assigned_at DESC LIMIT 1) AS agent_name
                   FROM sys_tasks t WHERE t.project_id=? ORDER BY t.created_at""",
                (project_id,),
            ).fetchall()
            artifacts: list[dict[str, Any]] = []
            if kind == "completed":
                rows = conn.execute(
                    """SELECT a.artifact_id,a.artifact_name,a.artifact_type,a.file_size,a.status FROM sys_artifacts a
                       WHERE a.project_id=? AND a.status='validated' AND a.version=(
                           SELECT MAX(b.version) FROM sys_artifacts b WHERE b.workspace_id=a.workspace_id AND b.artifact_name=a.artifact_name)
                       ORDER BY a.artifact_name""",
                    (project_id,),
                ).fetchall()
                artifacts = [{**dict(row), "download_url": f"/api/artifacts/{row['artifact_id']}/download"} for row in rows]
            lines: list[str] = []
            if kind == "completed":
                lines.append(f"✅ **项目「{name}」已完成**" if zh else f"✅ **Project \"{name}\" is complete**")
                if artifacts:
                    lines += ["", "**交付物**" if zh else "**Deliverables**"]
                    lines += [f"- {item['artifact_name']}（{_format_size(item['file_size'])}）" if zh else f"- {item['artifact_name']} ({_format_size(item['file_size'])})" for item in artifacts]
                lines += ["", "**任务**" if zh else "**Tasks**"]
                for task in tasks:
                    qa = ("QA 通过" if zh else "QA passed") if task["qa_status"] == "passed" else str(task["status"])
                    agent = f" — {task['agent_name']}" if task["agent_name"] else ""
                    lines.append(f"- {task['name']}{agent} · {qa}")
                summaries = [str(task["output_summary"] or "").strip() for task in tasks if str(task["output_summary"] or "").strip()]
                if summaries:
                    lines += ["", "**结果摘要**" if zh else "**Result summary**", summaries[-1][:1200]]
                output_files = _project_output_files(project_id)
                registered = {item["artifact_name"] for item in artifacts}
                extra_files = [item for item in output_files if item["name"] not in registered]
                if extra_files:
                    lines += ["", "**其他产出文件**" if zh else "**Other output files**"]
                    lines += [f"- {item['name']}（{_format_size(item['size'])}）" if zh else f"- {item['name']} ({_format_size(item['size'])})" for item in extra_files[:30]]
                    if len(extra_files) > 30:
                        lines.append(f"- … 另有 {len(extra_files) - 30} 个文件" if zh else f"- … and {len(extra_files) - 30} more files")
                folder = _project_artifact_dir(project_id)
                lines += ["", ("**项目文件夹**" if zh else "**Project folder**"), f"`{folder}`"]
            elif kind == "resumed":
                lines.append("▶️ **已恢复执行**" if zh else "▶️ **Execution resumed**")
                lines += ["", (reason or ("后台正在继续处理，完成或暂停时会在这里通知你。" if zh else "Work continues in the background; you will be notified here when it finishes or pauses."))]
            else:
                title = {
                    "waiting_review": ("⚠️ **项目执行已暂停：QA 未通过**", "⚠️ **Execution paused: QA did not pass**"),
                    "blocked": ("⚠️ **项目执行已暂停：有任务被阻塞**", "⚠️ **Execution paused: a task is blocked**"),
                    "failed": ("❌ **项目执行失败**", "❌ **Project execution failed**"),
                }.get(kind, ("⚠️ **项目执行已暂停**", "⚠️ **Project execution paused**"))[0 if zh else 1]
                lines.append(title)
                if reason:
                    lines += ["", (f"原因：{reason[:800]}" if zh else f"Reason: {reason[:800]}")]
                lines += ["", "点击下方「继续执行」按钮即可恢复（已完成的工作不会重做）；也可以在 Execution 页面查看详情。" if zh else "Click \"Continue execution\" below to resume (finished work is not redone), or see the Execution page for details."]
            metadata: dict[str, Any] = {"project_notice": notice_key, "project_id": project_id, "notice_kind": kind,
                                        "project_folder": str(_project_artifact_dir(project_id))}
            actions: list[dict[str, Any]] = []
            if kind in {"waiting_review", "blocked", "failed"}:
                # A deterministic button: resuming must not depend on the model
                # correctly interpreting "continue" and choosing the right tool.
                actions.append({"type": "project.resume", "project_id": project_id, "label": "继续执行" if zh else "Continue execution"})
            if kind != "resumed":
                actions += [
                    {"type": "project.open_folder", "target": "artifacts", "project_id": project_id, "label": "打开交付物文件夹" if zh else "Open deliverables folder"},
                    {"type": "project.open_folder", "target": "workspace", "project_id": project_id, "label": "打开项目 Workspace" if zh else "Open project workspace"},
                ]
            if actions:
                metadata["ui_actions"] = actions
            if artifacts:
                metadata["artifacts"] = artifacts
            sequence = int(conn.execute("SELECT COALESCE(MAX(sequence),0)+1 FROM sys_chat_messages WHERE chat_id=?", (chat_id,)).fetchone()[0])
            # sys_chats.updated_at is intentionally left alone: the chat writer skips
            # snapshots older than it, so bumping it could drop an in-flight user turn.
            conn.execute(
                "INSERT INTO sys_chat_messages(id,chat_id,sequence,role,content,tool_calls_json,tool_call_id,name,metadata_json,created_at) VALUES(?,?,?,?,?,NULL,NULL,NULL,?,?)",
                (new_id(), chat_id, sequence, "assistant", "\n".join(lines), json.dumps(metadata, ensure_ascii=False, default=str), now_iso()),
            )
        return True
    except Exception:
        logger.exception("Could not post project outcome to chat for %s", project_id)
        return False


def _pending_qa_targets(project_id: str) -> list[dict[str, str]]:
    """Tasks whose Specialist work succeeded but whose independent QA has not passed yet."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT id FROM sys_tasks WHERE project_id=? AND status='under_review' AND qa_required=1 AND qa_status IN ('pending','in_progress') ORDER BY created_at",
            (project_id,),
        ).fetchall()
        targets = []
        for row in rows:
            job = conn.execute(
                """SELECT j.id,j.execution_id FROM sys_task_execution_jobs j JOIN sys_agents a ON a.id=j.assigned_agent_id
                   WHERE j.task_id=? AND j.status='succeeded' AND a.role!='qa_agent'
                   ORDER BY COALESCE(j.completed_at,j.created_at) DESC LIMIT 1""",
                (row["id"],),
            ).fetchone()
            if job:
                targets.append({"task_id": str(row["id"]), "execution_id": str(job["execution_id"]), "execution_job_id": str(job["id"])})
        return targets


def _schedule_execution_worker(project_id: str) -> bool:
    """Schedule durable task dispatch outside the chat/tool request lifecycle."""
    current = _execution_workers.get(project_id)
    if current and not current.done():
        return False
    task = asyncio.create_task(_run_execution_worker(project_id), name=f"project-execution-{project_id}")
    _execution_workers[project_id] = task
    _update_execution_run(project_id, metadata={"worker_state": "running", "worker_started_at": now_iso(), "worker_heartbeat_at": now_iso()})
    return True


def resume_active_project_executions() -> int:
    """Requeue persisted active execution runs after an application restart."""
    with connect() as conn:
        rows = conn.execute("SELECT DISTINCT project_id FROM sys_project_execution_runs WHERE status='active'").fetchall()
    scheduled = 0
    for row in rows:
        scheduled += int(_schedule_execution_worker(str(row["project_id"])))
    return scheduled


async def _execution_worker_heartbeat(project_id: str, stop: asyncio.Event) -> None:
    while not stop.is_set():
        _update_execution_run(project_id, metadata={"worker_state": "running", "worker_heartbeat_at": now_iso()})
        try:
            await asyncio.wait_for(stop.wait(), timeout=5.0)
        except asyncio.TimeoutError:
            pass


async def _run_execution_worker(project_id: str) -> None:
    """Dispatch ready tasks serially without holding the Main Agent tool call open."""
    lock = _execution_worker_locks.setdefault(project_id, asyncio.Lock())
    async with lock:
        heartbeat_stop = asyncio.Event()
        heartbeat_task = asyncio.create_task(_execution_worker_heartbeat(project_id, heartbeat_stop))
        try:
            qa_retried: set[str] = set()
            for _ in range(100):
                with connect() as conn:
                    active_run = conn.execute(
                        "SELECT id FROM sys_project_execution_runs WHERE project_id=? AND status='active' LIMIT 1",
                        (project_id,),
                    ).fetchone()
                    if not active_run:
                        return
                    total_count = conn.execute("SELECT COUNT(*) FROM sys_tasks WHERE project_id=?", (project_id,)).fetchone()[0]
                    pending_count = conn.execute(
                        "SELECT COUNT(*) FROM sys_tasks WHERE project_id=? AND status NOT IN ('completed','cancelled','blocked')",
                        (project_id,),
                    ).fetchone()[0]
                    blocked_count = conn.execute(
                        "SELECT COUNT(*) FROM sys_tasks WHERE project_id=? AND status='blocked'",
                        (project_id,),
                    ).fetchone()[0]
                if total_count == 0:
                    details = {"reason": "No formal Project Tasks exist. Main Agent must persist the initial Task Plan before dispatch."}
                    with connect() as conn:
                        workflow = conn.execute("SELECT id FROM sys_workflow_runs WHERE project_id=? AND status='active' ORDER BY created_at DESC LIMIT 1", (project_id,)).fetchone()
                        if workflow:
                            _workflow_step(conn, workflow["id"], "specialist_dispatch", 30, "blocked", details)
                            _workflow_event(conn, workflow["id"], "workflow.awaiting_initial_task_plan", details, "main_agent")
                    _update_execution_run(project_id, status="paused", summary="Execution paused: no formal Task Plan exists.", metadata={"worker_state": "waiting_for_task_plan", "worker_heartbeat_at": now_iso()})
                    return
                if pending_count == 0 and blocked_count == 0:
                    stamp = now_iso()
                    with connect() as conn:
                        conn.execute("UPDATE sys_project_execution_runs SET status='completed',completed_at=?,summary='All project tasks reached a terminal state.' WHERE project_id=? AND status='active'", (stamp, project_id))
                        conn.execute("UPDATE sys_workflow_runs SET status='completed',current_step='delivery_check',completed_at=?,updated_at=? WHERE project_id=? AND status IN ('active','waiting_review')", (stamp, stamp, project_id))
                        conn.execute("UPDATE sys_projects SET status='completed',updated_at=? WHERE id=?", (stamp, project_id))
                    _post_project_chat_notice(project_id, "completed")
                    return
                if pending_count == 0 and blocked_count > 0:
                    details = {"reason": "One or more tasks are blocked and require a genuine capability, permission or planning resolution.", "blocked_task_count": blocked_count}
                    with connect() as conn:
                        workflow = conn.execute("SELECT id FROM sys_workflow_runs WHERE project_id=? AND status='active' ORDER BY created_at DESC LIMIT 1", (project_id,)).fetchone()
                        if workflow:
                            _workflow_step(conn, workflow["id"], "specialist_dispatch", 30, "blocked", details)
                            _workflow_event(conn, workflow["id"], "workflow.blocked_tasks", details, "main_agent")
                    _update_execution_run(project_id, status="paused", summary="Execution paused: one or more tasks are blocked.", metadata={"worker_state": "blocked_tasks", "worker_heartbeat_at": now_iso()})
                    _set_workflow_execution_state(project_id, status="paused", step="blocked_tasks", reason=details["reason"], details=details)
                    _post_project_chat_notice(project_id, "blocked", details["reason"])
                    return
                # Specialist work that already succeeded but never got a valid QA verdict
                # (e.g. after a malformed QA reply or a restart) is re-reviewed once per
                # worker run instead of leaving the Task stuck under review.
                retry_target = next((item for item in _pending_qa_targets(project_id) if item["task_id"] not in qa_retried), None)
                if retry_target:
                    qa_retried.add(retry_target["task_id"])
                    outcome = {"next_action": "task_level_qa_required", "task_id": retry_target["task_id"], "execution": retry_target}
                    assignment = {}
                else:
                    assignment = plan_task_assignments(project_id, AssignmentPlanPayload())
                    outcome = await advance_project_execution(project_id)
                if outcome.get("next_action") == "task_level_qa_required":
                    qa_retried.add(str(outcome.get("task_id")))
                    qa_result = await _run_independent_task_qa(outcome.get("task_id"), outcome.get("execution") or {})
                    if qa_result.get("decision") == "pass":
                        continue
                    if qa_result.get("decision") == "fail":
                        with connect() as conn:
                            task = conn.execute("SELECT retry_count FROM sys_tasks WHERE id=?", (outcome.get("task_id"),)).fetchone()
                        if task and int(task["retry_count"] or 0) < 2:
                            continue
                    reason = qa_result.get("summary") or "Independent Task QA could not pass. Owner intervention is required."
                    _update_execution_run(project_id, status="paused", summary=f"Execution paused at Task QA: {reason}", metadata={"worker_state": "waiting_for_qa_resolution", "worker_heartbeat_at": now_iso(), "waiting_task_id": outcome.get("task_id"), "qa_decision": qa_result.get("decision")})
                    _set_workflow_execution_state(project_id, status="waiting_review", step="task_qa_pending", reason=reason, details={"task_id": outcome.get("task_id"), "qa_result": qa_result})
                    _post_project_chat_notice(project_id, "waiting_review", reason)
                    return
                if outcome.get("advanced") and outcome.get("success"):
                    continue
                if outcome.get("advanced") and not outcome.get("success"):
                    # A failed attempt is retried automatically while the task remains rework_required.
                    with connect() as conn:
                        task = conn.execute("SELECT status,retry_count FROM sys_tasks WHERE id=?", (outcome.get("task_id"),)).fetchone()
                    if task and task["status"] == "rework_required" and int(task["retry_count"] or 0) < 2:
                        continue
                reason = outcome.get("reason") or "No dependency-ready assigned task is currently available."
                details = {"reason": reason, "assignment": assignment, "blocked_task_count": blocked_count}
                # A queued worker with no executable assignment is not a running project.
                # Pause the run so a later explicit resume can retry after configuration or plan repair.
                _update_execution_run(project_id, status="paused", summary=f"Execution paused: {reason}", metadata={"worker_state": "waiting_for_assignment_or_dependency", "worker_heartbeat_at": now_iso(), "unresolved_assignments": assignment.get("unresolved", [])})
                _set_workflow_execution_state(project_id, status="paused", step="awaiting_assignment_or_dependency", reason=reason, details=details)
                return
            logger.warning("Project execution worker reached its safety iteration limit: %s", project_id)
            _update_execution_run(project_id, status="paused", summary="Execution paused after reaching the worker safety iteration limit.", metadata={"worker_state": "iteration_limit", "worker_heartbeat_at": now_iso()})
            _set_workflow_execution_state(project_id, status="paused", step="worker_iteration_limit", reason="Worker safety iteration limit reached.")
        except Exception as exc:
            logger.exception("Background project execution failed for %s", project_id)
            _update_execution_run(project_id, status="failed", summary=f"Background execution failed: {exc}", metadata={"worker_state": "failed", "worker_error": str(exc), "worker_heartbeat_at": now_iso()})
            _set_workflow_execution_state(project_id, status="failed", step="dispatch_failed", reason=str(exc), details={"error": str(exc)})
            _post_project_chat_notice(project_id, "failed", str(exc))
        finally:
            heartbeat_stop.set()
            heartbeat_task.cancel()
            try:
                await heartbeat_task
            except asyncio.CancelledError:
                pass
            current = _execution_workers.get(project_id)
            if current is asyncio.current_task():
                _execution_workers.pop(project_id, None)


_QA_DECISION_FIELD_RE = re.compile(r'"decision"\s*:\s*"(pass|fail|blocked)"', re.IGNORECASE)
_QA_SUMMARY_FIELD_RE = re.compile(r'"summary"\s*:\s*"((?:[^"\\]|\\.)*)"', re.DOTALL)


def _lenient_qa_decision(text: str) -> dict[str, Any] | None:
    """Recover the verdict from QA output whose JSON is malformed (small models often
    break a bracket deep inside the evidence array). Only the explicit top-level
    ``"decision": "..."`` field is trusted, and only when every occurrence agrees."""
    decisions = {match.lower() for match in _QA_DECISION_FIELD_RE.findall(text or "")}
    if len(decisions) != 1:
        return None
    summary_match = _QA_SUMMARY_FIELD_RE.search(text)
    summary = summary_match.group(1) if summary_match else ""
    try:
        summary = json.loads(f'"{summary}"') if summary else ""
    except json.JSONDecodeError:
        pass
    return {
        "decision": decisions.pop(),
        "summary": (str(summary).strip() or "QA Agent returned a decision without a readable summary.")[:4000],
        "findings": ["QA output was not strictly valid JSON; the explicit decision field was used."],
        "evidence": [text[:1000]],
        "parsed_leniently": True,
    }


def _parse_qa_decision(content: str) -> dict[str, Any]:
    """Parse a strict QA decision; non-JSON or ambiguous output never passes."""
    text = str(content or "").strip()
    candidate = text
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL | re.IGNORECASE)
    if fenced:
        candidate = fenced.group(1)
    parsed = None
    try:
        parsed = json.loads(candidate)
    except json.JSONDecodeError:
        start = candidate.find("{")
        if start >= 0:
            try:
                parsed, _ = json.JSONDecoder().raw_decode(candidate[start:])
            except json.JSONDecodeError:
                parsed = None
    if not isinstance(parsed, dict) or parsed.get("decision") not in {"pass", "fail", "blocked"}:
        lenient = _lenient_qa_decision(text)
        if lenient:
            return lenient
        return {"decision": "blocked", "summary": "QA Agent did not return a valid structured decision. No automatic pass was recorded.", "findings": [text[:1000] or "Empty QA response"], "evidence": []}
    return {
        "decision": parsed["decision"],
        "summary": str(parsed.get("summary") or "QA Agent returned a decision without a summary.")[:4000],
        "findings": [str(item)[:1000] for item in (parsed.get("findings") or []) if str(item).strip()][:100],
        "evidence": [str(item)[:1000] for item in (parsed.get("evidence") or []) if str(item).strip()][:100],
    }


async def _run_independent_task_qa(task_id: str | None, specialist_execution: dict[str, Any]) -> dict[str, Any]:
    """Run the configured QA Specialist with read-only tools and persist its review/job."""
    if not task_id:
        return {"decision": "blocked", "summary": "Task ID is missing; independent QA was not started."}
    with connect() as conn:
        task = conn.execute("SELECT * FROM sys_tasks WHERE id=?", (task_id,)).fetchone()
        if not task:
            return {"decision": "blocked", "summary": "Task not found for independent QA."}
        project_id = str(task["project_id"])
        reviewer = conn.execute("SELECT id,status FROM sys_agents WHERE role='qa_agent' ORDER BY CASE WHEN status='disabled' THEN 1 ELSE 0 END,name LIMIT 1").fetchone()
        if not reviewer or reviewer["status"] == "disabled":
            return {"decision": "blocked", "summary": "No enabled QA Agent identity exists in the project database."}
        specialist_execution_id = str(specialist_execution.get("execution_id") or "")
        specialist_job_id = str(specialist_execution.get("execution_job_id") or "")
        if not specialist_execution_id or not specialist_job_id:
            return {"decision": "blocked", "summary": "Specialist execution evidence is incomplete; QA cannot verify it."}
        specialist_result = conn.execute("SELECT result_text FROM sys_task_execution_results WHERE execution_id=? ORDER BY created_at DESC LIMIT 1", (specialist_execution_id,)).fetchone()
        specialist_job = conn.execute("SELECT output_artifacts_json FROM sys_task_execution_jobs WHERE id=?", (specialist_job_id,)).fetchone()
        artifacts = []
        if specialist_job:
            try:
                artifact_ids = json.loads(specialist_job["output_artifacts_json"] or "[]")
            except (TypeError, json.JSONDecodeError):
                artifact_ids = []
            if artifact_ids:
                placeholders = ",".join("?" for _ in artifact_ids)
                artifacts = [dict(row) for row in conn.execute(f"SELECT artifact_id,artifact_name,artifact_type,file_path,status FROM sys_artifacts WHERE artifact_id IN ({placeholders})", artifact_ids).fetchall()]
        registry = _agent_registry()
        qa_agent = registry.get("qa_agent")
        if not qa_agent or not qa_agent.enabled or not qa_agent.model:
            return {"decision": "blocked", "summary": "QA Agent is disabled or has no configured model."}
        stamp = now_iso()
        # QA is a separate Job attached to the Specialist's completed Execution.
        # Do not create a second sys_task_executions row: that table intentionally
        # has one attempt number per Task attempt.
        qa_execution_id, qa_job_id, qa_context_id = specialist_execution_id, new_id(), new_id()
        context_version = int(conn.execute("SELECT COALESCE(MAX(context_version),0)+1 FROM sys_task_execution_contexts WHERE task_id=?", (task_id,)).fetchone()[0])
        qa_context = {
            "project_id": project_id, "task_id": task_id, "task": dict(task),
            "review_type": "independent_task_qa", "specialist_execution_id": specialist_execution_id,
            "specialist_result": str(specialist_result["result_text"] if specialist_result else "")[:8000],
            "artifacts": artifacts,
            # D3: name the exact files; QA's file tools are rooted at the artifacts directory.
            "files_to_check": [str(item["artifact_name"]) for item in artifacts] or _deliverable_file_names(task["deliverables_json"]),
            "instructions": "Inspect actual deliverables using read-only workspace/Excel inspection tools. Your file tools are rooted at this Project's artifacts directory: pass the names in files_to_check directly (e.g. excel_inspect_workbook filename='sales_report.xlsx', workspace_read path='summary.md'). Do not modify files. Do not trust the Specialist's claims without checking evidence.",
        }
        conn.execute("INSERT INTO sys_task_execution_contexts(id,project_id,task_id,execution_id,context_version,context_payload_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                     (qa_context_id, project_id, task_id, qa_execution_id, context_version, json.dumps(qa_context, ensure_ascii=False, default=str), stamp, stamp))
        conn.execute("INSERT INTO sys_task_execution_jobs(id,project_id,task_id,execution_id,context_id,assigned_agent_id,status,execution_mode,attempt_number,created_at,started_at) VALUES(?,?,?,?,?,?,'running','serial',1,?,?)",
                     (qa_job_id, project_id, task_id, qa_execution_id, qa_context_id, reviewer["id"], stamp, stamp))
        conn.execute("UPDATE sys_agents SET status='working',updated_at=? WHERE id=? AND status!='disabled'", (stamp, reviewer["id"]))
    prompt = (
        "You are the independent QA Agent. Verify this completed Project Task. Use your read-only tools to inspect the real files where possible. "
        "Check every completion criterion and required deliverable. Never change files. Return ONLY one compact JSON object with keys decision (pass/fail/blocked), summary, findings (array of short strings), evidence (array of short strings). Do not paste tool output or nested objects into evidence, and do not wrap the JSON in code fences. "
        "Use pass only when the deliverables were actually inspected and all criteria are satisfied. Use fail for concrete defects. Use blocked when evidence or access is insufficient.\n\n"
        + json.dumps(qa_context, ensure_ascii=False, default=str)
    )
    try:
        dispatcher = AgentDispatcher(_agent_registry(), AgentRuntime(os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1"), os.getenv("OLLAMA_MODEL", "qwen3:1.7b")), AgentResultManager())
        result = await dispatcher.dispatch(agent_id="qa_agent", task=prompt, context="Independent QA only. Read-only inspection is required.", project_id=project_id, task_id=task_id, execution_scope="project", execution_job_id=qa_job_id, context_id=qa_context_id)
        qa = _parse_qa_decision(str(result.get("content") or "")) if result.get("success") else {"decision": "blocked", "summary": str(result.get("error") or "QA Agent execution failed."), "findings": [], "evidence": []}
        stamp = now_iso()
        status = "succeeded" if result.get("success") else "failed"
        with connect() as conn:
            conn.execute("UPDATE sys_task_execution_jobs SET status=?,completed_at=?,result_summary=?,error_message=? WHERE id=?", (status, stamp, qa.get("summary", "")[:4000], str(result.get("error") or ""), qa_job_id))
            conn.execute("UPDATE sys_agents SET status='available',updated_at=? WHERE id=? AND status!='disabled'", (stamp, reviewer["id"]))
        with connect() as conn:
            review_status = {"pass": "passed", "fail": "failed", "blocked": "blocked"}[qa["decision"]]
            conn.execute("INSERT INTO sys_task_quality_reviews(id,project_id,task_id,execution_id,execution_job_id,reviewer_agent_id,test_level,status,summary,findings_json,evidence_json,created_at) VALUES(?,?,?,?,?,?,'task',?,?,?,?,?)",
                         (new_id(), project_id, task_id, specialist_execution_id, qa_job_id, reviewer["id"], review_status, qa["summary"], json.dumps(qa.get("findings", []), ensure_ascii=False), json.dumps(qa.get("evidence", []), ensure_ascii=False), stamp))
            if qa["decision"] == "pass":
                conn.execute("UPDATE sys_tasks SET status='completed',qa_status='passed',actual_completion=?,updated_at=? WHERE id=?", (stamp, stamp, task_id))
                conn.execute("UPDATE sys_task_execution_results SET review_status='accepted',review_comment=?,reviewed_at=? WHERE execution_id=? AND review_status='pending'", (qa["summary"], stamp, specialist_execution_id))
            elif qa["decision"] == "fail":
                conn.execute("UPDATE sys_tasks SET status='rework_required',qa_status='failed',retry_count=MIN(retry_count+1,2),updated_at=? WHERE id=?", (stamp, task_id))
                conn.execute("UPDATE sys_task_execution_results SET review_status='revision_requested',review_comment=?,reviewed_at=? WHERE execution_id=? AND review_status='pending'", (qa["summary"], stamp, specialist_execution_id))
            else:
                conn.execute("UPDATE sys_tasks SET status='under_review',qa_status='in_progress',updated_at=? WHERE id=?", (stamp, task_id))
            _refresh_project_orchestration_context(conn, project_id)
        return {**qa, "qa_execution_id": qa_execution_id, "qa_job_id": qa_job_id, "reviewer_agent_id": reviewer["id"]}
    except Exception as exc:
        logger.exception("Independent Task QA failed for task %s", task_id)
        stamp = now_iso()
        with connect() as conn:
            conn.execute("UPDATE sys_task_execution_jobs SET status='failed',completed_at=?,error_message=? WHERE id=?", (stamp, str(exc), qa_job_id))
            conn.execute("UPDATE sys_agents SET status='available',updated_at=? WHERE id=? AND status!='disabled'", (stamp, reviewer["id"]))
            conn.execute("UPDATE sys_tasks SET status='under_review',qa_status='in_progress',updated_at=? WHERE id=?", (stamp, task_id))
            conn.execute("INSERT INTO sys_task_quality_reviews(id,project_id,task_id,execution_id,execution_job_id,reviewer_agent_id,test_level,status,summary,findings_json,evidence_json,created_at) VALUES(?,?,?,?,?,?,'task','blocked',?,?,?,?)",
                         (new_id(), project_id, task_id, specialist_execution_id, qa_job_id, reviewer["id"], f"QA execution failed: {exc}", "[]", "[]", stamp))
        return {"decision": "blocked", "summary": f"QA execution failed: {exc}", "qa_execution_id": qa_execution_id, "qa_job_id": qa_job_id}


_ARTIFACT_EXT = (".xlsx", ".csv", ".json", ".txt", ".md")
_ARTIFACT_NAME_RE = re.compile(r"([^\s/\\:*?\"<>|，。；、（）()\[\]]+\.(?:xlsx|csv|json|txt|md))\b", re.IGNORECASE)
# Filesystems store mtimes with limited precision; allow a small tolerance so a
# file written immediately after the job started is not rejected as "old".
_MTIME_TOLERANCE_SECONDS = 2.0


def _deliverable_file_names(deliverables_json: Any) -> list[str]:
    """Extract concrete file names (e.g. sales_report.xlsx) from a task's deliverables."""
    try:
        items = json.loads(deliverables_json or "[]") if isinstance(deliverables_json, str) else (deliverables_json or [])
    except (TypeError, json.JSONDecodeError):
        items = []
    if not isinstance(items, list):
        items = [items]
    names: list[str] = []
    for item in items:
        for match in _ARTIFACT_NAME_RE.findall(str(item)):
            name = Path(match).name
            if name and not name.startswith(".") and name not in names:
                names.append(name)
    return names


def _project_artifact_dir(project_id: str) -> Path:
    return get_agent_workspace() / "workspaces" / str(project_id) / "artifacts"


def _verify_deliverables(project_id: str, task_row: Any, started_at_ts: float) -> tuple[list[Path], list[str]]:
    """Return (found_paths, missing_names) for file deliverables produced by this job.

    A file only counts when it exists in workspaces/{project_id}/artifacts, is
    non-empty and was modified after this job started (old files cannot be
    passed off as new output).
    """
    names = _deliverable_file_names(task_row["deliverables_json"] if "deliverables_json" in task_row.keys() else "[]")
    art_dir = _project_artifact_dir(project_id)
    found: list[Path] = []
    missing: list[str] = []
    for name in names:
        path = art_dir / name
        try:
            stat = path.stat() if path.is_file() else None
        except OSError:
            stat = None
        if stat and stat.st_size > 0 and stat.st_mtime >= started_at_ts - _MTIME_TOLERANCE_SECONDS:
            found.append(path)
        else:
            missing.append(name)
    return found, missing


def _ensure_artifact_workspace(conn, project_id: str) -> str:
    """sys_artifacts.workspace_id is NOT NULL; reuse or create the project's artifact workspace row."""
    art_dir = _project_artifact_dir(project_id)
    row = conn.execute("SELECT workspace_id FROM sys_workspaces WHERE project_id=? AND root_path=? ORDER BY created_at LIMIT 1", (project_id, str(art_dir))).fetchone()
    if row:
        return str(row["workspace_id"])
    workspace_id, stamp = new_id(), now_iso()
    conn.execute(
        "INSERT INTO sys_workspaces(workspace_id,workspace_type,project_id,chat_id,name,root_path,status,expires_at,created_at,updated_at) VALUES(?,?,?,?,?,?,'in_progress',NULL,?,?)",
        (workspace_id, "project", project_id, None, "Task artifacts", str(art_dir), stamp, stamp),
    )
    return workspace_id


def _register_task_artifacts(conn, project_id: str, task_id: str, agent_db_id: str, paths: list[Path]) -> list[str]:
    """Insert produced files into sys_artifacts (status='validated') so downstream tasks and QA can see them."""
    if not paths:
        return []
    workspace_id = _ensure_artifact_workspace(conn, project_id)
    artifact_ids: list[str] = []
    for path in paths:
        hasher = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                hasher.update(chunk)
        stat = path.stat()
        name = path.name
        previous = conn.execute("SELECT artifact_id,version FROM sys_artifacts WHERE workspace_id=? AND artifact_name=? ORDER BY version DESC LIMIT 1", (workspace_id, name)).fetchone()
        artifact_id, stamp = new_id(), now_iso()
        conn.execute(
            """INSERT INTO sys_artifacts(artifact_id,workspace_id,project_id,task_id,agent_id,artifact_name,artifact_type,mime_type,file_path,file_size,checksum,version,status,source_artifact_id,created_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'validated',?,?)""",
            (artifact_id, workspace_id, project_id, task_id, agent_db_id, name, path.suffix.lstrip(".").lower() or "file",
             mimetypes.guess_type(name)[0] or "application/octet-stream", str(path), stat.st_size, hasher.hexdigest(),
             int(previous["version"]) + 1 if previous else 1, previous["artifact_id"] if previous else None, stamp),
        )
        artifact_ids.append(artifact_id)
    return artifact_ids


def _agent_registry() -> AgentRegistry:
    return AgentRegistry(config_path=get_specialist_agents_path())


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


# Legacy Task Plans often contain descriptive capability labels rather than the
# canonical capability IDs consumed by AgentRegistry. Translate only known,
# semantically equivalent labels; unknown requirements remain unresolved.
_CAPABILITY_ALIASES = {
    "data_generation": "data_export",
    "random_number": "data_export",
    "data_aggregation": "data_analysis",
    "calculation": "data_analysis",
    "ranking": "data_analysis",
    "excel_creation": "excel_processing",
    "openpyxl": "excel_processing",
    "excel_write": "excel_processing",
    "data_validation": "quality_assurance",
    "quality_check": "quality_assurance",
    "file_validation": "quality_assurance",
    "excel_inspect": "quality_assurance",
    "final_review": "quality_assurance",
    "python": "python_execution",
    "python_run": "python_execution",
    "code_execution": "python_execution",
    "data_processing": "python_execution",
}


def _canonical_task_capabilities(values: set[str]) -> set[str]:
    return {_CAPABILITY_ALIASES.get(value, value) for value in values}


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
            if row["execution_job_id"]:
                conn.execute("UPDATE sys_task_execution_jobs SET status='interrupted',completed_at=?,error_message='Process interrupted; transcript and checkpoint retained for audit and retry planning.' WHERE id=?", (stamp, row["execution_job_id"]))
                conn.execute("INSERT INTO sys_task_execution_checkpoints(id,execution_job_id,checkpoint_type,state_json,created_at) VALUES(?,?,?,?,?)",
                             (new_id(), row["execution_job_id"], "interrupted", json.dumps({"task_id": row["task_id"], "next_status": task_status, "retry_count": min(next_retry, 2)}, ensure_ascii=False), stamp))
            conn.execute("UPDATE sys_tasks SET status=?,retry_count=?,updated_at=? WHERE id=?", (task_status, min(next_retry, 2), stamp, row["task_id"]))
            if row["agent_id"]:
                conn.execute("UPDATE sys_agents SET status='available',updated_at=? WHERE id=? AND status!='disabled'", (stamp, row["agent_id"]))
            conn.execute("INSERT INTO sys_activity_logs(id,project_id,task_id,agent_id,actor_type,action,details_json,created_at) VALUES(?,?,?,?,'system','task.execution_interrupted',?,?)", (new_id(), row["project_id"], row["task_id"], row["agent_id"], json.dumps({"execution_id": row["id"], "task_status": task_status, "retry_count": min(next_retry, 2)}), stamp))
            recovered += 1
            blocked += int(terminal)
    return {"recovered": recovered, "blocked": blocked}


def _activate_initial_prompt_if_needed(project_id: str, *, source: str) -> None:
    """Activate only a never-before-activated initial P4 baseline; later edits remain governed."""
    try:
        prompt_before = get_project_prompt(project_id)
        if not prompt_before.get("active_version") and prompt_before.get("status") == "pending_review":
            activated = activate_initial_project_prompt(project_id)
            with connect() as conn:
                _workflow_event_for_project(conn, project_id, "project.prompt.initial_activated", {
                    "active_version": activated.get("active_version"),
                    "source": source,
                })
    except (OSError, ValueError) as exc:
        raise HTTPException(409, f"Initial Project Prompt (P4) could not be activated: {exc}") from exc


def execution_overview(project_id: str) -> dict[str, Any]:
    with connect() as conn:
        project = _require_project(conn, project_id)
    _activate_initial_prompt_if_needed(project_id, source="execution_overview")

    with connect() as conn:
        project = _require_project(conn, project_id)
        lifecycle = conn.execute("SELECT lifecycle_status FROM sys_project_lifecycle WHERE project_id=?", (project_id,)).fetchone()
        counts = {row["status"]: row["n"] for row in conn.execute("SELECT status,COUNT(*) AS n FROM sys_tasks WHERE project_id=? GROUP BY status", (project_id,)).fetchall()}
        total = sum(counts.values())
        completed = counts.get("completed", 0)
        active_run = conn.execute("SELECT * FROM sys_project_execution_runs WHERE project_id=? AND status='active' ORDER BY started_at DESC LIMIT 1", (project_id,)).fetchone()
        latest_run = conn.execute("SELECT * FROM sys_project_execution_runs WHERE project_id=? ORDER BY started_at DESC LIMIT 1", (project_id,)).fetchone()
        recent = conn.execute("""SELECT e.id AS execution_id,e.task_id,e.agent_id,e.attempt_number,e.execution_status,e.started_at,e.completed_at,e.error_message,r.id AS result_id,r.review_status,r.result_text,r.review_comment
            FROM sys_task_executions e LEFT JOIN sys_task_execution_results r ON r.execution_id=e.id
            JOIN sys_tasks t ON t.id=e.task_id WHERE t.project_id=? ORDER BY e.started_at DESC LIMIT 30""", (project_id,)).fetchall()
        qa_reviews = conn.execute("SELECT q.*,a.name AS reviewer_name,a.role AS reviewer_role FROM sys_task_quality_reviews q LEFT JOIN sys_agents a ON a.id=q.reviewer_agent_id WHERE q.project_id=? ORDER BY q.created_at DESC LIMIT 100", (project_id,)).fetchall()
        qa_counts = {row["qa_status"]: row["n"] for row in conn.execute("SELECT qa_status,COUNT(*) AS n FROM sys_tasks WHERE project_id=? GROUP BY qa_status", (project_id,)).fetchall()}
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
        "latest_run": dict(latest_run) if latest_run else None,
        "task_counts": counts, "task_total": total, "completed_tasks": completed,
        "progress_percent": round(completed / total * 100, 1) if total else 0,
        "ready_tasks": ready, "recent_executions": [dict(row) for row in recent],
        "qa_reviews": [{**dict(row), "findings": json.loads(row["findings_json"] or "[]"), "evidence": json.loads(row["evidence_json"] or "[]")} for row in qa_reviews], "qa_counts": qa_counts,
        "execution_mode": "single_model_serial",
        "dispatch_worker_running": bool(_execution_workers.get(project_id) and not _execution_workers[project_id].done()),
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
    qa_retry_pending = 0
    with connect() as conn:
        _require_project(conn, project_id)
        existing = conn.execute("SELECT * FROM sys_workflow_runs WHERE project_id=? AND status IN ('active','waiting_approval','waiting_review') ORDER BY created_at DESC LIMIT 1", (project_id,)).fetchone()
        if existing:
            workflow_id = existing["id"]
            if existing["status"] == "waiting_review":
                pending_qa = int(conn.execute(
                    "SELECT COUNT(*) FROM sys_tasks WHERE project_id=? AND status='under_review' AND qa_required=1 AND qa_status IN ('pending','in_progress')",
                    (project_id,),
                ).fetchone()[0])
                if pending_qa:
                    # Re-run independent QA in the background rather than leaving the
                    # Task stuck under review; the worker reviews pending Tasks first.
                    stamp = now_iso()
                    conn.execute("UPDATE sys_workflow_runs SET status='active',current_step='task_qa_retry',updated_at=?,conversation_id=COALESCE(conversation_id,?) WHERE id=?", (stamp, conversation_id, workflow_id))
                    conn.execute("UPDATE sys_project_execution_runs SET status='active' WHERE project_id=? AND status='paused'", (project_id,))
                    _workflow_event(conn, workflow_id, "workflow.task_qa_retry", {"pending_qa_tasks": pending_qa}, "user")
                    qa_retry_pending = pending_qa
            conn.execute("UPDATE sys_workflow_runs SET status='active',updated_at=?,conversation_id=COALESCE(conversation_id,?),completed_at=NULL WHERE id=?", (now_iso(), conversation_id, workflow_id))
            _workflow_event(conn, workflow_id, "workflow.resumed", {"source": "user_request", "previous_status": existing["status"]}, "user")
            resumed = True
        else:
            workflow_id = new_id(); stamp = now_iso()
            conn.execute("INSERT INTO sys_workflow_runs(id,project_id,conversation_id,status,current_step,initiated_by,request_summary,state_json,created_at,updated_at) VALUES(?,?,?,'active','project_execution_start','main_agent',?,'{}',?,?)", (workflow_id, project_id, conversation_id, request_summary, stamp, stamp))
            _workflow_event(conn, workflow_id, "workflow.started", {"request_summary": request_summary}, "user")
            _workflow_step(conn, workflow_id, "validate_governance", 10, "running")
            _workflow_step(conn, workflow_id, "project_execution_start", 20, "running")
            resumed = False
    if qa_retry_pending:
        with connect() as conn:
            run_active = conn.execute("SELECT 1 FROM sys_project_execution_runs WHERE project_id=? AND status='active' LIMIT 1", (project_id,)).fetchone()
        if run_active:
            scheduled = _schedule_execution_worker(project_id)
            return {"success": True, "resumed": True, "workflow": workflow_snapshot(project_id), "next_action": "task_qa_retry_queued",
                    "pending_qa_tasks": qa_retry_pending, "worker_scheduled": scheduled,
                    "message": "Independent QA is being re-run in the background for Tasks whose Specialist work already succeeded."}
    try:
        result = await start_project_execution(project_id, reassign_all=bool(payload.get("reassign_all")))
        first_dispatch = result.get("first_dispatch") or {}
        next_action = str(result.get("next_action") or first_dispatch.get("next_action") or "continue_project_execution")
        if next_action == "review_result":
            status, step = "waiting_review", "specialist_result_review"
        elif first_dispatch.get("queued"):
            status, step = "active", "specialist_dispatch_queued"
        elif first_dispatch.get("advanced") is False and first_dispatch.get("reason"):
            status, step = "active", "initial_task_plan_required" if next_action == "generate_initial_task_plan" else "awaiting_ready_task_or_assignment"
        elif result.get("success"):
            status, step = "active", "project_execution"
        else:
            status, step = "failed", "project_execution"
        with connect() as conn:
            _workflow_step(conn, workflow_id, "validate_governance", 10, "completed", {"authorised": True})
            _workflow_step(conn, workflow_id, "project_execution_start", 20, "completed", {"already_running": result.get("already_running"), "execution_run_id": (result.get("run") or {}).get("id")})
            _workflow_step(conn, workflow_id, "specialist_dispatch", 30, "running" if first_dispatch.get("queued") else ("completed" if first_dispatch.get("advanced") else "skipped"), first_dispatch)
            conn.execute("UPDATE sys_workflow_runs SET execution_run_id=?,status=?,current_step=?,state_json=?,updated_at=?,completed_at=? WHERE id=?",
                         ((result.get("run") or {}).get("id"), status, step, json.dumps({"last_result": result}, ensure_ascii=False, default=str), now_iso(), now_iso() if status in {"completed", "failed"} else None, workflow_id))
            _workflow_event(conn, workflow_id, "workflow.advanced", {"status": status, "next_action": next_action, "first_dispatch": first_dispatch})
        return {"success": bool(result.get("success")), "resumed": resumed, "workflow": workflow_snapshot(project_id), "execution": result, "next_action": next_action, "data_readiness": resource_preflight, "data_readiness_warning": "Some declared external data requirements or resource bindings are incomplete. Only tasks that genuinely depend on those resources should wait; independent and synthetic-data tasks may continue." if resource_preflight.get("status") in {"missing", "partial"} else None}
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


def _workflow_event_for_project(conn, project_id: str, event_type: str, details: dict[str, Any]) -> None:
    """Record a governance event even before a persistent workflow run exists."""
    conn.execute(
        "INSERT INTO sys_activity_logs(id,project_id,actor_type,action,details_json,created_at) VALUES(?,?, 'user',?,?,?)",
        (new_id(), project_id, event_type, json.dumps(details, ensure_ascii=False, default=str), now_iso()),
    )


def _refresh_project_orchestration_context(conn, project_id: str) -> None:
    """Refresh Main Agent's bounded project snapshot without copying Task transcripts."""
    project = conn.execute("SELECT name FROM sys_projects WHERE id=?", (project_id,)).fetchone()
    if not project:
        return
    latest = conn.execute("SELECT id,version,status FROM sys_project_plan_versions WHERE project_id=? AND plan_type='task_plan' ORDER BY version DESC LIMIT 1", (project_id,)).fetchone()
    tasks = [dict(row) for row in conn.execute("SELECT id,name,status,priority FROM sys_tasks WHERE project_id=? ORDER BY created_at,id", (project_id,)).fetchall()]
    assignments = [dict(row) for row in conn.execute("""
        SELECT a.task_id,a.agent_id,ag.name AS agent_name
        FROM sys_task_assignments a JOIN sys_tasks t ON t.id=a.task_id
        LEFT JOIN sys_agents ag ON ag.id=a.agent_id
        WHERE t.project_id=? AND a.assignment_type='primary' AND a.unassigned_at IS NULL
        ORDER BY a.assigned_at DESC
    """, (project_id,)).fetchall()]
    dependency_count = int(conn.execute("SELECT COUNT(*) FROM sys_task_dependencies d JOIN sys_tasks t ON t.id=d.task_id WHERE t.project_id=?", (project_id,)).fetchone()[0])
    row = conn.execute("SELECT id FROM sys_project_orchestration_contexts WHERE project_id=? ORDER BY context_version DESC LIMIT 1", (project_id,)).fetchone()
    stamp = now_iso()
    if row:
        context_id = row["id"]
    else:
        version = int(conn.execute("SELECT COALESCE(MAX(context_version),0)+1 FROM sys_project_orchestration_contexts WHERE project_id=?", (project_id,)).fetchone()[0])
        context_id = new_id()
        conn.execute("INSERT INTO sys_project_orchestration_contexts(id,project_id,context_version,created_at,updated_at) VALUES(?,?,?,?,?)", (context_id, project_id, version, stamp, stamp))
    snapshot = {
        "project_id": project_id, "project_name": project["name"],
        "task_plan": dict(latest) if latest else None,
        "tasks": tasks, "assignments": assignments,
        "dependency_count": dependency_count, "execution_mode": "serial",
        "orchestration_policy": "Main Agent owns project decisions; each Specialist Task runs in an isolated context; Task handoff is through explicit dependencies and artifacts only.",
    }
    conn.execute("UPDATE sys_project_orchestration_contexts SET context_summary_json=?,updated_at=? WHERE id=?", (json.dumps(snapshot, ensure_ascii=False), stamp, context_id))


def get_project_orchestration_context(project_id: str) -> dict[str, Any]:
    """Return Main Agent's bounded Project state, never Chat or Specialist transcripts."""
    with connect() as conn:
        _require_project(conn, project_id)
        # Rebuild from authoritative Project tables on read so Main Agent never
        # plans against a stale snapshot after an out-of-band plan/task update.
        _refresh_project_orchestration_context(conn, project_id)
        row = conn.execute("SELECT * FROM sys_project_orchestration_contexts WHERE project_id=? ORDER BY context_version DESC LIMIT 1", (project_id,)).fetchone()
        return {
            "project_id": project_id,
            "context_id": row["id"] if row else None,
            "context_version": row["context_version"] if row else None,
            "project_state": json.loads(row["context_summary_json"] or "{}") if row else {},
            "decisions": json.loads(row["decisions_json"] or "[]") if row else [],
            "execution_state": _execution_state_for_main_agent(conn, project_id),
            "source_policy": "bounded persisted Project state only; excludes Project Chat history and all Specialist Task transcripts",
        }


def _execution_state_for_main_agent(conn, project_id: str) -> dict[str, Any]:
    """Tell Main Agent whether anything is actually running and what to do next.

    Task status alone is misleading: a Task that is ``under_review`` may be
    waiting for a QA verdict that will never come because the worker paused.
    Without this the model told the user "Data Analyst is processing" while
    nothing was running, and never resumed execution.
    """
    run = conn.execute("SELECT status,summary FROM sys_project_execution_runs WHERE project_id=? ORDER BY started_at DESC LIMIT 1", (project_id,)).fetchone()
    workflow = conn.execute("SELECT status,current_step,state_json FROM sys_workflow_runs WHERE project_id=? ORDER BY created_at DESC LIMIT 1", (project_id,)).fetchone()
    counts = {r["status"]: int(r["n"]) for r in conn.execute("SELECT status,COUNT(*) AS n FROM sys_tasks WHERE project_id=? GROUP BY status", (project_id,)).fetchall()}
    pending_qa = int(conn.execute(
        "SELECT COUNT(*) FROM sys_tasks WHERE project_id=? AND status='under_review' AND qa_required=1 AND qa_status IN ('pending','in_progress')",
        (project_id,),
    ).fetchone()[0])
    worker = _execution_workers.get(project_id)
    worker_running = bool(worker and not worker.done())
    reason = ""
    if workflow:
        try:
            reason = str((json.loads(workflow["state_json"] or "{}") or {}).get("reason") or "")[:500]
        except (TypeError, json.JSONDecodeError):
            reason = ""
    total = sum(counts.values())
    done = counts.get("completed", 0) + counts.get("cancelled", 0)
    if worker_running:
        state, hint = "running", "Execution is running in the background right now. Do not start it again; tell the user it is in progress and results will be posted to this chat."
    elif total and done == total:
        state, hint = "completed", "All Tasks are complete. Summarise the outcome; do not restart execution."
    elif run and run["status"] in {"paused", "failed"} or (workflow and workflow["status"] in {"paused", "waiting_review", "failed"}) or pending_qa:
        state = "paused"
        hint = ("Nothing is running: execution is paused" + (f" ({reason})" if reason else "") + ". "
                "If the user asks to continue/resume/proceed (in any language), call start_or_resume_project_execution once. "
                "It re-runs pending QA without redoing finished Specialist work. Do not claim a Specialist is working.")
    elif not run:
        state, hint = "not_started", "Execution has not started. Call start_or_resume_project_execution when the user wants to begin."
    else:
        state, hint = "idle", "No worker is running. If the user wants progress, call start_or_resume_project_execution once."
    return {
        "state": state,
        "worker_running": worker_running,
        "run_status": run["status"] if run else None,
        "workflow_status": workflow["status"] if workflow else None,
        "workflow_step": workflow["current_step"] if workflow else None,
        "pause_reason": reason or None,
        "tasks_total": total,
        "tasks_completed": done,
        "tasks_waiting_for_qa": pending_qa,
        "next_step_for_main_agent": hint,
    }


def _project_has_tasks(project_id: str) -> bool:
    with connect() as conn:
        return bool(conn.execute("SELECT 1 FROM sys_tasks WHERE project_id=? LIMIT 1", (project_id,)).fetchone())


def _auto_approve_initial_task_plan(conn, project_id: str) -> dict[str, Any] | None:
    """Execution-start authorization covers the first baseline Task Plan only."""
    rows = conn.execute(
        "SELECT id,version,status FROM sys_project_plan_versions WHERE project_id=? AND plan_type='task_plan' ORDER BY version",
        (project_id,),
    ).fetchall()
    if len(rows) != 1 or int(rows[0]["version"]) != 1 or rows[0]["status"] not in {"draft", "pending_approval"}:
        return None
    snapshot = conn.execute("SELECT snapshot_json FROM sys_project_plan_versions WHERE id=?", (rows[0]["id"],)).fetchone()
    try:
        tasks = json.loads(snapshot["snapshot_json"] or "{}").get("tasks") or []
    except (TypeError, json.JSONDecodeError):
        tasks = []
    if not tasks:
        return None
    stamp = now_iso()
    conn.execute("UPDATE sys_project_plan_versions SET status='approved',approved_at=? WHERE id=?", (stamp, rows[0]["id"]))
    conn.execute("UPDATE sys_plan_change_logs SET approval_status='approved' WHERE plan_version_id=? AND approval_status='pending'", (rows[0]["id"],))
    conn.execute(
        "INSERT INTO sys_activity_logs(id,project_id,actor_type,action,details_json,created_at) VALUES(?,?, 'main_agent','task_plan.auto_approved',?,?)",
        (new_id(), project_id, json.dumps({"version_id": rows[0]["id"], "version": 1, "basis": "explicit_project_execution_start_authorization"}), stamp),
    )
    return {"version_id": rows[0]["id"], "version": 1, "status": "approved"}


@router.post("/projects/{project_id}/execution/start")
async def start_project_execution(project_id: str, reassign_all: bool = False):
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
    # The explicit start command is the authorization event for the initial P4
    # baseline too. Previously this activation only happened as a side effect of
    # opening the Execution page (execution_overview), so starting from chat
    # failed with "An active Project Prompt (P4) is required".
    _activate_initial_prompt_if_needed(project_id, source="explicit_project_execution_request")
    if not is_project_execution_authorized(project_id):
        raise HTTPException(409, "An active Project Prompt (P4) is required before execution can start.")

    with connect() as conn:
        _auto_approve_initial_task_plan(conn, project_id)
        project = _require_project(conn, project_id)
        # Always initialise the timestamp: existing orchestration contexts take the
        # other branch, but the same timestamp is used by the snapshot update below.
        context_stamp = now_iso()
        orchestration_context = conn.execute("SELECT id FROM sys_project_orchestration_contexts WHERE project_id=? ORDER BY context_version DESC LIMIT 1", (project_id,)).fetchone()
        if not orchestration_context:
            context_version = int(conn.execute("SELECT COALESCE(MAX(context_version),0)+1 FROM sys_project_orchestration_contexts WHERE project_id=?", (project_id,)).fetchone()[0])
            orchestration_context_id = new_id()
            conn.execute("INSERT INTO sys_project_orchestration_contexts(id,project_id,context_version,context_summary_json,decisions_json,created_at,updated_at) VALUES(?,?,?,'{}','[]',?,?)",
                         (orchestration_context_id, project_id, context_version, context_stamp, context_stamp))
        else:
            orchestration_context_id = orchestration_context["id"]
        task_rows = conn.execute("SELECT id,name,status,priority FROM sys_tasks WHERE project_id=? ORDER BY created_at,id", (project_id,)).fetchall()
        dependency_count = int(conn.execute("SELECT COUNT(*) FROM sys_task_dependencies d JOIN sys_tasks t ON t.id=d.task_id WHERE t.project_id=?", (project_id,)).fetchone()[0])
        latest_plan = conn.execute("SELECT version,status FROM sys_project_plan_versions WHERE project_id=? AND plan_type='task_plan' ORDER BY version DESC LIMIT 1", (project_id,)).fetchone()
        orchestration_snapshot = {
            "project_id": project_id,
            "project_name": project["name"],
            "task_plan": dict(latest_plan) if latest_plan else None,
            "tasks": [dict(row) for row in task_rows],
            "dependency_count": dependency_count,
            "execution_mode": "serial",
            "orchestration_policy": "Main Agent owns project decisions; each Specialist Task runs in an isolated context; Task handoff is through explicit dependencies and artifacts only.",
        }
        conn.execute("UPDATE sys_project_orchestration_contexts SET context_summary_json=?,updated_at=? WHERE id=?",
                     (json.dumps(orchestration_snapshot, ensure_ascii=False), context_stamp, orchestration_context_id))
        active = conn.execute("SELECT * FROM sys_project_execution_runs WHERE project_id=? AND status='active' ORDER BY started_at DESC LIMIT 1", (project_id,)).fetchone()
        live_worker = _execution_workers.get(project_id)
        if active and (live_worker is None or live_worker.done()):
            # An Active DB row is not proof of a live worker. Retire it before creating
            # a new run; preserve the historical row and its execution evidence.
            stale_stamp = now_iso()
            conn.execute("UPDATE sys_project_execution_runs SET status='failed',completed_at=?,summary='Recovered stale Active Run: no live in-process worker was registered.' WHERE id=? AND status='active'", (stale_stamp, active["id"]))
            conn.execute("UPDATE sys_workflow_runs SET status='failed',current_step='stale_run_recovered',updated_at=?,completed_at=? WHERE project_id=? AND status='active'", (stale_stamp, stale_stamp, project_id))
            conn.execute("INSERT INTO sys_activity_logs(id,project_id,actor_type,action,details_json,created_at) VALUES(?,?, 'system','project.execution_stale_run_recovered',?,?)", (new_id(), project_id, json.dumps({"stale_run_id": active["id"], "reason": "no_live_in_process_worker"}), stale_stamp))
            active = None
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

    # Assignment is deterministic and fast. Specialist model inference runs in a
    # background worker so the Main Agent tool request never waits for a long LLM call.
    assignment_result = plan_task_assignments(
        project_id, AssignmentPlanPayload(overwrite_existing=bool(reassign_all))
    )
    # Defer worker creation until this request turn yields. The workflow wrapper
    # can persist its queued state first, avoiding a fast-worker status race.
    asyncio.get_running_loop().call_soon(_schedule_execution_worker, project_id)
    worker_scheduled = True
    first_dispatch = {
        "advanced": False, "queued": True,
        "reason": "Project execution has been queued. Specialist dispatch is running asynchronously.",
        "worker_scheduled": worker_scheduled,
    }
    return {
        "success": True, "already_running": already_running, "run": run,
        "assignment": assignment_result, "first_dispatch": first_dispatch,
        "next_action": "continue_project_execution" if _project_has_tasks(project_id) else "generate_initial_task_plan",
        "dispatch_status": "queued",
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
            canonical_required = _canonical_task_capabilities(required)
            required_tools = set(json.loads(task["required_tools_json"] or "[]"))
            candidates = []
            for agent in specialists:
                caps = set(agent.get("capabilities") or [])
                tools = set(agent.get("effective_tools") or [])
                if canonical_required.issubset(caps) and required_tools.issubset(tools):
                    candidates.append(agent)
            if not candidates and (required or required_tools):
                unresolved.append({"task_id": task["id"], "task_name": task["name"], "required_capabilities": sorted(required), "canonical_capabilities": sorted(canonical_required), "required_tools": sorted(required_tools), "reason": "No enabled configured Specialist satisfies all declared requirements after known legacy capability aliases were normalised."}); continue
            if not candidates:
                candidates = specialists
            if not candidates:
                unresolved.append({"task_id": task["id"], "task_name": task["name"], "reason": "No enabled Specialist Agent with a configured model."}); continue
            # Deterministic best-fit: prefer the agent covering the most declared capabilities/tools, then stable ID order.
            chosen = sorted(candidates, key=lambda a: (-len(canonical_required.intersection(set(a.get("capabilities") or []))) - len(required_tools.intersection(set(a.get("effective_tools") or []))), a["agent_id"]))[0]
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
            conn.execute("INSERT INTO sys_activity_logs(id,project_id,task_id,agent_id,actor_type,action,details_json,created_at) VALUES(?,?,?,?,'main_agent','task.auto_assigned',?,?)", (new_id(), project_id, task["id"], db_agent["id"], json.dumps({"runtime_agent_id": agent_id, "capabilities": sorted(required), "canonical_capabilities": sorted(canonical_required), "tools": sorted(required_tools)}), stamp))
            assigned.append({"task_id": task["id"], "agent_id": agent_id, "agent_name": chosen.get("display_name"), "status": "assigned"})
        _refresh_project_orchestration_context(conn, project_id)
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
        # A QA Agent's assigned work is itself an independent QA activity; do not
        # require that same QA role to review its own result a second time.
        if runtime_agent_id == "qa_agent" and int(task["qa_required"] or 0):
            conn.execute("UPDATE sys_tasks SET qa_required=0,qa_status='not_required',updated_at=? WHERE id=?", (now_iso(), task_id))
            task = conn.execute("SELECT * FROM sys_tasks WHERE id=?", (task_id,)).fetchone()
        agent_row = conn.execute("SELECT name FROM sys_agents WHERE id=? AND status!='disabled'", (agent_db_id,)).fetchone()
        if not agent_row:
            raise HTTPException(409, "Assigned Specialist is missing or disabled in the project database.")
        stamp = now_iso(); execution_id = new_id()
        context_version = int(conn.execute("SELECT COALESCE(MAX(context_version),0)+1 FROM sys_task_execution_contexts WHERE task_id=?", (task_id,)).fetchone()[0])
        context_id = new_id()
        execution_job_id = new_id()
        task_context_payload = {
            "project_id": project_id,
            "task_id": task_id,
            "task": dict(task),
            "resource_bindings": [],
            "context_policy": "isolated_task_context; no Project Chat transcript; project prompt is shared read-only",
        }
        conn.execute("INSERT INTO sys_task_execution_contexts(id,project_id,task_id,execution_id,context_version,context_payload_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                     (context_id, project_id, task_id, execution_id, context_version, json.dumps(task_context_payload, ensure_ascii=False, default=str), stamp, stamp))
        conn.execute("INSERT INTO sys_task_execution_jobs(id,project_id,task_id,execution_id,context_id,assigned_agent_id,status,execution_mode,attempt_number,created_at,started_at) VALUES(?,?,?,?,?,?,'running','serial',?,?,?)",
                     (execution_job_id, project_id, task_id, execution_id, context_id, agent_db_id, attempt, stamp, stamp))
        conn.execute("INSERT INTO sys_task_executions(id,task_id,agent_id,attempt_number,execution_status,started_at,execution_job_id,context_id) VALUES(?,?,?,?,'running',?,?,?)",
                     (execution_id, task_id, agent_db_id, attempt, stamp, execution_job_id, context_id))
        conn.execute("UPDATE sys_task_execution_contexts SET context_payload_json=?,updated_at=? WHERE id=?",
                     (json.dumps({**task_context_payload, "resource_bindings": []}, ensure_ascii=False, default=str), stamp, context_id))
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
        dependency_artifacts = [dict(row) for row in conn.execute('''
            SELECT a.artifact_id,a.artifact_name,a.artifact_type,a.mime_type,a.file_path,a.checksum,a.version,a.status,a.task_id
            FROM sys_task_dependencies d
            JOIN sys_artifacts a ON a.task_id=d.depends_on_task_id
            WHERE d.task_id=? AND a.status IN ('validated','approved','delivered')
            ORDER BY a.created_at DESC
        ''', (task_id,)).fetchall()]
        # A2: on a retry, tell the model why the previous attempt failed so it
        # does not repeat the same mistake (specialist failure or QA rejection).
        previous_attempt_error = ""
        if attempt > 1:
            last_failed = conn.execute(
                "SELECT error_message FROM sys_task_execution_jobs WHERE task_id=? AND id!=? AND status='failed' AND COALESCE(error_message,'')!='' ORDER BY created_at DESC LIMIT 1",
                (task_id, execution_job_id),
            ).fetchone()
            last_qa = conn.execute(
                "SELECT summary,findings_json FROM sys_task_quality_reviews WHERE task_id=? AND status='failed' ORDER BY created_at DESC LIMIT 1",
                (task_id,),
            ).fetchone()
            parts = []
            if last_failed:
                parts.append(str(last_failed["error_message"]))
            if last_qa:
                parts.append("QA rejected the previous result: " + str(last_qa["summary"] or "") + " " + str(last_qa["findings_json"] or ""))
            previous_attempt_error = "\n".join(parts)[:2000]
        context_payload = {"project_id": project_id, "task_id": task_id, "task": task_snapshot,
                           "resource_bindings": task_resources, "dependency_artifacts": dependency_artifacts,
                           "context_policy": "isolated_task_context; no Project Chat transcript; project prompt is shared read-only"}
        if previous_attempt_error:
            context_payload["previous_attempt_error"] = previous_attempt_error
        conn.execute("UPDATE sys_task_execution_contexts SET context_payload_json=?,updated_at=? WHERE id=?",
                     (json.dumps(context_payload, ensure_ascii=False, default=str), now_iso(), context_id))
        conn.execute("UPDATE sys_task_execution_jobs SET input_artifacts_json=? WHERE id=?",
                     (json.dumps([item["artifact_id"] for item in dependency_artifacts], ensure_ascii=False), execution_job_id))
    job_started_ts = time.time()
    registry = _agent_registry()
    runtime = AgentRuntime(os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1"), os.getenv("OLLAMA_MODEL", "qwen3:1.7b"))
    dispatcher = AgentDispatcher(registry, runtime, AgentResultManager())
    agent = registry.get(runtime_agent_id)
    if not agent or not agent.enabled or not agent.model:
        result = {"success": False, "error": "Assigned Specialist is unavailable, disabled, or has no configured model."}
    else:
        context_data = {"project_id": project_id, "task_id": task_id, "task": task_snapshot, "completion_criteria": task_snapshot.get("completion_criteria", ""), "resources": task_resources, "dependency_artifacts": dependency_artifacts, "resource_policy": "Use only resources marked usable. Apply the active Project Prompt data window and processing policy. The selection object contains task-specific filters; do not invent or widen filters.", "context_isolation": "Do not request or load Project Chat history or another Task's transcript. Use only this Task's prompt, assigned inputs, project-level read-only instructions and explicit dependency artifacts."}
        if previous_attempt_error:
            context_data["previous_attempt_error"] = previous_attempt_error
        context = "ISOLATED PROJECT TASK CONTEXT\n" + json.dumps(context_data, ensure_ascii=False, default=str)
        result = await dispatcher.dispatch(agent_id=runtime_agent_id, task=task_snapshot["name"] + "\n\n" + task_snapshot["description"] + "\n\nCompletion criteria: " + task_snapshot["completion_criteria"], context=context, project_id=project_id, task_id=task_id, execution_scope="project", execution_job_id=execution_job_id, context_id=context_id)
    # A1: completion is decided by the backend checking real files, not by the
    # Specialist returning some text. A written plan is not a deliverable.
    found_files, missing_files = _verify_deliverables(project_id, task_snapshot, job_started_ts)
    is_qa_task = runtime_agent_id == "qa_agent"
    if not is_qa_task and missing_files and result.get("success"):
        result = {**result, "success": False,
                  "error": f"缺少交付物：{', '.join(missing_files)}。输出方案不算完成，必须调用工具生成文件（保存到 artifacts/ 目录，文件名与交付物一致）。"}
    result["verified_deliverables"] = [path.name for path in found_files]
    result["missing_deliverables"] = missing_files
    stamp = now_iso(); success = bool(result.get("success")); result_text = str(result.get("content") or "")
    with connect() as conn:
        if success and found_files:
            _register_task_artifacts(conn, project_id, task_id, agent_db_id, found_files)
        execution_status = "succeeded" if success else "failed"
        conn.execute("UPDATE sys_task_executions SET execution_status=?,completed_at=?,error_message=?,result_summary=? WHERE id=?", (execution_status, stamp, str(result.get("error") or ""), result_text[:4000], execution_id))
        conn.execute("UPDATE sys_task_execution_jobs SET status=?,completed_at=?,result_summary=?,error_message=? WHERE id=?", ("succeeded" if success else "failed", stamp, result_text[:4000], str(result.get("error") or ""), execution_job_id))
        produced_artifacts = [row["artifact_id"] for row in conn.execute("SELECT artifact_id FROM sys_artifacts WHERE task_id=? AND project_id=? AND status!='archived' ORDER BY created_at", (task_id, project_id)).fetchall()]
        conn.execute("UPDATE sys_task_execution_jobs SET output_artifacts_json=? WHERE id=?", (json.dumps(produced_artifacts), execution_job_id))
        conn.execute("INSERT INTO sys_task_execution_checkpoints(id,execution_job_id,checkpoint_type,state_json,created_at) VALUES(?,?,?,?,?)",
                     (new_id(), execution_job_id, "specialist_result", json.dumps({"success": success, "task_status": "under_review" if success else "rework_required", "result_summary": result_text[:4000], "error": result.get("error")}, ensure_ascii=False), stamp))
        conn.execute("UPDATE sys_agents SET status='available',updated_at=? WHERE id=? AND status!='disabled'", (stamp, agent_db_id))
        if success:
            conn.execute("UPDATE sys_tasks SET status='under_review',output_summary=?,updated_at=? WHERE id=?", (result_text[:4000], stamp, task_id))
        else:
            next_status = "blocked" if attempt >= 3 else "rework_required"
            conn.execute("UPDATE sys_tasks SET status=?,retry_count=?,updated_at=? WHERE id=?", (next_status, min(attempt, 2), stamp, task_id))
        conn.execute("INSERT INTO sys_task_execution_results(id,execution_id,task_id,project_id,agent_id,dispatch_id,result_text,result_json,created_at) VALUES(?,?,?,?,?,?,?,?,?)", (new_id(), execution_id, task_id, project_id, agent_db_id, str(result.get("dispatch_id") or ""), result_text, json.dumps(result, ensure_ascii=False, default=str), stamp))
        conn.execute("INSERT INTO sys_activity_logs(id,project_id,task_id,agent_id,actor_type,action,details_json,created_at) VALUES(?,?,?,?,'main_agent',?,?,?)", (new_id(), project_id, task_id, agent_db_id, "task.execution_succeeded" if success else "task.execution_failed", json.dumps({"execution_id": execution_id, "error": result.get("error")}), stamp))
        _refresh_project_orchestration_context(conn, project_id)
    return {"success": success, "execution_id": execution_id, "execution_job_id": execution_job_id, "context_id": context_id, "task_id": task_id, "project_id": project_id, "agent_id": runtime_agent_id, "attempt": attempt, "task_status": "under_review" if success else "rework_required", "result": result}


def _auto_review_successful_task(task_id: str, execution_result: dict[str, Any]) -> dict[str, Any]:
    """Apply Main Agent's routine result check; keep invalid/empty results for review."""
    result_text = str(execution_result.get("result", {}).get("content") or "").strip()
    with connect() as conn:
        task = conn.execute("SELECT * FROM sys_tasks WHERE id=?", (task_id,)).fetchone()
        if not task:
            return {"accepted": False, "reason": "Task not found."}
        result = conn.execute(
            "SELECT * FROM sys_task_execution_results WHERE task_id=? AND review_status='pending' ORDER BY created_at DESC LIMIT 1",
            (task_id,),
        ).fetchone()
        if not result:
            return {"accepted": False, "reason": "No pending execution result exists."}
        if not task["completion_criteria"].strip() or not result_text:
            return {"accepted": False, "reason": "Completion criteria or Specialist output is empty; internal review is still required."}
        latest_job = conn.execute("SELECT j.status AS job_status,e.execution_status FROM sys_task_execution_jobs j LEFT JOIN sys_task_executions e ON e.execution_job_id=j.id WHERE j.task_id=? ORDER BY j.created_at DESC LIMIT 1", (task_id,)).fetchone()
        if latest_job and (latest_job["job_status"] != "succeeded" or latest_job["execution_status"] != "succeeded"):
            return {"accepted": False, "reason": f"Latest execution is {latest_job['execution_status']} / {latest_job['job_status']}; Task cannot be accepted."}
        if task["qa_required"]:
            conn.execute("UPDATE sys_tasks SET status='under_review',qa_status='pending',updated_at=? WHERE id=?", (now_iso(), task_id))
            return {"accepted": False, "reason": "Task execution succeeded. Independent Task-level QA is required before completion.", "qa_status": "pending", "task_status": "under_review"}
        stamp = now_iso()
        review_comment = "Automatically checked by Main Agent: Specialist dispatch succeeded, output is non-empty, and task completion criteria are recorded."
        conn.execute("UPDATE sys_task_execution_results SET review_status='accepted',review_comment=?,reviewed_at=? WHERE id=?", (review_comment, stamp, result["id"]))
        conn.execute("UPDATE sys_tasks SET status='completed',actual_completion=?,output_summary=?,updated_at=? WHERE id=?", (stamp, result_text[:4000], stamp, task_id))
        _refresh_project_orchestration_context(conn, task["project_id"])
        conn.execute(
            "INSERT INTO sys_activity_logs(id,project_id,task_id,agent_id,actor_type,action,details_json,created_at) VALUES(?,?,?,?,'main_agent','task.result_auto_accepted',?,?)",
            (new_id(), task["project_id"], task_id, result["agent_id"], json.dumps({"result_id": result["id"], "review_comment": review_comment}, ensure_ascii=False), stamp),
        )
        wf = conn.execute("SELECT id FROM sys_workflow_runs WHERE project_id=? AND status IN ('active','waiting_review') ORDER BY created_at DESC LIMIT 1", (task["project_id"],)).fetchone()
        if wf:
            _workflow_event(conn, wf["id"], "specialist.result_auto_reviewed", {"task_id": task_id, "decision": "accept"}, "main_agent")
    return {"accepted": True, "task_status": "completed", "review_status": "accepted"}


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
    if result.get("success"):
        review = _auto_review_successful_task(assigned["id"], result)
        return {
            "success": bool(review.get("accepted")), "advanced": True, "task_id": assigned["id"],
            "execution": result, "internal_review": review,
            "next_action": "continue_project_execution" if review.get("accepted") else "task_level_qa_required" if review.get("qa_status") == "pending" else "review_result",
        }
    return {"success": False, "advanced": True, "task_id": assigned["id"], "execution": result, "next_action": "resolve_execution_failure"}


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
            if task["qa_required"] and task["qa_status"] != "passed":
                raise HTTPException(409, "Required Task-level QA must pass before acceptance.")
            latest_job = conn.execute("SELECT j.status AS job_status,e.execution_status FROM sys_task_execution_jobs j LEFT JOIN sys_task_executions e ON e.execution_job_id=j.id WHERE j.task_id=? ORDER BY j.created_at DESC LIMIT 1", (task_id,)).fetchone()
            if latest_job and (latest_job["job_status"] != "succeeded" or latest_job["execution_status"] != "succeeded"):
                raise HTTPException(409, f"Latest execution is {latest_job['execution_status']} / {latest_job['job_status']}; Task cannot be accepted.")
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
        remaining = conn.execute("SELECT COUNT(*) FROM sys_tasks WHERE project_id=? AND (status NOT IN ('completed','cancelled') OR (qa_required=1 AND qa_status!='passed'))", (task["project_id"],)).fetchone()[0]
        if remaining == 0:
            conn.execute("UPDATE sys_project_execution_runs SET status='completed',completed_at=?,summary='All project tasks reached a terminal state.' WHERE project_id=? AND status='active'", (stamp, task["project_id"]))
            conn.execute("UPDATE sys_workflow_runs SET status='completed',current_step='delivery_check',completed_at=?,updated_at=? WHERE project_id=? AND status IN ('active','waiting_review')", (stamp, stamp, task["project_id"]))
        else:
            conn.execute("UPDATE sys_workflow_runs SET status='active',current_step='project_execution',updated_at=? WHERE project_id=? AND status='waiting_review'", (stamp, task["project_id"]))
        wf = conn.execute("SELECT id FROM sys_workflow_runs WHERE project_id=? AND status IN ('active','completed') ORDER BY created_at DESC LIMIT 1", (task["project_id"],)).fetchone()
        if wf:
            _workflow_event(conn, wf["id"], "specialist.result_reviewed", {"task_id": task_id, "decision": payload.decision, "task_status": new_status}, "main_agent")
    return {"success": True, "task_id": task_id, "task_status": new_status, "review_status": review_status}


class OpenFolderPayload(BaseModel):
    target: str = "artifacts"


@router.post("/projects/{project_id}/open-folder")
def open_project_folder(project_id: str, payload: OpenFolderPayload | None = None):
    """Reveal the Project's deliverables folder (or whole workspace) in the OS file manager.

    The path is derived from the Project id only; no client-supplied path is opened.
    LocalAgentUI runs on the user's own machine, so this opens Finder/Explorer there.
    """
    import subprocess
    import sys

    with connect() as conn:
        _require_project(conn, project_id)
    target = (payload.target if payload else "artifacts")
    folder = _project_workspace_dir(project_id) if target == "workspace" else _project_artifact_dir(project_id)
    folder.mkdir(parents=True, exist_ok=True)
    if os.getenv("LOCAL_AGENT_DISABLE_OPEN_FOLDER") == "1":
        return {"opened": False, "path": str(folder), "reason": "disabled"}
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", str(folder)])
        elif sys.platform.startswith("win"):
            os.startfile(str(folder))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(folder)])
    except Exception as exc:  # no desktop session, missing opener, etc.
        return {"opened": False, "path": str(folder), "reason": str(exc)}
    return {"opened": True, "path": str(folder)}


def project_execution_state(project_id: str) -> dict[str, Any]:
    """Live execution state for prompts and UI (whether anything is really running)."""
    with connect() as conn:
        _require_project(conn, project_id)
        return _execution_state_for_main_agent(conn, project_id)


class ResumeFromChatPayload(BaseModel):
    conversation_id: str | None = None


@router.post("/projects/{project_id}/resume-from-chat")
async def resume_project_from_chat(project_id: str, payload: ResumeFromChatPayload | None = None):
    """Button-driven resume: same workflow as the Main Agent tool, plus a visible chat notice."""
    state = project_execution_state(project_id)
    if state["worker_running"]:
        return {"success": True, "already_running": True, "execution_state": state}
    if state["state"] == "completed":
        return {"success": True, "already_completed": True, "execution_state": state}
    result = await start_or_resume_project_workflow(project_id, {
        "conversation_id": (payload.conversation_id if payload else None),
        "request_summary": "Resume requested from chat button",
    })
    pending = int(state.get("tasks_waiting_for_qa") or 0)
    _post_project_chat_notice(project_id, "resumed", (
        f"正在重新运行 QA 检查（{pending} 个任务），已完成的工作不会重做。完成或暂停时会在这里通知你。" if pending else ""
    ) if _project_is_chinese(project_id) else (
        f"Re-running QA for {pending} task(s); finished work is not redone." if pending else ""
    ))
    return {"success": bool(result.get("success", True)), "result_next_action": result.get("next_action"), "execution_state": project_execution_state(project_id)}


def _project_is_chinese(project_id: str) -> bool:
    with connect() as conn:
        row = conn.execute("SELECT name,objective FROM sys_projects WHERE id=?", (project_id,)).fetchone()
    return bool(row and _CJK_RE.search(f"{row['name'] or ''}{row['objective'] or ''}"))
