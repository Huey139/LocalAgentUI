from __future__ import annotations

import asyncio
import hashlib
import json
import mimetypes
import os
import logging
import csv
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
from ..services.requirements import infer_file_dependencies, task_requirements, final_qa_dependencies
from ..services.playbooks import method_hint, record_project_success
from .deliverable_checks import check_deliverables, count_images, data_facts, deliverable_text
from .qa_verification import apply_review_results, load_qa_trace, verify_qa_verdict
from ..prompts import prompt_store
from ..core.language import current_language, is_zh, output_language_layer, qa_dispute_mode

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


# Main Agent recovery: when background execution stops on a problem the Main
# Agent can fix itself (an unassignable task, blocked tasks, a dispatch error),
# the backend starts one Main Agent turn in the Project Chat with the error.
# main.py registers the handler; each distinct problem is tried at most
# MAX_RECOVERY_ATTEMPTS times so a problem that cannot be fixed never loops.
MAX_RECOVERY_ATTEMPTS = 2
_recovery_handler: Any = None
_recovery_tasks: set[asyncio.Task] = set()


def _task_last_errors(conn, project_id: str) -> dict[str, str]:
    """Most recent failed-attempt error per Task (e.g. a model timeout), for notices and the Main Agent."""
    rows = conn.execute(
        """SELECT e.task_id, e.error_message FROM sys_task_executions e JOIN sys_tasks t ON t.id=e.task_id
           WHERE t.project_id=? AND e.execution_status='failed' AND COALESCE(e.error_message,'')!=''
           ORDER BY e.started_at""",
        (project_id,),
    ).fetchall()
    return {row["task_id"]: str(row["error_message"])[:300] for row in rows}


def _blocked_tasks_summary(project_id: str) -> str:
    try:
        with connect() as conn:
            errors = _task_last_errors(conn, project_id)
            rows = conn.execute("SELECT id,name FROM sys_tasks WHERE project_id=? AND status='blocked' ORDER BY created_at,rowid", (project_id,)).fetchall()
    except Exception:
        return ""
    zh = _project_is_chinese(project_id)
    label = "最近一次错误：" if zh else "last error: "
    parts = [f"{row['name']}" + (f"（{label}{errors[row['id']]}）" if zh else f" ({label}{errors[row['id']]})") * bool(errors.get(row["id"]))
             for row in rows]
    return ("；" if zh else "; ").join(parts)


def _blocked_reason(project_id: str, summary: str, *, dependents: bool) -> str:
    """V2.22.5.4: the notice's reason in the notice's language (it was English inside Chinese notices)."""
    if _project_is_chinese(project_id):
        return f"任务被阻塞：{summary}。" + ("依赖它的任务无法开始。" if dependents else "")
    return f"Blocked: {summary}." + (" Tasks that depend on it cannot start." if dependents else "")


def has_active_execution_workers() -> bool:
    """True while any background Project worker (Specialist or QA) is running."""
    return any(not task.done() for task in _execution_workers.values())


def set_main_agent_recovery_handler(handler: Any) -> None:
    global _recovery_handler
    _recovery_handler = handler


def _recovery_attempts(conn, chat_id: str, project_id: str) -> int:
    """Recovery turns already spent on this project since the user last spoke.

    One shared budget covers every problem kind (unassigned, blocked, failed):
    a repair that turns a "blocked" stop into a "failed" one must not get a
    fresh allowance. A message from the user starts a new budget.
    """
    last_user = conn.execute(
        "SELECT COALESCE(MAX(sequence),-1) FROM sys_chat_messages WHERE chat_id=? AND role='user' "
        "AND COALESCE(json_extract(metadata_json,'$.origin'),'')!='system'",
        (chat_id,),
    ).fetchone()
    since = int(last_user[0]) if last_user and last_user[0] is not None else -1
    row = conn.execute(
        "SELECT COUNT(*) FROM sys_chat_messages WHERE chat_id=? AND sequence>? "
        "AND json_extract(metadata_json,'$.recovery_key') LIKE ?",
        (chat_id, since, f"{project_id}:%"),
    ).fetchone()
    return int(row[0] or 0) if row else 0


def _request_main_agent_recovery(project_id: str, kind: str, reason: str, details: dict[str, Any] | None = None) -> bool:
    """Hand a background execution problem to the Main Agent. Returns True when a recovery turn was scheduled."""
    if _recovery_handler is None:
        return False
    details = dict(details or {})
    try:
        with connect() as conn:
            chat_id = _project_chat_id(conn, project_id)
            if not chat_id:
                return False
            if kind == "unassigned":
                ids = sorted(str(item.get("task_id")) for item in (details.get("assignment") or {}).get("unresolved", []))
            elif kind == "blocked":
                ids = sorted(row["id"] for row in conn.execute("SELECT id FROM sys_tasks WHERE project_id=? AND status='blocked'", (project_id,)))
            else:
                ids = [str(reason)[:80]]
            recovery_key = f"{project_id}:{kind}:{','.join(ids)}"
            attempts = _recovery_attempts(conn, chat_id, project_id)
        if attempts >= MAX_RECOVERY_ATTEMPTS:
            logger.info("[RECOVERY] project=%s kind=%s attempts=%s limit reached; waiting for the user", project_id, kind, attempts)
            return False
        task = asyncio.get_running_loop().create_task(
            _recovery_handler(project_id=project_id, chat_id=chat_id, kind=kind, reason=reason,
                              details=details, recovery_key=recovery_key, attempt=attempts + 1)
        )
        _recovery_tasks.add(task)
        task.add_done_callback(_recovery_tasks.discard)
        logger.info("[RECOVERY] project=%s kind=%s attempt=%s scheduled", project_id, kind, attempts + 1)
        return True
    except Exception:
        logger.exception("Could not schedule Main Agent recovery for %s", project_id)
        return False


def _localized_execution(item: dict[str, Any]) -> dict[str, Any]:
    """Failure reasons and review comments as the Execution page shows them (Settings → Language)."""
    from ..core.messages import localize
    for key in ("error_message", "result_summary", "review_comment"):
        if isinstance(item.get(key), str):
            item[key] = localize(item[key])
    return item


def _post_project_chat_notice(project_id: str, kind: str, reason: str = "", details: dict[str, Any] | None = None) -> bool:
    """Write the execution outcome back into the Project's Chat.

    Execution runs in a background worker after the chat turn has ended, so
    without this the conversation would stop at "execution started" and the user
    would never see the deliverables there. ``kind`` is completed | waiting_review
    | blocked | failed. Each (execution run, kind) pair is posted at most once.
    Best-effort: a notice failure must never break project execution.
    """
    from ..core.messages import localize
    reason = localize(reason) if reason else reason  # V2.22.11.0: runtime reasons in the interface language
    try:
        with connect() as conn:
            chat_id = _project_chat_id(conn, project_id)
            project = conn.execute("SELECT name,objective FROM sys_projects WHERE id=?", (project_id,)).fetchone()
            if not chat_id or not project:
                return False
            run = conn.execute("SELECT id,metadata_json FROM sys_project_execution_runs WHERE project_id=? ORDER BY started_at DESC LIMIT 1", (project_id,)).fetchone()
            notice_key = f"{run['id'] if run else 'none'}:{kind}"
            if kind in {"blocked", "waiting_review", "failed", "time_budget"} and run:
                # One run record can be resumed many times (button, Main Agent,
                # backend restart). Each worker session may pause once: keying by
                # run alone swallowed the pause after a restart, so the user saw
                # nothing and thought the project had finished.
                try:
                    worker_started = (json.loads(run["metadata_json"] or "{}") or {}).get("worker_started_at")
                except (TypeError, ValueError):
                    worker_started = None
                if worker_started:
                    notice_key += f":{worker_started}"
            if kind in {"resumed", "stopped", "nothing_to_run", "qa_dispute", "qa_arbitrated", "dispute_waiting"}:
                notice_key += f":{now_iso()}"
            elif kind in {"qa_started", "qa_blocked"}:
                notice_key += f":{reason[:80]}:{now_iso()}"
            if conn.execute(
                "SELECT 1 FROM sys_chat_messages WHERE chat_id=? AND json_extract(metadata_json,'$.project_notice')=?",
                (chat_id, notice_key),
            ).fetchone():
                return False
            zh = is_zh(f"{project['name'] or ''}{project['objective'] or ''}")
            name = str(project["name"] or project_id)
            tasks = conn.execute(
                """SELECT t.name,t.status,t.qa_status,t.output_summary,
                          (SELECT ag.name FROM sys_task_assignments a JOIN sys_agents ag ON ag.id=a.agent_id
                            WHERE a.task_id=t.id AND a.assignment_type='primary' AND a.unassigned_at IS NULL
                            ORDER BY a.assigned_at DESC LIMIT 1) AS agent_name
                   FROM sys_tasks t WHERE t.project_id=? ORDER BY t.created_at,t.rowid""",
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
            elif kind == "qa_started":
                lines.append(f"🔎 任务「{reason}」已完成，QA 正在检查交付物…" if zh else f"🔎 Task \"{reason}\" is done; QA is checking the deliverables…")
            elif kind == "dispute_waiting":
                lines.append("⏸️ **还在等你对 QA 分歧做决定**" if zh else "⏸️ **Still waiting for your decision on a QA disagreement**")
                lines += ["", "请点上面那条消息里的「接受当前结果」或「按 QA 意见返工」，执行会接着进行。" if zh else
                          "Click \"Accept the current result\" or \"Rework as QA says\" in the message above; execution then continues."]
            elif kind in {"qa_dispute", "qa_arbitrated"}:
                lines += _dispute_notice_lines(kind, details or {}, zh)
            elif kind == "nothing_to_run":
                lines.append("⏸️ **没有可以继续执行的任务**" if zh else "⏸️ **Nothing can run yet**")
                lines += ["", (f"「{reason}」按原样重试还会以同样的方式失败，所以这次没有重新启动。" if zh else
                               f"\"{reason}\" would fail the same way if retried unchanged, so nothing was restarted."),
                          "", ("先做其中一项，再点「继续执行」：在对话里告诉 Main Agent 怎么修改这个任务；或在 Agent 管理页给负责的 Agent 换一个模型。" if zh else
                               "Do one of these first, then click \"Continue execution\": tell the Main Agent in this chat how to change the task, "
                               "or give the responsible Agent another model in Agent Management.")]
            elif kind == "stopped":
                lines.append("⏹️ **已停止执行**" if zh else "⏹️ **Execution stopped**")
                lines += ["", (reason or ("没有正在运行的任务。" if zh else "Nothing was running.")),
                          "", ("已完成的任务和交付物都保留；重启后端也不会自动继续。点「继续执行」会从未完成的任务接着做。" if zh else
                               "Finished tasks and deliverables are kept, and a backend restart will not continue on its own. "
                               "\"Continue execution\" picks up the unfinished tasks.")]
            elif kind == "resumed":
                lines.append("▶️ **已恢复执行**" if zh else "▶️ **Execution resumed**")
                lines += ["", (reason or ("后台正在继续处理，完成或暂停时会在这里通知你。" if zh else "Work continues in the background; you will be notified here when it finishes or pauses."))]
            else:
                title = {
                    "waiting_review": ("⚠️ **项目执行已暂停：QA 未通过**", "⚠️ **Execution paused: QA did not pass**"),
                    "qa_blocked": ("⚠️ **项目执行已暂停：QA 没能完成检查**", "⚠️ **Execution paused: QA could not finish its check**"),
                    "blocked": ("⚠️ **项目执行已暂停：有任务被阻塞**", "⚠️ **Execution paused: a task is blocked**"),
                    "failed": ("❌ **项目执行失败**", "❌ **Project execution failed**"),
                    "time_budget": ("⏸️ **项目执行已暂停：达到总时长上限**", "⏸️ **Execution paused: time budget reached**"),
                }.get(kind, ("⚠️ **项目执行已暂停**", "⚠️ **Project execution paused**"))[0 if zh else 1]
                lines.append(title)
                if reason:
                    lines += ["", (f"原因：{reason[:800]}" if zh else f"Reason: {reason[:800]}")]
                if kind == "qa_blocked":
                    lines += ["", "这不代表交付物有问题：QA 自己两次都没能给出结论。点「继续执行」会重新检查。" if zh else "This does not mean the deliverable is wrong: QA itself failed twice to reach a verdict. \"Continue execution\" re-runs the check."]
                lines += ["", "点击下方「继续执行」按钮即可恢复（已完成的工作不会重做）；也可以在 Execution 页面查看详情。" if zh else "Click \"Continue execution\" below to resume (finished work is not redone), or see the Execution page for details."]
            metadata: dict[str, Any] = {"project_notice": notice_key, "project_id": project_id, "notice_kind": kind,
                                        "project_folder": str(_project_artifact_dir(project_id))}
            actions: list[dict[str, Any]] = []
            if kind in {"waiting_review", "qa_blocked", "blocked", "failed", "time_budget", "nothing_to_run", "stopped"}:
                # A deterministic button: resuming must not depend on the model
                # correctly interpreting "continue" and choosing the right tool.
                actions.append({"type": "project.resume", "project_id": project_id, "label": "继续执行" if zh else "Continue execution"})
            if kind == "completed" and not conn.execute(
                "SELECT 1 FROM sys_playbooks WHERE source_project_id=? AND status='active' "
                "UNION SELECT 1 FROM sys_project_playbook_links WHERE project_id=?", (project_id, project_id),
            ).fetchone():
                actions.append({"type": "project.save_playbook", "project_id": project_id,
                                "label": "保存为 Playbook" if zh else "Save as Playbook"})
                lines += ["", "满意的话可以点「保存为 Playbook」：以后相似的需求会直接按这次的任务结构和做法执行。" if zh
                          else "If you are happy with it, click \"Save as Playbook\": similar requests will then reuse this structure and method."]
            if kind == "qa_dispute" and details:
                actions += [
                    {"type": "project.qa_dispute", "choice": "accept", "project_id": project_id, "task_id": details.get("task_id"),
                     "label": "接受当前结果" if zh else "Accept the current result"},
                    {"type": "project.qa_dispute", "choice": "rework", "project_id": project_id, "task_id": details.get("task_id"),
                     "label": "按 QA 意见返工" if zh else "Rework as QA says"},
                ]
            if kind == "resumed":
                # Stop and Continue come as a pair: a running project always offers Stop.
                actions.append({"type": "project.stop", "project_id": project_id, "label": "停止执行" if zh else "Stop execution"})
            if kind not in {"resumed", "qa_started", "nothing_to_run", "qa_arbitrated", "dispute_waiting"}:
                actions += [
                    {"type": "project.open_folder", "target": "artifacts", "project_id": project_id, "label": "打开交付物文件夹" if zh else "Open deliverables folder"},
                    {"type": "project.download_zip", "project_id": project_id, "label": "全部下载（ZIP）" if zh else "Download all (ZIP)"},
                    {"type": "project.open_folder", "target": "workspace", "project_id": project_id, "label": "打开项目 Workspace" if zh else "Open project workspace"},
                ]
            if actions:
                metadata["ui_actions"] = actions
            if artifacts:
                metadata["artifacts"] = artifacts
            _retire_resume_buttons(conn, chat_id, project_id)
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


def _retire_resume_buttons(conn, chat_id: str, project_id: str) -> None:
    """Remove "Continue execution" from earlier notices of this project.

    Every pause notice carried its own button, so after a click the chat showed the
    clicked button, "Execution resumed" and, right below, the next pause with the
    same button again. Only the newest notice keeps a live button.
    """
    rows = conn.execute(
        "SELECT id,metadata_json FROM sys_chat_messages WHERE chat_id=? AND json_extract(metadata_json,'$.project_id')=? "
        "AND (metadata_json LIKE '%project.resume%' OR metadata_json LIKE '%project.stop%' OR metadata_json LIKE '%project.qa_dispute%')",
        (chat_id, project_id),
    ).fetchall()
    for row in rows:
        try:
            metadata = json.loads(row["metadata_json"] or "{}")
        except (TypeError, json.JSONDecodeError):
            continue
        actions = [item for item in metadata.get("ui_actions") or []
                   if item.get("type") not in {"project.resume", "project.stop"}
                   and not (item.get("type") == "project.qa_dispute" and not _dispute_waiting(conn, str(item.get("task_id") or "")))]
        if actions == (metadata.get("ui_actions") or []):
            continue
        if actions:
            metadata["ui_actions"] = actions
        else:
            metadata.pop("ui_actions", None)
        conn.execute("UPDATE sys_chat_messages SET metadata_json=? WHERE id=?", (json.dumps(metadata, ensure_ascii=False, default=str), row["id"]))


def _ready_task_count(conn, project_id: str) -> int:
    """Tasks that could start now: waiting to run, with every dependency completed."""
    return int(conn.execute(
        """SELECT COUNT(*) FROM sys_tasks t WHERE t.project_id=? AND t.status IN ('not_started','rework_required')
           AND NOT EXISTS (SELECT 1 FROM sys_task_dependencies d JOIN sys_tasks dep ON dep.id=d.depends_on_task_id
                           WHERE d.task_id=t.id AND dep.status NOT IN ('completed','cancelled'))""",
        (project_id,),
    ).fetchone()[0])


# --- QA disputes ------------------------------------------------------------------
# A rework attempt may object to a QA finding ("DISPUTE: ..."). Facts are settled by
# system_facts; a remaining disagreement is put to the Main Agent once (no tools, it
# must cite evidence). If it cannot decide, cites nothing, or the same Task is
# disputed again after a ruling, the user decides with two buttons. Settings can
# send every dispute straight to the user.

_DISPUTE_RE = re.compile(r"(?:DISPUTE|异议)\s*[:：]\s*(.+)", re.IGNORECASE | re.DOTALL)
_UNVERIFIED_RE = re.compile(
    r"无法验证|未能验证|没能验证|没有验证|未经(?:过)?(?:实际)?(?:数据)?验证|无法确认|未能确认|could not (?:be )?verif|unable to verif|cannot verif|not (?:been )?verified",
    re.IGNORECASE,
)

ARBITER_SYSTEM = (
    "You settle a disagreement between QA and a Specialist about one Project Task. Decide from evidence only: the "
    "user's confirmed requirements, system_facts (computed by code from the real files; authoritative), the "
    "deliverable excerpts, QA's findings and the Specialist's objection. A record/order count means the number of "
    "data rows unless a requirement defines it otherwise. Return ONLY one JSON object: "
    '{"decision": "qa" | "specialist" | "unsure", "reason": "...", "evidence": ["..."]}. '
    "qa = QA's finding is right and the deliverable must change; specialist = the deliverable is right and QA's "
    "finding is wrong; unsure = the evidence does not settle it, or it depends on what the user meant. A qa or "
    "specialist decision must cite at least one concrete item in evidence: a system_facts line, a requirement code, "
    "or a quoted line of the deliverable."
)


def _only_unverified(qa: dict[str, Any]) -> bool:
    """A fail whose every finding only says the check could not be made."""
    findings = [str(item) for item in qa.get("findings") or []]
    texts = findings or [str(qa.get("summary") or "")]
    return bool(texts) and all(_UNVERIFIED_RE.search(text) for text in texts)


def _specialist_dispute(conn, execution_id: str) -> str:
    """The Specialist's 'DISPUTE: ...' line from this execution's final answer, or ""."""
    if not execution_id:
        return ""
    row = conn.execute("SELECT result_text FROM sys_task_execution_results WHERE execution_id=? ORDER BY created_at DESC, rowid DESC LIMIT 1",
                       (execution_id,)).fetchone()
    match = _DISPUTE_RE.search(str(row["result_text"] or "")) if row else None
    return match.group(1).strip()[:1500] if match else ""


def _dispute_events(conn, task_id: str, action: str) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT details_json,created_at FROM sys_activity_logs WHERE task_id=? AND action=? ORDER BY created_at,rowid",
                        (task_id, action)).fetchall()
    events = []
    for row in rows:
        try:
            events.append({**(json.loads(row["details_json"] or "{}") or {}), "created_at": row["created_at"]})
        except (TypeError, json.JSONDecodeError):
            events.append({"created_at": row["created_at"]})
    return events


def _dispute_waiting(conn, task_id: str) -> bool:
    """A dispute for this Task is waiting for the user's decision (its buttons must stay)."""
    task = conn.execute("SELECT status,qa_status FROM sys_tasks WHERE id=?", (task_id,)).fetchone()
    return bool(task and task["status"] == "under_review" and task["qa_status"] == "failed"
                and _dispute_events(conn, task_id, "task.qa_dispute_pending") and not _user_decided_dispute(conn, task_id))


def _project_dispute_waiting(conn, project_id: str) -> bool:
    rows = conn.execute("SELECT id FROM sys_tasks WHERE project_id=? AND status='under_review' AND qa_status='failed'", (project_id,)).fetchall()
    return any(_dispute_waiting(conn, row["id"]) for row in rows)


def _user_decided_dispute(conn, task_id: str) -> bool:
    """Once the user has settled a dispute for a Task, that Task gets no more disputes or rulings."""
    return bool(_dispute_events(conn, task_id, "task.qa_dispute_decided"))


def _log_dispute_event(conn, project_id: str, task_id: str, action: str, details: dict[str, Any], actor: str = "system") -> None:
    conn.execute("INSERT INTO sys_activity_logs(id,project_id,task_id,agent_id,actor_type,action,details_json,created_at) VALUES(?,?,?,NULL,?,?,?,?)",
                 (new_id(), project_id, task_id, actor, action, json.dumps(details, ensure_ascii=False, default=str), now_iso()))


def _deliverable_excerpts(project_id: str, task_row: Any, limit: int = 3000) -> dict[str, str]:
    folder = _project_artifact_dir(project_id)
    excerpts: dict[str, str] = {}
    for name in _deliverable_file_names(task_row["deliverables_json"]):
        path = folder / name
        if path.is_file() and path.suffix.lower() in {".md", ".txt", ".json", ".csv"}:
            try:
                excerpts[name] = path.read_text(encoding="utf-8-sig")[:limit]
            except (OSError, UnicodeDecodeError):
                continue
    return excerpts


def _parse_arbitration(text: str) -> dict[str, Any]:
    decoder = json.JSONDecoder()
    position = str(text or "").find("{")
    while position != -1:
        try:
            parsed, _end = decoder.raw_decode(text, position)
        except json.JSONDecodeError:
            position = text.find("{", position + 1)
            continue
        if isinstance(parsed, dict) and "decision" in parsed:
            decision = str(parsed.get("decision") or "").strip().lower()
            evidence = [str(item)[:300] for item in parsed.get("evidence") or [] if str(item).strip()][:6]
            if decision not in {"qa", "specialist"} or not evidence:
                # A ruling without evidence is not a ruling.
                decision = "unsure"
            return {"decision": decision, "reason": str(parsed.get("reason") or "")[:800], "evidence": evidence}
        position = text.find("{", position + 1)
    return {"decision": "unsure", "reason": "The Main Agent did not return a ruling.", "evidence": []}


async def _call_arbitrator(prompt: str) -> str:
    """One Main Agent model call without tools; returns its raw text. Patched in tests."""
    import httpx
    from ..main import OLLAMA_BASE_URL, _ensure_ollama_model_runtime, _get_model_runtime_config, _main_agent_config
    from ..core.generation_profiles import apply_step
    from ..core.ollama_native import ollama_native_chat
    model = _main_agent_config()["model"]
    await _ensure_ollama_model_runtime(model)
    profile = _get_model_runtime_config(model)
    body: dict[str, Any] = {"model": model, "stream": True, "messages": [
        {"role": "system", "content": ARBITER_SYSTEM + "\n\n" + output_language_layer()},
        {"role": "user", "content": prompt},
    ]}
    apply_step(body, model, "main_recovery")
    async with httpx.AsyncClient(timeout=httpx.Timeout(600.0, connect=10.0)) as client:
        payload = await ollama_native_chat(client, OLLAMA_BASE_URL, body, num_ctx=int(profile["num_ctx"]))
    return str(((payload.get("choices") or [{}])[0].get("message") or {}).get("content") or "")


def _accept_specialist_result(conn, task_id: str, summary: str) -> None:
    stamp = now_iso()
    task = conn.execute("SELECT project_id FROM sys_tasks WHERE id=?", (task_id,)).fetchone()
    conn.execute("UPDATE sys_tasks SET status='completed',qa_status='passed',actual_completion=?,updated_at=? WHERE id=?", (stamp, stamp, task_id))
    conn.execute("INSERT INTO sys_task_quality_reviews(id,project_id,task_id,test_level,status,summary,findings_json,evidence_json,created_at) VALUES(?,?,?,'task','passed',?,'[]','[]',?)",
                 (new_id(), task["project_id"], task_id, summary[:4000], stamp))
    _refresh_project_orchestration_context(conn, str(task["project_id"]))


def _record_rework_ruling(conn, task_id: str, summary: str, findings: list[Any]) -> None:
    """A failed review row the next attempt reads as its feedback (see _latest_attempt_feedback)."""
    task = conn.execute("SELECT project_id FROM sys_tasks WHERE id=?", (task_id,)).fetchone()
    conn.execute("INSERT INTO sys_task_quality_reviews(id,project_id,task_id,test_level,status,summary,findings_json,evidence_json,created_at) VALUES(?,?,?,'task','failed',?,?,'[]',?)",
                 (new_id(), task["project_id"], task_id, summary[:4000], json.dumps([str(item)[:300] for item in findings][:8], ensure_ascii=False), now_iso()))


async def _resolve_qa_dispute(project_id: str, task_id: str, qa_result: dict[str, Any], dispute: str, *, exhausted: bool) -> str:
    """Settle a QA/Specialist disagreement. Returns continue | paused."""
    with connect() as conn:
        task = conn.execute("SELECT * FROM sys_tasks WHERE id=?", (task_id,)).fetchone()
        requirements = [{"code": item["code"], "text": item["text"]} for item in task_requirements(task_id, conn)]
        rulings = _dispute_events(conn, task_id, "task.qa_arbitration")
    facts = _project_data_facts(project_id)
    findings = [str(item) for item in qa_result.get("findings") or []]
    zh = _project_is_chinese(project_id)
    verdict = None
    if qa_dispute_mode() == "main_agent" and not rulings:
        prompt = json.dumps({
            "task": {"name": task["name"], "description": task["description"], "completion_criteria": task["completion_criteria"]},
            "requirements": requirements, "qa_summary": qa_result.get("summary"), "qa_findings": findings,
            "specialist_objection": dispute, "deliverable_excerpts": _deliverable_excerpts(project_id, task), "system_facts": facts,
        }, ensure_ascii=False, default=str)
        try:
            verdict = _parse_arbitration(await _call_arbitrator(prompt))
        except Exception as exc:
            logger.exception("QA dispute arbitration failed for task %s", task_id)
            verdict = {"decision": "unsure", "reason": f"The Main Agent could not be asked ({type(exc).__name__}).", "evidence": []}
        with connect() as conn:
            _log_dispute_event(conn, project_id, task_id, "task.qa_arbitration", {"verdict": verdict, "qa_findings": findings, "dispute": dispute}, "main_agent")
        logger.info("[QA_DISPUTE] task=%s ruling=%s", task_id, verdict["decision"])
    base = {"task_id": task_id, "task_name": task["name"], "qa_summary": qa_result.get("summary"), "qa_findings": findings,
            "dispute": dispute, "facts": facts}
    if verdict and verdict["decision"] == "specialist":
        with connect() as conn:
            _accept_specialist_result(conn, task_id, ("Main Agent 裁决：保留 Specialist 的结果。" if zh else "Main Agent ruling: the Specialist's result stands. ") + verdict["reason"])
        _post_project_chat_notice(project_id, "qa_arbitrated", details={**base, "verdict": verdict})
        return "continue"
    if verdict and verdict["decision"] == "qa":
        with connect() as conn:
            _record_rework_ruling(conn, task_id, ("Main Agent 裁决：QA 的意见成立，必须按它修改。" if zh else "Main Agent ruling: QA is right; change the deliverable. ")
                                  + verdict["reason"], findings + [f"evidence: {item}" for item in verdict["evidence"]])
            if exhausted:
                # The ruling is new information: allow exactly one more attempt to act on it.
                conn.execute("UPDATE sys_tasks SET retry_count=1,updated_at=? WHERE id=?", (now_iso(), task_id))
        _post_project_chat_notice(project_id, "qa_arbitrated", details={**base, "verdict": verdict})
        return "continue"
    # The user decides. Hold the Task under review so nothing re-runs it meanwhile.
    with connect() as conn:
        conn.execute("UPDATE sys_tasks SET status='under_review',qa_status='failed',updated_at=? WHERE id=?", (now_iso(), task_id))
        _log_dispute_event(conn, project_id, task_id, "task.qa_dispute_pending", {"qa_findings": findings, "dispute": dispute, "verdict": verdict})
    reason = ("等你决定：QA 与 Specialist 对任务「%s」意见不一致" if zh else "Waiting for your decision: QA and the Specialist disagree on \"%s\"") % task["name"]
    _update_execution_run(project_id, status="paused", summary=f"Execution paused: {reason}",
                          metadata={"worker_state": "waiting_for_qa_dispute", "worker_heartbeat_at": now_iso(), "waiting_task_id": task_id})
    _set_workflow_execution_state(project_id, status="waiting_review", step="qa_dispute", reason=reason, details={"task_id": task_id})
    _post_project_chat_notice(project_id, "qa_dispute", details={**base, "verdict": verdict, "mode": qa_dispute_mode()})
    return "paused"


def _dispute_notice_lines(kind: str, details: dict[str, Any], zh: bool) -> list[str]:
    name = details.get("task_name") or ""
    findings = [str(item)[:300] for item in details.get("qa_findings") or []][:5]
    verdict = details.get("verdict") or {}
    lines: list[str] = []
    if kind == "qa_arbitrated":
        accepted = verdict.get("decision") == "specialist"
        lines.append("⚖️ **Main Agent 已裁决 QA 分歧**" if zh else "⚖️ **The Main Agent settled a QA disagreement**")
        lines += ["", (f"任务「{name}」：" + ("保留 Specialist 的结果，任务通过。" if accepted else "QA 的意见成立，按它返工。")) if zh else
                  (f"Task \"{name}\": " + ("the Specialist's result stands; the task passes." if accepted else "QA is right; the task is reworked."))]
        if verdict.get("reason"):
            lines += ["", ("理由：" if zh else "Reason: ") + str(verdict["reason"])]
        if verdict.get("evidence"):
            lines += ["", "依据：" if zh else "Evidence:"] + [f"- {item}" for item in verdict["evidence"]]
        return lines
    lines.append("⚖️ **QA 与 Specialist 意见不一致，需要你决定**" if zh else "⚖️ **QA and the Specialist disagree: your decision is needed**")
    lines += ["", (f"任务：「{name}」" if zh else f"Task: \"{name}\"")]
    lines += ["", "**QA 认为**" if zh else "**QA says**", str(details.get("qa_summary") or "")[:600]] + [f"- {item}" for item in findings]
    lines += ["", "**Specialist 认为**" if zh else "**The Specialist says**", str(details.get("dispute") or "")[:800]]
    if verdict:
        lines += ["", ("**Main Agent**：判断不了。" if zh else "**Main Agent**: could not decide. ") + str(verdict.get("reason") or "")]
    elif details.get("mode") == "ask_me":
        lines += ["", "（设置为「QA 分歧都问我」，没有交给 Main Agent。）" if zh else "(Settings send every QA disagreement to you, so the Main Agent was not asked.)"]
    facts = [str(item) for item in details.get("facts") or []][:8]
    if facts:
        lines += ["", "**系统算出的数字**（用代码从文件算的，可作为依据）" if zh else "**Numbers computed by the system** (from the files, by code)"] + [f"- {item}" for item in facts]
    lines += ["", "「接受当前结果」：任务按现在的交付物通过。「按 QA 意见返工」：Specialist 按 QA 的意见重做，不再提异议。" if zh else
              "\"Accept the current result\": the task passes as it is. \"Rework as QA says\": the Specialist redoes it following QA, with no further objection."]
    return lines


async def decide_qa_dispute(project_id: str, task_id: str, choice: str, conversation_id: str | None = None) -> dict[str, Any]:
    """The user's decision on a QA dispute (chat buttons)."""
    if choice not in {"accept", "rework"}:
        raise HTTPException(400, "choice must be accept or rework")
    with connect() as conn:
        _require_project(conn, project_id)
        task = conn.execute("SELECT * FROM sys_tasks WHERE id=? AND project_id=?", (task_id, project_id)).fetchone()
        if not task:
            raise HTTPException(404, "Task not found")
        if _user_decided_dispute(conn, task_id) or not (task["status"] == "under_review" and task["qa_status"] == "failed"):
            raise HTTPException(409, "This disagreement has already been settled.")
        zh = _project_is_chinese(project_id)
        pending = (_dispute_events(conn, task_id, "task.qa_dispute_pending") or [{}])[-1]
        if choice == "accept":
            _accept_specialist_result(conn, task_id, "用户决定：接受当前结果。" if zh else "User decision: the current result is accepted.")
        else:
            _record_rework_ruling(conn, task_id, ("用户决定：按 QA 意见返工。不要再提异议，按下面的意见修改。" if zh else
                                                  "User decision: rework as QA says. Do not object again; fix these findings."),
                                  pending.get("qa_findings") or [])
            conn.execute("UPDATE sys_tasks SET status='rework_required',retry_count=0,updated_at=? WHERE id=?", (now_iso(), task_id))
        _log_dispute_event(conn, project_id, task_id, "task.qa_dispute_decided", {"choice": choice}, "user")
    note = ("你选择了「接受当前结果」，任务已通过。" if choice == "accept" else "你选择了「按 QA 意见返工」，Specialist 会按 QA 的意见重做。") if zh else (
        "You accepted the current result; the task passed." if choice == "accept" else "You chose rework; the Specialist redoes it following QA.")
    _post_project_chat_notice(project_id, "resumed", note + ("完成或暂停时会在这里通知你。" if zh else " You will be notified here when it finishes or pauses."))
    try:
        result = await start_or_resume_project_workflow(project_id, {"conversation_id": conversation_id, "request_summary": f"QA dispute decided by user: {choice}"})
    except HTTPException as exc:
        # The decision is recorded either way; the resume button can retry the run.
        logger.warning("Resume after QA dispute decision failed for %s: %s", project_id, exc.detail)
        return {"success": True, "choice": choice, "resume_error": str(exc.detail), "execution_state": project_execution_state(project_id)}
    return {"success": True, "choice": choice, "next_action": result.get("next_action"), "execution_state": project_execution_state(project_id)}


class QaDisputeDecision(BaseModel):
    choice: str
    conversation_id: str | None = None


@router.post("/projects/{project_id}/tasks/{task_id}/qa-dispute")
async def qa_dispute_decision(project_id: str, task_id: str, payload: QaDisputeDecision):
    return await decide_qa_dispute(project_id, task_id, payload.choice, payload.conversation_id)


def _task_name(task_id: Any) -> str:
    with connect() as conn:
        row = conn.execute("SELECT name FROM sys_tasks WHERE id=?", (str(task_id or ""),)).fetchone()
    return str(row["name"]) if row else str(task_id or "")


def _pending_qa_targets(project_id: str) -> list[dict[str, str]]:
    """Tasks whose Specialist work succeeded but whose independent QA has not passed yet."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT id FROM sys_tasks WHERE project_id=? AND status='under_review' AND qa_required=1 AND qa_status IN ('pending','in_progress') ORDER BY created_at,rowid",
            (project_id,),
        ).fetchall()
        targets = []
        for row in rows:
            job = conn.execute(
                """SELECT j.id,j.execution_id FROM sys_task_execution_jobs j JOIN sys_agents a ON a.id=j.assigned_agent_id
                   WHERE j.task_id=? AND j.status='succeeded' AND a.role!='qa_agent'
                   ORDER BY COALESCE(j.completed_at,j.created_at) DESC, j.rowid DESC LIMIT 1""",
                (row["id"],),
            ).fetchone()
            if job:
                targets.append({"task_id": str(row["id"]), "execution_id": str(job["execution_id"]), "execution_job_id": str(job["id"])})
        return targets


def _project_time_budget_seconds() -> int:
    """Wall-clock cap for one continuous execution run (default 3 hours)."""
    try:
        value = int(os.getenv("LOCAL_AGENT_PROJECT_TIME_BUDGET_SECONDS", "10800"))
    except ValueError:
        value = 10800
    return max(60, value)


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
            worker_started = time.monotonic()
            time_budget = _project_time_budget_seconds()
            for _ in range(100):
                if time.monotonic() - worker_started > time_budget:
                    reason = (f"本次连续执行已超过 {time_budget // 60} 分钟的总时长上限，已自动暂停，避免无限运行。"
                              "已完成的任务会保留；点「继续执行」会从未完成的任务接着做。") if current_language(fallback="zh") == "zh" else (
                              f"This run has exceeded the {time_budget // 60}-minute time budget and was paused so it cannot run forever. "
                              "Finished tasks are kept; \"Continue execution\" picks up the unfinished ones.")
                    _update_execution_run(project_id, status="paused", summary="Execution paused: project time budget reached.",
                                          metadata={"worker_state": "time_budget", "worker_heartbeat_at": now_iso()})
                    _set_workflow_execution_state(project_id, status="paused", step="time_budget", reason=reason)
                    _post_project_chat_notice(project_id, "time_budget", reason)
                    return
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
                    try:
                        record_project_success(project_id)
                    except Exception:
                        logger.exception("Could not record Playbook success for %s", project_id)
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
                    blocked_summary = _blocked_tasks_summary(project_id)
                    _post_project_chat_notice(project_id, "blocked", _blocked_reason(project_id, blocked_summary, dependents=False)
                                              if blocked_summary else details["reason"])
                    _request_main_agent_recovery(project_id, "blocked", details["reason"], details)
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
                    _post_project_chat_notice(project_id, "qa_started", _task_name(outcome.get("task_id")))
                    qa_result = await _run_independent_task_qa(outcome.get("task_id"), outcome.get("execution") or {})
                    if qa_result.get("decision") == "blocked":
                        # QA itself failed to reach a verdict (round limit, empty reply,
                        # model error). That says nothing about the deliverable: try once more.
                        logger.info("[QA] task=%s no verdict (%s); retrying QA once", outcome.get("task_id"), qa_result.get("summary"))
                        qa_result = await _run_independent_task_qa(outcome.get("task_id"), outcome.get("execution") or {})
                        if qa_result.get("decision") == "blocked":
                            accepted = _accept_on_contract(str(outcome.get("task_id")), outcome.get("execution") or {})
                            if accepted:
                                qa_result = accepted
                    if qa_result.get("decision") == "pass":
                        continue
                    if qa_result.get("decision") == "fail":
                        with connect() as conn:
                            task = conn.execute("SELECT retry_count FROM sys_tasks WHERE id=?", (outcome.get("task_id"),)).fetchone()
                            dispute = _specialist_dispute(conn, str((outcome.get("execution") or {}).get("execution_id") or ""))
                            settled_by_user = _user_decided_dispute(conn, str(outcome.get("task_id")))
                        exhausted = not (task and int(task["retry_count"] or 0) < 2)
                        if dispute and not settled_by_user:
                            # The Specialist checked QA's finding and objects with evidence:
                            # settle it instead of sending the Task back unexamined.
                            resolution = await _resolve_qa_dispute(project_id, str(outcome.get("task_id")), qa_result, dispute, exhausted=exhausted)
                            if resolution == "continue":
                                continue
                            if resolution == "paused":
                                return
                        elif not exhausted:
                            continue
                    reason = qa_result.get("summary") or "Independent Task QA could not pass. Owner intervention is required."
                    if qa_result.get("decision") == "fail":
                        findings = [str(item)[:200] for item in (qa_result.get("findings") or [])][:5]
                        if findings:
                            reason = reason + "\n" + "\n".join(f"- {item}" for item in findings)
                    _update_execution_run(project_id, status="paused", summary=f"Execution paused at Task QA: {reason}", metadata={"worker_state": "waiting_for_qa_resolution", "worker_heartbeat_at": now_iso(), "waiting_task_id": outcome.get("task_id"), "qa_decision": qa_result.get("decision")})
                    _set_workflow_execution_state(project_id, status="waiting_review", step="task_qa_pending", reason=reason, details={"task_id": outcome.get("task_id"), "qa_result": qa_result})
                    _post_project_chat_notice(project_id, "waiting_review" if qa_result.get("decision") == "fail" else "qa_blocked", reason)
                    if qa_result.get("decision") == "fail":
                        # Repeated QA rejection often means the Task itself is unclear or
                        # self-contradictory; that is the Main Agent's job to fix.
                        _request_main_agent_recovery(project_id, "qa_failed", reason, {"task_id": outcome.get("task_id"), "qa_result": qa_result})
                    return
                if outcome.get("advanced") and outcome.get("success"):
                    continue
                if outcome.get("advanced") and not outcome.get("success"):
                    # A failed attempt is retried automatically while the task remains rework_required.
                    with connect() as conn:
                        task = conn.execute("SELECT status,retry_count FROM sys_tasks WHERE id=?", (outcome.get("task_id"),)).fetchone()
                    # Retry while the Task is still rework_required; the third failed
                    # attempt marks it blocked in _execute_task, so this cannot loop.
                    if task and task["status"] == "rework_required":
                        continue
                with connect() as conn:
                    dispute_waiting = _project_dispute_waiting(conn, project_id)
                if dispute_waiting:
                    # The chat already asks the user to settle a QA disagreement; a
                    # second "paused" notice would only bury those buttons.
                    _update_execution_run(project_id, status="paused", summary="Execution paused: waiting for the user's QA dispute decision.",
                                          metadata={"worker_state": "waiting_for_qa_dispute", "worker_heartbeat_at": now_iso()})
                    return
                reason = outcome.get("reason") or "No dependency-ready assigned task is currently available."
                blocked_summary = _blocked_tasks_summary(project_id)
                if blocked_summary:
                    # Later tasks wait on a blocked one: say which and why, not just "nothing ready".
                    reason = _blocked_reason(project_id, blocked_summary, dependents=True)
                details = {"reason": reason, "assignment": assignment, "blocked_task_count": blocked_count}
                # A queued worker with no executable assignment is not a running project.
                # Pause the run so a later explicit resume can retry after configuration or plan repair.
                _update_execution_run(project_id, status="paused", summary=f"Execution paused: {reason}", metadata={"worker_state": "waiting_for_assignment_or_dependency", "worker_heartbeat_at": now_iso(), "unresolved_assignments": assignment.get("unresolved", [])})
                _set_workflow_execution_state(project_id, status="paused", step="awaiting_assignment_or_dependency", reason=reason, details=details)
                # Tell the user in the Project Chat instead of pausing silently.
                unresolved_names = [str(item.get("task_name") or item.get("task_id")) for item in assignment.get("unresolved", [])]
                notice_reason = reason
                if unresolved_names:
                    notice_reason = (
                        f"No enabled Specialist can take: {', '.join(unresolved_names)}. "
                        "Enable or configure a Specialist with the required capability on the Agents page, "
                        "or ask the Main Agent to revise the Task Plan, then resume."
                    )
                _post_project_chat_notice(project_id, "blocked", notice_reason)
                if assignment.get("unresolved"):
                    _request_main_agent_recovery(project_id, "unassigned", notice_reason, details)
                elif blocked_summary:
                    _request_main_agent_recovery(project_id, "blocked", notice_reason, details)
                return
            logger.warning("Project execution worker reached its safety iteration limit: %s", project_id)
            _update_execution_run(project_id, status="paused", summary="Execution paused after reaching the worker safety iteration limit.", metadata={"worker_state": "iteration_limit", "worker_heartbeat_at": now_iso()})
            _set_workflow_execution_state(project_id, status="paused", step="worker_iteration_limit", reason="Worker safety iteration limit reached.")
        except Exception as exc:
            logger.exception("Background project execution failed for %s", project_id)
            _update_execution_run(project_id, status="failed", summary=f"Background execution failed: {exc}", metadata={"worker_state": "failed", "worker_error": str(exc), "worker_heartbeat_at": now_iso()})
            _set_workflow_execution_state(project_id, status="failed", step="dispatch_failed", reason=str(exc), details={"error": str(exc)})
            if isinstance(exc, HTTPException):
                # A rule refused the dispatch (retry limit, missing assignment, ...):
                # the Main Agent can fix that by changing the Task.
                _post_project_chat_notice(project_id, "failed", str(exc.detail))
                _request_main_agent_recovery(project_id, "failed", str(exc.detail))
            else:
                # Any other exception is a program or database fault. Changing Tasks
                # cannot fix it, so do not spend Main Agent turns on blind retries.
                _post_project_chat_notice(
                    project_id, "failed",
                    (f"系统内部错误（{type(exc).__name__}: {exc}）。这是程序问题，修改任务无法解决，"
                     "需要修复后再点「继续执行」。") if current_language(fallback="zh") == "zh" else
                    (f"Internal system error ({type(exc).__name__}: {exc}). This is a program fault that changing the tasks cannot fix; "
                     "it needs a fix before \"Continue execution\" will help."),
                )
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
        return {"decision": "blocked", "summary": "QA Agent did not return a valid structured decision. No automatic pass was recorded.", "findings": [text[:1000] or "Empty QA response"], "evidence": [], "format_invalid": True}
    decision = parsed["decision"]
    findings = [str(item)[:1000] for item in (parsed.get("findings") or []) if str(item).strip()][:100]
    results = []
    for item in parsed.get("requirement_results") or []:
        if isinstance(item, dict) and str(item.get("code") or "").strip():
            entry = {"code": str(item.get("code")).strip()[:10],
                     "result": "fail" if str(item.get("result") or "").strip().lower() == "fail" else "pass",
                     "note": str(item.get("note") or "")[:300]}
            # V2.22.8.0: final acceptance cites a file and a place for each requirement.
            for key in ("evidence_file", "location"):
                if str(item.get(key) or "").strip():
                    entry[key] = str(item[key]).strip()[:200]
            results.append(entry)
    failed_items = [item for item in results if item["result"] == "fail"]
    if decision == "pass" and failed_items:
        # The verdict must agree with the item-by-item check; a "pass" that marks
        # a confirmed requirement as failed is a failure.
        decision = "fail"
        findings = [f"{item['code']}: {item['note'] or 'not satisfied'}" for item in failed_items] + findings
    return {
        "decision": decision,
        "summary": str(parsed.get("summary") or "QA Agent returned a decision without a summary.")[:4000],
        "findings": findings,
        "evidence": [str(item)[:1000] for item in (parsed.get("evidence") or []) if str(item).strip()][:100],
        "requirement_results": results,
        "review_results": [item for item in (parsed.get("review_results") or []) if isinstance(item, dict)][:20],
    }


QA_FORMAT_SYSTEM = (
    "You rewrite a QA verdict into the exact format a program reads. Do not change the verdict, do not add facts, "
    "do not invent numbers: copy them from the text. Return ONLY one JSON object, no code fences: "
    '{"decision": "pass" | "fail" | "blocked", "summary": "...", "requirement_results": [{"code": "R1", "result": "pass" | "fail", "note": "...", "evidence_file": "...", "location": "..."}], '
    '"findings": ["..."], "evidence": ["..."], "review_results": [{"point": "...", "result": "pass" | "fail" | "unknown", "evidence": "..."}]}. '
    "If the text gives no verdict at all, use blocked."
)


async def _call_qa_format_repair(model: str, text: str) -> str:
    """One QA-model call without tools that rewrites a malformed verdict. Patched in tests."""
    return await _call_model_once(model, QA_FORMAT_SYSTEM, "Rewrite this QA verdict in the required JSON format:\n\n" + text[:8000])


async def _call_model_once(model: str, system: str, user: str) -> str:
    """One model call without tools."""
    import httpx
    from ..main import OLLAMA_BASE_URL, _ensure_ollama_model_runtime, _get_model_runtime_config
    from ..core.generation_profiles import apply_step
    from ..core.ollama_native import ollama_native_chat
    await _ensure_ollama_model_runtime(model)
    profile = _get_model_runtime_config(model)
    body: dict[str, Any] = {"model": model, "stream": True, "messages": [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]}
    apply_step(body, model, "qa_verdict", think=False)
    async with httpx.AsyncClient(timeout=httpx.Timeout(600.0, connect=10.0)) as client:
        payload = await ollama_native_chat(client, OLLAMA_BASE_URL, body, num_ctx=int(profile["num_ctx"]))
    return str(((payload.get("choices") or [{}])[0].get("message") or {}).get("content") or "")


QA_EVIDENCE_RULES = (
    " EVIDENCE: every evidence line must quote a number, file name or short text that appears in a tool result you "
    "received in this check (or in system_checks/system_facts). The system compares your evidence with your tool "
    "results and voids any line it cannot find there; a pass with voided evidence is not accepted. Do not repeat the "
    "Specialist's claims as evidence. VERDICT: blocked ONLY when you could not open or read a deliverable at all; if "
    "you read it and something required is missing or wrong, that is fail. Never write that a chart or image is "
    "present unless a tool result shows images > 0."
)
QA_REVIEW_RULES = (
    " YOUR JOB IS REVIEW, NOT REDOING THE WORK. The system has already run the Task's contract checks "
    "(contract_check_results: passed/failed/unverified) — do not re-measure them. (1) METHOD: read specialist_script "
    "and answer every item in review_points, plus: does it read input_files (not invented data)? is the grouping/time "
    "unit right? are variables, baselines and pinned_choices followed? are forbidden fields used? Cite the script line "
    "for every method problem. (2) PLAUSIBILITY: do the numbers make sense (signs, size, ranges)? (3) REQUIREMENTS the "
    "checks do not cover. (4) OUTCOME: does the result achieve task_goal and meet acceptance_criteria (the Specialist's "
    "own statement of done; say so if they were too weak to show the result is right)? planning_notes list gaps the plan "
    "left; check the work covered them. Missing structured checks are not a fail by themselves. (5) CAN IT BE JUDGED? A Task "
    "that delivers a model or a forecast with no measure of its accuracy on data it was not fitted on cannot be judged: fail "
    "it and say what to add (method_card lists the usual measures). "
    "Report each review point in review_results as {point, result: pass|fail|unknown, evidence}; "
    "use unknown when you cannot tell — never guess. Never verify a deliverable against statistics of itself "
    "(system_facts describe the file, they do not prove it right)."
)

_DATE_TEXT_RE = re.compile(r"^\d{4}[-/.]\d{1,2}([-/.]\d{1,2})?([ T]\d{1,2}:\d{2}(:\d{2})?)?$")


def _csv_column_types(path: Path) -> dict[str, Any]:
    """Column types as pandas will read them, and which text columns hold dates (V2.21.1.4).

    The coffee T3 recompute script used .dt on order_date twice: read_csv leaves dates as text.
    """
    try:
        with path.open(encoding="utf-8-sig", errors="replace", newline="") as handle:
            rows = [row for _, row in zip(range(201), csv.reader(handle))]
    except OSError:
        return {}
    if len(rows) < 2:
        return {}
    types: dict[str, str] = {}
    dates: list[str] = []
    for index, name in enumerate(rows[0]):
        values = [row[index].strip() for row in rows[1:] if index < len(row) and row[index].strip()]
        if values and all(re.fullmatch(r"-?\d+", value) for value in values):
            types[name] = "int"
        elif values and all(re.fullmatch(r"-?\d+(\.\d+)?([eE][-+]?\d+)?", value) for value in values):
            types[name] = "float"
        elif values and all(_DATE_TEXT_RE.match(value) for value in values):
            types[name] = "text (date)"
            dates.append(name)
        else:
            types[name] = "text"
    result: dict[str, Any] = {"column_types": types}
    if dates:
        first = dates[0]
        result["date_hint"] = (f"Date columns ({', '.join(dates)}) are TEXT after read_csv: convert first, e.g. "
                               f"df['{first}'] = pd.to_datetime(df['{first}']). A calendar month is "
                               f"df['{first}'].dt.to_period('M'); group by it and number the months in order 1..N.")
    return result


def _raw_file_preview(project_id: str, names: list[str]) -> list[dict[str, Any]]:
    folder = _project_artifact_dir(project_id)
    previews = []
    for name in names[:5]:
        path = folder / name
        entry: dict[str, Any] = {"file": name}
        try:
            if path.suffix.lower() == ".csv":
                with path.open(encoding="utf-8-sig", errors="replace") as handle:
                    entry["first_lines"] = [next(handle).rstrip("\n") for _ in range(3)]
                entry.update(_csv_column_types(path))
            elif path.suffix.lower() in {".xlsx", ".xlsm"}:
                from openpyxl import load_workbook
                workbook = load_workbook(path, read_only=True, data_only=True)
                try:
                    entry["sheets"] = {sheet.title: [list(row) for row in sheet.iter_rows(min_row=1, max_row=3, values_only=True)]
                                       for sheet in workbook.worksheets[:5]}
                finally:
                    workbook.close()
        except (OSError, StopIteration, Exception):
            pass
        previews.append(entry)
    return previews


def _no_deliverable_qa_result(conn, project_id: str, task_id: str, execution_id: str, reviewer_id: str | None) -> dict[str, Any]:
    """A5: a reply without any deliverable file is sent back for rework without a QA run."""
    zh = _project_is_chinese(project_id)
    summary = ("没有交付物：这个任务没有产出任何文件，不交给 QA，直接返工。" if zh else
               "No deliverable: this Task produced no file, so it goes back for rework without a QA run.")
    findings = ["没有可检查的交付文件" if zh else "No deliverable file to check"]
    stamp = now_iso()
    conn.execute("INSERT INTO sys_task_quality_reviews(id,project_id,task_id,execution_id,execution_job_id,reviewer_agent_id,test_level,status,summary,findings_json,evidence_json,created_at) VALUES(?,?,?,?,NULL,?,'task','failed',?,?,'[]',?)",
                 (new_id(), project_id, task_id, execution_id or None, reviewer_id, summary, json.dumps(findings, ensure_ascii=False), stamp))
    conn.execute("UPDATE sys_tasks SET status='rework_required',qa_status='failed',retry_count=MIN(retry_count+1,2),updated_at=? WHERE id=?", (stamp, task_id))
    if execution_id:
        conn.execute("UPDATE sys_task_execution_results SET review_status='revision_requested',review_comment=?,reviewed_at=? WHERE execution_id=? AND review_status='pending'", (summary, stamp, execution_id))
    _refresh_project_orchestration_context(conn, project_id)
    return {"decision": "fail", "summary": summary, "findings": findings, "evidence": [], "no_deliverable": True}


def _specialist_script(project_id: str, task_id: str, limit: int = 12000) -> str:
    """The Specialist's last script for this Task, with line numbers so QA can cite them."""
    try:
        from ..tools.python_tools import load_saved_script
        saved = load_saved_script(get_agent_workspace(), project_id, task_id)
    except Exception:
        return ""
    if not saved:
        return ""
    lines = saved["code"].splitlines()
    text = "\n".join(f"{number:>4}: {line}" for number, line in enumerate(lines, 1))
    return text if len(text) <= limit else text[:limit] + f"\n... ({len(lines)} lines in total, cut)"


def _image_total(project_id: str, names: list[str]) -> int | None:
    folder = _project_artifact_dir(project_id)
    counts = [count_images(folder / name) for name in names if (folder / name).is_file()]
    known = [item for item in counts if item is not None]
    return sum(known) if known else None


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
        files_to_check = [str(item["artifact_name"]) for item in artifacts] or _deliverable_file_names(task["deliverables_json"])
        if not [name for name in files_to_check if (_project_artifact_dir(project_id) / name).is_file()]:
            return _no_deliverable_qa_result(conn, project_id, task_id, specialist_execution_id, reviewer["id"])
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
            "files_to_check": files_to_check,
            "requirements": [{"code": item["code"], "text": item["text"]} for item in task_requirements(task_id, conn)],
            "system_checks": _system_check_facts(project_id, task),
            "system_facts": _project_data_facts(project_id),
            "instructions": "Inspect actual deliverables using read-only workspace/Excel inspection tools. Your file tools are rooted at this Project's artifacts directory: pass the names in files_to_check directly (e.g. excel_inspect_workbook filename='sales_report.xlsx', workspace_read path='summary.md'). Do not modify files. Do not trust the Specialist's claims without checking evidence. Read a PDF with pdf_read_text (text and images per page) and pdf_extract_tables; do not write scripts to open PDFs. Read an image or a scanned page with ocr_extract_text when you have it." + QA_EVIDENCE_RULES,
        }
        try:
            from ..services import task_spec
            with connect() as spec_conn:
                spec = task_spec.load_spec(spec_conn.execute("SELECT spec_json FROM sys_tasks WHERE id=?", (task_id,)).fetchone()["spec_json"])
        except Exception:
            spec = {}
        input_names = [path.name for path in _project_input_files(project_id)]
        if input_names:
            qa_context["input_files"] = input_names
            qa_context["instructions"] += (" input_files are the user's data: the results must come from them. If the "
                                           "Specialist generated, simulated or sampled its own data instead, that is a fail.")
        with connect() as prev_conn:
            previous = prev_conn.execute(
                "SELECT summary FROM sys_task_quality_reviews WHERE task_id=? AND execution_id=? AND status='blocked' ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (task_id, specialist_execution_id)).fetchone()
        if previous and str(previous["summary"] or "").strip():
            # The re-check of the same result learns why the last check was not accepted.
            qa_context["previous_qa_problem"] = str(previous["summary"])[:1500]
            qa_context["instructions"] += " previous_qa_problem says why the last QA check of this same result was not accepted; do not repeat it."
        # V2.22.0.0 (L2): QA reviews the method. It gets the contract, what the system's
        # checks found, the Specialist's script and the review points to answer from it.
        from .contracts import latest_results
        contract = latest_results(conn, task_id)
        if contract:
            qa_context["contract_check_results"] = [
                {"check": item["label"], "status": {"pass": "passed", "fail": "failed", "error": "unverified"}[item["status"]],
                 "expected": item.get("expected"), "actual": item.get("actual")} for item in contract["results"]]
        if spec.get("outputs"):
            qa_context["required_outputs"] = spec.get("outputs", [])
        if spec.get("pinned_choices"):
            qa_context["pinned_choices"] = spec["pinned_choices"]
        qa_context["review_points"] = list(spec.get("review_points") or [])
        # V2.22.5.0: QA judges the outcome against the goal, the Specialist's own acceptance criteria
        # (proposed after reading the data) and the gaps the plan review noted.
        if spec.get("goal"):
            qa_context["task_goal"] = spec["goal"]
        if spec.get("acceptance"):
            qa_context["acceptance_criteria"] = list(spec["acceptance"])
        if spec.get("planning_notes"):
            qa_context["planning_notes"] = list(spec["planning_notes"])
        if task_spec.is_modelling_spec(spec, str(task["name"] or ""), str(task["description"] or "")):
            qa_context["method_card"] = task_spec.method_card()
        script = _specialist_script(project_id, task_id)
        if script:
            qa_context["specialist_script"] = script
        qa_context["instructions"] += QA_REVIEW_RULES
        # V2.22.8.0: numbers in a report are checked against the data files (a warning for QA).
        try:
            from .completion_checks import REPORT_NUMBERS_RULE, report_numbers_not_in_data
            unmatched = report_numbers_not_in_data(_project_artifact_dir(project_id), files_to_check,
                                                   qa_context.get("system_facts") or [], deliverable_text)
        except Exception:
            logger.exception("Report number check failed for task %s", task_id)
            unmatched = {}
        if unmatched:
            qa_context["report_numbers_not_in_data"] = unmatched
            qa_context["instructions"] += REPORT_NUMBERS_RULE
        final_acceptance = _is_final_qa_task(dict(task)) and bool(qa_context["requirements"])
        if final_acceptance:
            from .completion_checks import FINAL_QA_EVIDENCE_RULE
            qa_context["instructions"] += FINAL_QA_EVIDENCE_RULE
        conn.execute("INSERT INTO sys_task_execution_contexts(id,project_id,task_id,execution_id,context_version,context_payload_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                     (qa_context_id, project_id, task_id, qa_execution_id, context_version, json.dumps(qa_context, ensure_ascii=False, default=str), stamp, stamp))
        conn.execute("INSERT INTO sys_task_execution_jobs(id,project_id,task_id,execution_id,context_id,assigned_agent_id,status,execution_mode,attempt_number,created_at,started_at) VALUES(?,?,?,?,?,?,'running','serial',1,?,?)",
                     (qa_job_id, project_id, task_id, qa_execution_id, qa_context_id, reviewer["id"], stamp, stamp))
        conn.execute("UPDATE sys_agents SET status='working',updated_at=? WHERE id=? AND status!='disabled'", (stamp, reviewer["id"]))
    prompt = (
        (
        prompt_store.get("process.qa_review") + "\n\n"
        + json.dumps(qa_context, ensure_ascii=False, default=str)
    )
    )
    try:
        dispatcher = AgentDispatcher(_agent_registry(), AgentRuntime(os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1"), os.getenv("OLLAMA_MODEL", "qwen3:1.7b")), AgentResultManager())
        result = await dispatcher.dispatch(agent_id="qa_agent", task=prompt, context="Independent QA only. Read-only inspection is required.", project_id=project_id, task_id=task_id, execution_scope="project", execution_job_id=qa_job_id, context_id=qa_context_id)
        raw_verdict = str(result.get("content") or "")
        qa = _parse_qa_decision(raw_verdict) if result.get("success") else {"decision": "blocked", "summary": str(result.get("error") or "QA Agent execution failed."), "findings": [], "evidence": []}
        if result.get("success") and (qa.get("format_invalid") or qa.get("parsed_leniently")) and raw_verdict.strip():
            # V2.21.1.0 (A4): a verdict in the wrong format is rewritten once instead of
            # throwing the whole check away (and pausing the project after a second miss).
            try:
                repaired = _parse_qa_decision(await _call_qa_format_repair(qa_agent.model, raw_verdict))
            except Exception as exc:
                logger.warning("[QA] task=%s format repair failed: %s", task_id, exc)
                repaired = {"format_invalid": True}
            if not repaired.get("format_invalid") and not repaired.get("parsed_leniently"):
                logger.info("[QA] task=%s verdict rewritten into the required format", task_id)
                qa = {**repaired, "format_repaired": True}
        if qa.get("decision") == "fail" and _only_unverified(qa):
            # "Could not verify" is not a defect: re-run the check instead of rework.
            logger.info("[QA] task=%s fail without a concrete defect (%s); treated as no verdict", task_id, qa.get("summary"))
            qa = {**qa, "decision": "blocked", "summary": "QA could not verify the deliverable: " + str(qa.get("summary") or "")}
        if result.get("success") and not qa.get("format_invalid") and not qa.get("parsed_leniently"):
            # V2.21.1.0 (A1-A4): QA's words are checked against what its tools returned.
            try:
                with connect() as trace_conn:
                    trace = load_qa_trace(trace_conn, qa_job_id)
                extra = [*qa_context.get("system_checks", []), *qa_context.get("system_facts", []),
                         str(task["description"] or ""), str(task["completion_criteria"] or ""),
                         task_spec.render_spec(spec) if spec else "",
                         *[f"{item['code']} {item['text']}" for item in qa_context.get("requirements", [])],
                         *[json.dumps(item, ensure_ascii=False, default=str) for item in qa_context.get("contract_check_results", [])],
                         str(qa_context.get("specialist_script") or "")]
                before = qa.get("decision")
                files = list(qa_context.get("files_to_check") or [])
                folder = _project_artifact_dir(project_id)
                deliverable_texts = [deliverable_text(folder / name) for name in files if (folder / name).is_file()]
                qa = verify_qa_verdict(
                    qa, trace=trace, files_to_check=list(qa_context.get("files_to_check") or []),
                    input_files=list(qa_context.get("input_files") or []), extra_texts=extra,
                    image_total=_image_total(project_id, list(qa_context.get("files_to_check") or [])),
                    system_checks=list(qa_context.get("system_checks") or []),
                    zh=_project_is_chinese(project_id),
                    deliverable_texts=deliverable_texts,
                )
                qa = apply_review_results(qa, qa_context.get("review_points") or [], zh=_project_is_chinese(project_id))
                if final_acceptance:
                    from .completion_checks import enforce_requirement_evidence
                    known = [path.name for path in folder.iterdir() if path.is_file()] if folder.is_dir() else []
                    qa = enforce_requirement_evidence(qa, [*known, *(qa_context.get("input_files") or [])],
                                                      zh=_project_is_chinese(project_id))
                verification = qa.get("verification") or {}
                verification["review_results"] = qa.get("review_results") or []
                if before != qa.get("decision") or verification.get("evidence_voided"):
                    logger.info("[QA_VERIFY] task=%s %s -> %s voided=%s notes=%s", task_id, before, qa.get("decision"),
                                len(verification.get("evidence_voided") or []), verification.get("notes"))
                with connect() as log_conn:
                    log_conn.execute("INSERT INTO sys_activity_logs(id,project_id,task_id,agent_id,actor_type,action,details_json,created_at) VALUES(?,?,?,?,'system','task.qa_verification',?,?)",
                                     (new_id(), project_id, task_id, reviewer["id"], json.dumps(verification, ensure_ascii=False, default=str), now_iso()))
            except Exception:
                logger.exception("QA verification failed for task %s", task_id)
        stamp = now_iso()
        status = "succeeded" if result.get("success") else "failed"
        with connect() as conn:
            conn.execute("UPDATE sys_task_execution_jobs SET status=?,completed_at=?,result_summary=?,error_message=? WHERE id=?", (status, stamp, qa.get("summary", "")[:4000], str(result.get("error") or ""), qa_job_id))
            conn.execute("UPDATE sys_agents SET status='available',updated_at=? WHERE id=? AND status!='disabled'", (stamp, reviewer["id"]))
        with connect() as conn:
            review_status = {"pass": "passed", "fail": "failed", "blocked": "blocked"}[qa["decision"]]
            failure_kind = {"pass": "", "fail": "deliverable_defect", "blocked": "qa_incomplete"}[qa["decision"]]
            conn.execute("INSERT INTO sys_task_quality_reviews(id,project_id,task_id,execution_id,execution_job_id,reviewer_agent_id,test_level,status,summary,findings_json,evidence_json,created_at,failure_kind) VALUES(?,?,?,?,?,?,'task',?,?,?,?,?,?)",
                         (new_id(), project_id, task_id, specialist_execution_id, qa_job_id, reviewer["id"], review_status, qa["summary"], json.dumps(qa.get("findings", []), ensure_ascii=False), json.dumps(qa.get("evidence", []), ensure_ascii=False), stamp, failure_kind))
            if qa["decision"] == "pass":
                conn.execute("UPDATE sys_tasks SET status='completed',qa_status='passed',actual_completion=?,updated_at=? WHERE id=?", (stamp, stamp, task_id))
                conn.execute("UPDATE sys_task_execution_results SET review_status='accepted',review_comment=?,reviewed_at=? WHERE execution_id=? AND review_status='pending'", (qa["summary"], stamp, specialist_execution_id))
            elif qa["decision"] == "fail":
                conn.execute("UPDATE sys_tasks SET status='rework_required',qa_status='failed',retry_count=MIN(retry_count+1,2),updated_at=? WHERE id=?", (stamp, task_id))
                conn.execute("UPDATE sys_task_execution_results SET review_status='revision_requested',review_comment=?,reviewed_at=? WHERE execution_id=? AND review_status='pending'", (qa["summary"], stamp, specialist_execution_id))
            else:
                # No verdict: QA is not running any more, so do not leave it "in progress".
                conn.execute("UPDATE sys_tasks SET status='under_review',qa_status='pending',updated_at=? WHERE id=?", (stamp, task_id))
            _refresh_project_orchestration_context(conn, project_id)
        return {**qa, "qa_execution_id": qa_execution_id, "qa_job_id": qa_job_id, "reviewer_agent_id": reviewer["id"]}
    except Exception as exc:
        logger.exception("Independent Task QA failed for task %s", task_id)
        stamp = now_iso()
        with connect() as conn:
            conn.execute("UPDATE sys_task_execution_jobs SET status='failed',completed_at=?,error_message=? WHERE id=?", (stamp, str(exc), qa_job_id))
            conn.execute("UPDATE sys_agents SET status='available',updated_at=? WHERE id=? AND status!='disabled'", (stamp, reviewer["id"]))
            conn.execute("UPDATE sys_tasks SET status='under_review',qa_status='pending',updated_at=? WHERE id=?", (stamp, task_id))
            conn.execute("INSERT INTO sys_task_quality_reviews(id,project_id,task_id,execution_id,execution_job_id,reviewer_agent_id,test_level,status,summary,findings_json,evidence_json,created_at,failure_kind) VALUES(?,?,?,?,?,?,'task','blocked',?,?,?,?,'system_fault')",
                         (new_id(), project_id, task_id, specialist_execution_id, qa_job_id, reviewer["id"], f"QA execution failed: {exc}", "[]", "[]", stamp))
        return {"decision": "blocked", "summary": f"QA execution failed: {exc}", "qa_execution_id": qa_execution_id, "qa_job_id": qa_job_id, "failure_kind": "system_fault"}


def _accept_on_contract(task_id: str, specialist_execution: dict[str, Any]) -> dict[str, Any] | None:
    """V2.22.0.0: QA could not finish its review twice. When the Task has planned contract
    checks and all of them passed, the system's checks decide: the Task passes, marked as
    "method review not done" (unverified). Without such checks, the user decides."""
    from .contracts import latest_results
    with connect() as conn:
        task = conn.execute("SELECT project_id,spec_json FROM sys_tasks WHERE id=?", (task_id,)).fetchone()
        if not task:
            return None
        from ..services import task_spec
        planned = task_spec.load_spec(task["spec_json"]).get("checks") or []
        contract = latest_results(conn, task_id)
        if not planned or not contract or contract["failed"] or not contract["passed"]:
            return None
        project_id = task["project_id"]
        zh = _project_is_chinese(project_id)
        summary = (f"QA 两次都没能完成方法审查；任务合同的系统检查全部通过（{contract['passed']} 项），按系统检查结果通过。方法审查未完成，标为未核实。"
                   if zh else f"QA could not finish its method review twice; all {contract['passed']} contract checks passed, so the Task "
                   "passes on the system's checks. The method review is marked unverified.")
        stamp = now_iso()
        execution_id = str(specialist_execution.get("execution_id") or "") or None
        conn.execute("INSERT INTO sys_task_quality_reviews(id,project_id,task_id,execution_id,execution_job_id,reviewer_agent_id,test_level,status,summary,findings_json,evidence_json,created_at,failure_kind) VALUES(?,?,?,?,NULL,NULL,'task','passed',?,?,'[]',?,'qa_incomplete')",
                     (new_id(), project_id, task_id, execution_id, summary,
                      json.dumps(["未核实：方法审查（QA 未完成）" if zh else "Unverified: method review (QA did not finish)"], ensure_ascii=False), stamp))
        conn.execute("UPDATE sys_tasks SET status='completed',qa_status='passed',actual_completion=?,updated_at=? WHERE id=?", (stamp, stamp, task_id))
        if execution_id:
            conn.execute("UPDATE sys_task_execution_results SET review_status='accepted',review_comment=?,reviewed_at=? WHERE execution_id=? AND review_status='pending'", (summary, stamp, execution_id))
        _refresh_project_orchestration_context(conn, project_id)
    logger.info("[QA] task=%s accepted on contract checks after two incomplete QA reviews", task_id)
    return {"decision": "pass", "summary": summary, "failure_kind": "qa_incomplete", "unverified": ["method_review"]}


def _project_data_facts(project_id: str, exclude: set[str] | None = None) -> list[str]:
    """Code-computed numbers for the project's CSV/Excel files (see deliverable_checks.data_facts)."""
    folder = _project_artifact_dir(project_id)
    try:
        paths = sorted(path for path in folder.iterdir()
                       if path.is_file() and not path.name.startswith(".") and path.name not in (exclude or set()))
        return data_facts(paths)
    except Exception:
        logger.exception("Data facts failed for project %s", project_id)
        return []


REPORT_NOTE = (
    "THIS TASK DELIVERS A REPORT (PDF/HTML). Steps: (1) python_run: read the result files, save each chart as PNG "
    "(fig.savefig('artifacts/<name>.png', dpi=150)) and print the numbers you will quote; (2) report_build with output, "
    "title and the whole report as Markdown (## sections, paragraphs, - bullets, ![caption](<name>.png), tables). "
    "Do not build PDFs with pypdf, fitz or hand-written PDF code. excel_report_from_csv writes only .xlsx, even if the "
    "description mentions it."
)


def _report_outputs(task: dict[str, Any]) -> list[str]:
    try:
        names = list(json.loads(task.get("deliverables_json") or "[]"))
    except (TypeError, ValueError):
        names = []
    from ..services import task_spec as spec_module
    names += [item.get("file", "") for item in spec_module.load_spec(task.get("spec_json")).get("outputs", [])]
    return [str(name) for name in names if str(name).lower().endswith((".pdf", ".html", ".htm"))]


ACCEPTANCE_NOTE = (
    "FIRST AGREE ON DONE: after reading your input files and before doing the work, call propose_acceptance with 2-5 plain "
    "statements of how the result can be judged right, and add structured checks from this catalogue only where one fits "
    "(the system validates them on the real files; any it cannot run are dropped, never held against you). "
    "If the Task produces a model or a forecast, the statements must say how its accuracy is measured, on which data it was "
    "not fitted on, and, when several models are compared, that they are scored on the same data with the same metrics:\n"
)


async def _call_acceptance_draft(model: str, system: str, user: str) -> str:
    """One call without tools that drafts acceptance criteria. Patched in tests."""
    return await _call_model_once(model, system, user)


async def _system_drafted_acceptance(project_id: str, task_id: str, model: str, task_text: str,
                                     facts: list[str]) -> str:
    """V2.22.8.0: the system agrees on done before the work (it no longer waits for the Specialist
    to call propose_acceptance; 2 of 6 did in the last project). Never blocks: '' on any failure."""
    from .checks import catalogue_text
    from .completion_checks import draft_acceptance, drafted_acceptance_note
    from ..tools.task_check_tools import store_acceptance
    try:
        drafted = await asyncio.wait_for(draft_acceptance(
            lambda system, user: _call_acceptance_draft(model, system, user), task_text, facts, catalogue_text()), 240)
    except Exception as exc:
        logger.info("[ACCEPTANCE] task=%s draft failed (%s); the Specialist proposes it", task_id, type(exc).__name__)
        return ""
    if not drafted:
        return ""
    try:
        store_acceptance(project_id, task_id, drafted["criteria"], drafted.get("checks") or [], source="system")
    except Exception:
        logger.exception("Drafted acceptance could not be saved for task %s", task_id)
        return ""
    logger.info("[ACCEPTANCE] task=%s drafted by the system: %s", task_id, drafted["criteria"])
    return drafted_acceptance_note(drafted["criteria"], _project_is_chinese(project_id))


SELF_CHECK_NOTE = (
    "BEFORE YOU FINISH: call run_task_checks once your files are written. It runs this Task's contract checks on the "
    "real files and tells you what failed with expected and actual values. Fix what failed and call it again; the system "
    "runs the same checks when you finish, and a failed check sends the Task back. Leave enough rounds for this."
)


SYSTEM_FACTS_NOTE = (
    "system_facts were computed by code from the real files in artifacts/ (row counts, column totals, "
    "totals per group, the largest group). Use these numbers as they are; do not re-compute them yourself."
)


def _system_check_facts(project_id: str, task_row: Any) -> list[str]:
    folder = _project_artifact_dir(project_id)
    paths = [folder / name for name in _deliverable_file_names(task_row["deliverables_json"]) if (folder / name).is_file()]
    try:
        return check_deliverables(paths)["facts"] if paths else []
    except Exception:
        logger.exception("System deliverable check failed for task %s", task_row["id"])
        return []


_ARTIFACT_EXT = (".xlsx", ".csv", ".json", ".txt", ".md")
# V2.19.2.1: the same file types the planner accepts. With only xlsx/csv/json/txt/md
# here, a Task whose deliverable was eda_report.pdf had "no files" to check, so a
# reply that produced nothing counted as success and went to QA.
_ARTIFACT_NAME_RE = re.compile(r"([^\s/\\:*?\"<>|，。；、（）()\[\]]+\.(?:xlsx|xlsm|csv|json|txt|md|py|ipynb|pdf|docx|pptx|png|jpe?g|svg|html|zip|parquet|sql))\b", re.IGNORECASE)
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


# --- The user's uploaded files (V2.19.2.1) -----------------------------------------
# A file attached in the Project's chat was registered and profiled, but never put
# where a Specialist can read it: python_run works in the Project's artifacts folder
# (and on macOS may read nothing else). The Data Analyst found no data, generated
# a 1000-row "retail_sales_data.csv" of its own and analysed that instead of the
# user's 1200-row file. The attachments are now copied in before every Task.

_INPUT_FILE_EXT = {".csv", ".tsv", ".xlsx", ".xlsm", ".xls", ".json", ".txt", ".md", ".parquet", ".pdf", ".docx", ".pptx"}


def _project_input_files(project_id: str) -> list[Path]:
    """Files attached in the Project's chats, oldest first, as paths inside the workspace."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT m.metadata_json FROM sys_chat_messages m JOIN sys_chats c ON c.id=m.chat_id "
            "WHERE c.project_id=? AND m.role='user' AND m.metadata_json LIKE '%chat_attachments/%' ORDER BY m.created_at",
            (project_id,),
        ).fetchall()
    root = get_agent_workspace().resolve()
    attachments = (root / "chat_attachments").resolve()
    found: list[Path] = []
    for row in rows:
        try:
            files = (json.loads(row["metadata_json"] or "{}") or {}).get("context_files") or []
        except (TypeError, json.JSONDecodeError):
            continue
        for relative in files if isinstance(files, list) else []:
            path = (root / str(relative)).resolve()
            if attachments not in path.parents or not path.is_file() or path.suffix.lower() not in _INPUT_FILE_EXT:
                continue
            if path not in found:
                found.append(path)
    return found


def _sync_project_input_files(project_id: str) -> list[str]:
    """Copy the Project's attachments into its artifacts folder; return their names there."""
    import shutil
    try:
        sources = _project_input_files(project_id)
    except Exception:
        logger.exception("Reading the input files of project %s failed", project_id)
        return []
    folder = _project_artifact_dir(project_id)
    if not sources:
        return [name for name in _bound_input_names(project_id) if (folder / name).is_file()]
    folder.mkdir(parents=True, exist_ok=True)
    with connect() as conn:
        deliverables = {name.lower() for row in conn.execute("SELECT deliverables_json FROM sys_tasks WHERE project_id=?", (project_id,))
                        for name in _deliverable_file_names(row["deliverables_json"])}
    names: list[str] = []
    from ..services.input_resolver import base_name
    for source in sources:
        # V2.22.3.0: an upload stored as "x (2).csv" is the user's "x.csv".
        target = folder / base_name(source.name)
        try:
            if not target.exists():
                shutil.copy2(source, target)
            elif target.stat().st_size != source.stat().st_size and source.name.lower() not in deliverables:
                # The user's file wins over anything else written under its name.
                shutil.copy2(source, target)
        except OSError:
            logger.exception("Copying input file %s into project %s failed", source.name, project_id)
            continue
        if target.name not in names:
            names.append(target.name)
    for name in _bound_input_names(project_id):
        if name not in names and (folder / name).is_file():
            names.append(name)
    return names


def _bound_input_names(project_id: str) -> list[str]:
    """Input files confirmed on the project card (V2.22.3.0), already copied into the folder."""
    try:
        with connect() as conn:
            rows = conn.execute("SELECT selection_json FROM sys_project_resource_bindings WHERE project_id=? AND purpose='input' "
                                "AND status='active' ORDER BY created_at", (project_id,)).fetchall()
    except Exception:
        return []
    names = []
    for row in rows:
        try:
            name = str((json.loads(row["selection_json"] or "{}") or {}).get("name") or "")
        except ValueError:
            continue
        if name and name not in names:
            names.append(name)
    return names


def _input_files_note(names: list[str]) -> str:
    return ("INPUT DATA: the user's files are already in the working folder: " + ", ".join(names) + ". "
            "Read the data from these files (system_facts shows their columns). Never generate, simulate or invent data, "
            "and never create a sample or placeholder dataset in their place. If a needed file or column is missing, "
            "stop and say exactly what is missing.")


def _task_spec_context(project_id: str, task: dict[str, Any]) -> tuple[str, str]:
    from ..services import task_spec
    spec = task_spec.load_spec(task.get("spec_json"))
    with connect() as conn:
        names = {row["id"]: row["name"] for row in conn.execute("SELECT id,name FROM sys_tasks WHERE project_id=?", (project_id,))}
        row = conn.execute("SELECT planning_approach FROM sys_projects WHERE id=?", (project_id,)).fetchone()
    # Inputs name their source by task_key at planning time; show the Task name instead when known.
    return task_spec.render_spec(spec, names), str(row["planning_approach"] or "").strip()[:2000] if row else ""


_PREVIOUS_SCRIPT_CHARS = 8000


def _previous_script_note(project_id: str, task_id: str) -> str:
    """V2.19.2.1: a retry starts from the last script instead of a blank page.

    A 4B model rewrote a ~1000-token script every round, 3-4 minutes each, and
    each rewrite brought a new bug; two attempts ran out of time this way.
    """
    from ..tools.python_tools import load_saved_script
    saved = load_saved_script(get_agent_workspace(), project_id, task_id)
    if not saved:
        return ""
    code = saved["code"]
    if len(code) > _PREVIOUS_SCRIPT_CHARS:
        code = code[:_PREVIOUS_SCRIPT_CHARS] + "\n# …(rest of the saved script not shown)"
    error = saved["error"].strip()
    status = f"It failed with:\n{error}" if error else "It ran without an error; QA or a check still found a problem (see previous_attempt_error)."
    return (
        "PREVIOUS SCRIPT: the last attempt's script is saved. Do not write a new script from scratch: fix this one "
        "with python_patch_run, changing only the lines that are wrong (exact old text -> new text), then check the output.\n"
        f"{status}\n```python\n{code}\n```"
    )


def _task_scope_note(project_id: str, task_id: str) -> str:
    """V2.19.2.1: name what the other Tasks own, so a Specialist stays in its lane.

    The EDA Task fitted regression models (Task 2's job) and failed on that code.
    """
    with connect() as conn:
        rows = conn.execute(
            "SELECT id,name,deliverables_json FROM sys_tasks WHERE project_id=? AND id!=? AND status!='cancelled' ORDER BY created_at,rowid",
            (project_id, task_id),
        ).fetchall()
    lines = []
    for row in rows[:10]:
        files = _deliverable_file_names(row["deliverables_json"])
        lines.append(f"- {row['name']}" + (f" ({', '.join(files[:3])})" if files else ""))
    if not lines:
        return ""
    return ("SCOPE: do only what this Task asks and produce only its deliverables. The work below belongs to other Tasks "
            "of this Project and is done there; do not do it here, even partly (for example, no modelling in a data "
            "exploration Task):\n" + "\n".join(lines))


def _self_check_passed_after(task_id: str, files: list[Path], started_at_ts: float) -> bool:
    """The Specialist's own run_task_checks passed in this job, after it last wrote the files:
    the work was finished and checked; only the final message is missing."""
    from datetime import datetime
    with connect() as conn:
        row = conn.execute("SELECT failed,passed,created_at FROM sys_task_check_results WHERE task_id=? AND stage='self_check' "
                           "ORDER BY created_at DESC LIMIT 1", (task_id,)).fetchone()
    if not row or row["failed"] or not row["passed"]:
        return False
    try:
        checked = datetime.fromisoformat(str(row["created_at"]).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return False
    if checked < started_at_ts - _MTIME_TOLERANCE_SECONDS:
        return False
    try:
        last_write = max(path.stat().st_mtime for path in files)
    except OSError:
        return False
    return checked + 1 >= last_write


def _previous_progress_note(task_id: str, current_job_id: str | None) -> str:
    """V2.22.1.0: what the previous attempt finished, saved when it ran out or got stuck."""
    from ..agents.progress import note_from_summary
    with connect() as conn:
        row = conn.execute(
            "SELECT c.checkpoint_type,c.state_json FROM sys_task_execution_checkpoints c JOIN sys_task_execution_jobs j ON j.id=c.execution_job_id "
            "WHERE j.task_id=? AND j.id!=? AND c.checkpoint_type IN ('budget_exhausted','stalled','progress') "
            "ORDER BY c.created_at DESC LIMIT 1", (task_id, current_job_id or "")).fetchone()
    if not row:
        return ""
    try:
        summary = json.loads(row["state_json"] or "{}")
    except ValueError:
        return ""
    return note_from_summary(summary, row["checkpoint_type"])


def _files_of_other_tasks(project_id: str, task_id: str) -> set[str]:
    """Deliverable and output file names of every other Task in the Project."""
    from ..services import task_spec
    names: set[str] = set()
    with connect() as conn:
        rows = conn.execute("SELECT deliverables_json,spec_json FROM sys_tasks WHERE project_id=? AND id!=? AND status!='cancelled'",
                            (project_id, task_id)).fetchall()
    for row in rows:
        names.update(_deliverable_file_names(row["deliverables_json"] or "[]"))
        names.update(str(item.get("file") or "") for item in task_spec.load_spec(row["spec_json"]).get("outputs", []))
    names.discard("")
    return names


_SYSTEM_FAULT_RE = re.compile(r"RemoteProtocolError|ConnectError|ConnectTimeout|ReadError|WriteError|Server disconnected|"
                              r"Connection (?:refused|reset)|HTTPStatusError: Server error '5\d\d|EOF\b", re.IGNORECASE)


def _is_system_fault(message: Any) -> bool:
    """An attempt that ended because the machinery broke (Ollama's runner exited, a dropped
    connection), not because of the work."""
    return bool(_SYSTEM_FAULT_RE.search(str(message or "")))


def _task_run_started_ts(task_id: str, job_started_ts: float) -> float:
    """When the work now being judged began.

    V2.22.5.4: deliverables used to count only when written during the current attempt. An attempt
    that wrote every file and then died on a system fault (Ollama's runner exited) left the next
    attempt with files it checked (run_task_checks: PASS) but was told were missing, and the Task was
    blocked. Attempts that ended on a system fault do not end the work: the window starts after the
    last attempt that ended for a reason of the work itself (QA rejected it, a check failed, a file
    was missing), or after the last reset. Files written before that still do not count, so a
    rejected file must be written again.
    """
    from datetime import datetime

    def _ts(value: Any) -> float | None:
        try:
            return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
        except (TypeError, ValueError):
            return None
    try:
        with connect() as conn:
            reset = conn.execute("SELECT MAX(created_at) FROM sys_activity_logs WHERE task_id=? AND action='task.reset_for_rerun'",
                                 (task_id,)).fetchone()[0] or ""
            rows = conn.execute("SELECT attempt_number,execution_status,started_at,error_message FROM sys_task_executions "
                                "WHERE task_id=? AND started_at>=? ORDER BY attempt_number", (task_id, reset)).fetchall()
    except Exception:
        return job_started_ts
    window: list[Any] = []
    for row in rows:
        if _ts(row["started_at"]) is not None and _ts(row["started_at"]) >= job_started_ts - _MTIME_TOLERANCE_SECONDS:
            break   # the attempt running now
        window.append(row)
        if not (row["execution_status"] == "failed" and _is_system_fault(row["error_message"])):
            window = []   # this attempt ended on the work itself: what follows starts afresh
    started = _ts(window[0]["started_at"]) if window else None
    return min(job_started_ts, started) if started else job_started_ts


def stale_deliverables(project_id: str, task_row: Any, run_started_ts: float) -> list[tuple[str, float]]:
    """Deliverables that exist but were written before the work now being judged began."""
    _found, missing = _verify_deliverables(project_id, task_row, run_started_ts)
    folder = _project_artifact_dir(project_id)
    stale: list[tuple[str, float]] = []
    for name in missing:
        try:
            stat = (folder / name).stat()
        except OSError:
            continue
        if stat.st_size > 0:
            stale.append((name, stat.st_mtime))
    return stale


def _verify_deliverables(project_id: str, task_row: Any, started_at_ts: float) -> tuple[list[Path], list[str]]:
    """Return (found_paths, missing_names) for file deliverables produced by this job.

    A file only counts when it exists in workspaces/{project_id}/artifacts, is
    non-empty and was modified after this job started (old files cannot be
    passed off as new output).
    """
    names = _deliverable_file_names(task_row["deliverables_json"] if "deliverables_json" in task_row.keys() else "[]")
    # V2.22.0.2: files another Task produces are this Task's inputs, even when the plan lists
    # them among its deliverables (a final QA Task listing every file it checks). Only the
    # files this Task makes must be new.
    upstream = _files_of_other_tasks(project_id, task_row["id"]) if "id" in task_row.keys() else set()
    own = [name for name in names if name not in upstream]
    if own or not names:
        names = own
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


def _new_artifact_files(project_id: str, started_at_ts: float) -> list[Path]:
    """Files this job wrote in the artifacts folder (top level, not hidden, not the user's inputs)."""
    folder = _project_artifact_dir(project_id)
    try:
        inputs = {path.name.lower() for path in _project_input_files(project_id)}
    except Exception:
        inputs = set()
    found: list[Path] = []
    try:
        entries = sorted(folder.iterdir())
    except OSError:
        return []
    for path in entries:
        try:
            if (path.is_file() and not path.name.startswith(".") and path.name.lower() not in inputs
                    and path.stat().st_size > 0 and path.stat().st_mtime >= started_at_ts - _MTIME_TOLERANCE_SECONDS):
                found.append(path)
        except OSError:
            continue
    return found[:20]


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
        ORDER BY t.created_at,t.rowid
    """, (project_id,)).fetchall()
    ready = [dict(row) for row in rows]
    # V2.19.2.4: a final QA / acceptance Task checks everything, so it waits for every
    # other Task, whatever dependencies the plan gave it. The planner had given
    # "QA: Deliverable Verification" priority critical and a dependency on Task 1 only,
    # so it started right after Task 1 with four Tasks still to do.
    if any(_is_final_qa_task(task) for task in ready):
        unfinished = conn.execute(
            "SELECT id,name,required_capabilities_json FROM sys_tasks WHERE project_id=? AND status NOT IN ('completed','cancelled')",
            (project_id,),
        ).fetchall()
        waiting = [task for task in ready if not _is_final_qa_task(task)
                   or not any(row["id"] != task["id"] and not _is_final_qa_task(dict(row)) for row in unfinished)]
        in_progress = any(row for row in conn.execute(
            "SELECT 1 FROM sys_tasks WHERE project_id=? AND status IN ('in_progress','under_review') LIMIT 1", (project_id,)))
        # Safety valve: never leave nothing runnable (e.g. a work Task that waits for the QA Task).
        ready = waiting if waiting or in_progress else ready
    return ready


def _is_final_qa_task(task: dict[str, Any]) -> bool:
    from ..services.requirements import _is_qa_task
    return _is_qa_task(task)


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
    # Legacy sys_agents permission labels and common database wording. Read-only
    # SQLite access is granted by the data_analysis capability (sqlite_query).
    "database:read": "data_analysis",
    "database_read": "data_analysis",
    "database_query": "data_analysis",
    "database_analysis": "data_analysis",
    "database_inspection": "data_analysis",
    "schema_inspection": "data_analysis",
    "schema_review": "data_analysis",
    "sql_query": "data_analysis",
    "sqlite_query": "data_analysis",
    "data:analysis": "data_analysis",
    "excel": "excel_processing",
    "excel_export": "excel_processing",
    "excel:write": "excel_processing",
    "spreadsheet": "excel_processing",
}

# Deliverable file types that need a specific capability even when the Task
# Plan declared none, so an .xlsx task is not handed to an arbitrary Specialist.
_DELIVERABLE_CAPABILITIES = {
    ".xlsx": "excel_processing", ".xlsm": "excel_processing", ".xls": "excel_processing",
}


def _deliverable_capabilities(deliverables_json: Any) -> set[str]:
    caps: set[str] = set()
    for name in _deliverable_file_names(deliverables_json):
        suffix = Path(str(name)).suffix.lower()
        if suffix in _DELIVERABLE_CAPABILITIES:
            caps.add(_DELIVERABLE_CAPABILITIES[suffix])
    return caps


# Capabilities every Specialist has; they say nothing about who fits a Task best.
_GENERIC_CAPABILITIES = {"python_execution"}


def _agent_named_in_text(agent: dict[str, Any], text: str) -> bool:
    names = {str(agent.get("agent_id") or ""), str(agent.get("display_name") or "")}
    for name in names:
        name = name.casefold().strip()
        if len(name) >= 3 and (name in text or name.replace("_", " ") in text):
            return True
    return False


def _canonical_task_capabilities(values: set[str]) -> set[str]:
    from ..capability_catalog import canonical_capability
    return {canonical_capability(_CAPABILITY_ALIASES.get(value, value)) for value in values}


# Words a model uses for an analysis Task when it invents a capability name
# ("regression_analysis", "forecasting", "report_generation"). Only unambiguous
# words: a name that matches none of them is still dropped and reported.
_CAPABILITY_KEYWORDS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Checked in this order: "regression_validation" is QA work, not analysis.
    (re.compile(r"(^|_)qa(_|$)|quality|validat|verif|code_?review", re.IGNORECASE), "quality_assurance"),
    (re.compile(r"regress|forecast|predict|statist|feature|explorat|(^|_)eda(_|$)|correlat|time_?series|machine_?learn|modell?ing|analys|analyt", re.IGNORECASE), "data_analysis"),
    (re.compile(r"report|document|markdown|write_?up", re.IGNORECASE), "workspace_file_management"),
    (re.compile(r"pandas|numpy|python|script", re.IGNORECASE), "python_execution"),
)
# A Task keeps at most one guessed capability, the first of these: several
# guesses together could describe work no single Specialist covers.
_GUESS_PRIORITY = ("quality_assurance", "data_analysis", "workspace_file_management", "python_execution")


def normalize_capabilities(values: Any) -> tuple[list[str], dict[str, str], list[str]]:
    """Check Task capabilities against the system's live capability list.

    Returns (kept, corrected, unknown): known synonyms, and names built from an
    unambiguous work word (see _CAPABILITY_KEYWORDS), are corrected to their
    capability ID and reported; names that are neither are dropped and
    reported, never guessed, so a wrong guess cannot route a Task to the wrong
    Specialist.
    """
    from ..capability_catalog import get_assignable_capability_ids
    known = get_assignable_capability_ids()
    if isinstance(values, str):
        values = [item for item in re.split(r"[,，\s]+", values) if item]
    kept: list[str] = []
    corrected: dict[str, str] = {}
    unknown: list[str] = []
    guessed: dict[str, str] = {}
    for raw in values or []:
        name = str(raw or "").strip()
        if not name:
            continue
        lowered = name.lower()
        canonical = name if name in known else _CAPABILITY_ALIASES.get(name, _CAPABILITY_ALIASES.get(lowered, lowered))
        if canonical not in known:
            guess = next((capability for pattern, capability in _CAPABILITY_KEYWORDS if pattern.search(lowered)), None)
            if guess in known:
                guessed[name] = guess
                continue
        if canonical in known:
            if canonical != name:
                corrected[name] = canonical
            if canonical not in kept:
                kept.append(canonical)
        else:
            unknown.append(name)
    if guessed and kept:
        # Real capability IDs were given: guesses would only narrow the Specialists.
        unknown.extend(guessed)
    elif guessed:
        chosen = next(capability for capability in _GUESS_PRIORITY if capability in guessed.values())
        for name, capability in guessed.items():
            if capability == chosen:
                corrected[name] = capability
            else:
                unknown.append(name)
        if chosen not in kept:
            kept.append(chosen)
    return kept, corrected, unknown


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


def _task_check_overview(conn, project_id: str) -> dict[str, Any]:
    """V2.22.0.0: per Task, the contract as plain lines and the latest system check results."""
    from ..services import task_spec
    from .checks import contract_checks, describe
    from .contracts import latest_results
    overview: dict[str, Any] = {}
    for row in conn.execute("SELECT id,spec_json FROM sys_tasks WHERE project_id=?", (project_id,)).fetchall():
        spec = task_spec.load_spec(row["spec_json"])
        planned = [describe(check) for check in contract_checks(spec)] if spec else []
        latest = latest_results(conn, row["id"])
        progress = conn.execute(
            "SELECT c.checkpoint_type,c.state_json,c.created_at FROM sys_task_execution_checkpoints c JOIN sys_task_execution_jobs j ON j.id=c.execution_job_id "
            "WHERE j.task_id=? AND c.checkpoint_type IN ('budget_exhausted','stalled','progress') ORDER BY c.created_at DESC LIMIT 1", (row["id"],)).fetchone()
        progress_view = None
        if progress:
            try:
                state = json.loads(progress["state_json"] or "{}")
            except ValueError:
                state = {}
            progress_view = {"kind": progress["checkpoint_type"], "at": progress["created_at"], "stuck_reason": state.get("stuck_reason") or "",
                             "files_written": state.get("files_written") or {}, "errors": state.get("errors") or {},
                             "effort": state.get("effort"), "tool_calls": state.get("tool_calls")}
        if planned or latest or progress_view:
            overview[row["id"]] = {"planned": planned, "latest": latest, "progress": progress_view}
    return overview


def execution_overview(project_id: str) -> dict[str, Any]:
    with connect() as conn:
        project = _require_project(conn, project_id)
    _activate_initial_prompt_if_needed(project_id, source="execution_overview")

    with connect() as conn:
        project = _require_project(conn, project_id)
        lifecycle = conn.execute("SELECT lifecycle_status FROM sys_project_lifecycle WHERE project_id=?", (project_id,)).fetchone()
        counts = {row["status"]: row["n"] for row in conn.execute("SELECT status,COUNT(*) AS n FROM sys_tasks WHERE project_id=? GROUP BY status", (project_id,)).fetchall()}
        cancelled = counts.get("cancelled", 0)
        total = sum(counts.values()) - cancelled
        completed = counts.get("completed", 0)
        active_run = conn.execute("SELECT * FROM sys_project_execution_runs WHERE project_id=? AND status='active' ORDER BY started_at DESC LIMIT 1", (project_id,)).fetchone()
        latest_run = conn.execute("SELECT * FROM sys_project_execution_runs WHERE project_id=? ORDER BY started_at DESC LIMIT 1", (project_id,)).fetchone()
        recent = conn.execute("""SELECT e.id AS execution_id,e.task_id,e.agent_id,e.attempt_number,e.execution_status,e.started_at,e.completed_at,e.error_message,r.id AS result_id,r.review_status,r.result_text,r.review_comment
            FROM sys_task_executions e LEFT JOIN sys_task_execution_results r ON r.execution_id=e.id
            JOIN sys_tasks t ON t.id=e.task_id WHERE t.project_id=? ORDER BY e.started_at DESC LIMIT 30""", (project_id,)).fetchall()
        qa_reviews = conn.execute("SELECT q.*,a.name AS reviewer_name,a.role AS reviewer_role FROM sys_task_quality_reviews q LEFT JOIN sys_agents a ON a.id=q.reviewer_agent_id WHERE q.project_id=? ORDER BY q.created_at DESC LIMIT 100", (project_id,)).fetchall()
        qa_counts = {row["qa_status"]: row["n"] for row in conn.execute("SELECT qa_status,COUNT(*) AS n FROM sys_tasks WHERE project_id=? GROUP BY qa_status", (project_id,)).fetchall()}
        ready = _ready_tasks(conn, project_id)
        task_checks = _task_check_overview(conn, project_id)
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
        "task_counts": counts, "task_total": total, "cancelled_tasks": cancelled, "completed_tasks": completed,
        "progress_percent": round(completed / total * 100, 1) if total else 0,
        "ready_tasks": ready, "recent_executions": [_localized_execution(dict(row)) for row in recent],
        "qa_reviews": [{**dict(row), "findings": json.loads(row["findings_json"] or "[]"), "evidence": json.loads(row["evidence_json"] or "[]")} for row in qa_reviews], "qa_counts": qa_counts,
        "task_checks": task_checks,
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
        try:
            # Projects planned before V2.16.0.2 (or edited since) may lack "wait for
            # the task that produces this file" links; add them before dispatching.
            added = infer_file_dependencies(conn, project_id) + final_qa_dependencies(conn, project_id)
            if added:
                logger.info("[DEPENDENCIES] project=%s added on start/resume: %s", project_id, added)
        except Exception:
            logger.exception("File dependency check failed for %s", project_id)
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
    tasks = [dict(row) for row in conn.execute("SELECT id,name,status,priority,retry_count FROM sys_tasks WHERE project_id=? ORDER BY created_at,rowid", (project_id,)).fetchall()]
    # The real reason a Task failed (e.g. a model timeout), so the Main Agent can
    # answer "why is it stuck" from facts instead of guessing from chat history.
    last_errors = _task_last_errors(conn, project_id)
    for task in tasks:
        if last_errors.get(task["id"]) and task["status"] != "completed":
            task["last_error"] = last_errors[task["id"]]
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
        task_rows = conn.execute("SELECT id,name,status,priority FROM sys_tasks WHERE project_id=? ORDER BY created_at,rowid", (project_id,)).fetchall()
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
        tasks = conn.execute("SELECT * FROM sys_tasks WHERE project_id=? AND status IN ('not_started','rework_required') ORDER BY created_at,rowid", (project_id,)).fetchall()
        assigned: list[dict[str, Any]] = []; unresolved: list[dict[str, Any]] = []
        for task in tasks:
            current = conn.execute("SELECT agent_id FROM sys_task_assignments WHERE task_id=? AND assignment_type='primary' AND unassigned_at IS NULL ORDER BY assigned_at DESC LIMIT 1", (task["id"],)).fetchone()
            if current and not payload.overwrite_existing:
                assigned.append({"task_id": task["id"], "agent_id": current["agent_id"], "status": "kept_existing"}); continue
            required = set(json.loads(task["required_capabilities_json"] or "[]"))
            canonical_required = _canonical_task_capabilities(required)
            required_tools = set(json.loads(task["required_tools_json"] or "[]"))
            preferred = _deliverable_capabilities(task["deliverables_json"] if "deliverables_json" in task.keys() else "[]")
            candidates = []
            for agent in specialists:
                caps = _canonical_task_capabilities(set(agent.get("capabilities") or []))
                tools = set(agent.get("effective_tools") or [])
                if canonical_required.issubset(caps) and required_tools.issubset(tools):
                    candidates.append(agent)
            if not candidates and (required or required_tools):
                unresolved.append({"task_id": task["id"], "task_name": task["name"], "required_capabilities": sorted(required), "canonical_capabilities": sorted(canonical_required), "required_tools": sorted(required_tools), "reason": "No enabled configured Specialist satisfies all declared requirements after known legacy capability aliases were normalised."}); continue
            if not candidates:
                # No declared requirements: any producing Specialist may take it, but never QA.
                candidates = [agent for agent in specialists if "quality_assurance" not in set(agent.get("capabilities") or [])] or specialists
            if "quality_assurance" not in canonical_required:
                # Every Specialist has python_execution, so a task declaring only that
                # would otherwise be open to the QA Agent, which must stay independent.
                candidates = [agent for agent in candidates if "quality_assurance" not in set(agent.get("capabilities") or [])] or candidates
            if not candidates:
                unresolved.append({"task_id": task["id"], "task_name": task["name"], "reason": "No enabled Specialist Agent with a configured model."}); continue
            task_text = f"{task['name']} {task['description'] or ''}".casefold()
            specific_required = canonical_required - _GENERIC_CAPABILITIES
            # Deterministic best-fit: an Agent named in the Task text first, then the
            # agent covering the most specific declared capabilities/tools (generic
            # ones like python_execution do not discriminate), then the capability
            # its deliverable file type needs (e.g. .xlsx), then stable ID order.
            chosen = sorted(candidates, key=lambda a: (
                0 if _agent_named_in_text(a, task_text) else 1,
                -len(specific_required.intersection(set(a.get("capabilities") or []))) - len(required_tools.intersection(set(a.get("effective_tools") or []))),
                -len(preferred.intersection(set(a.get("capabilities") or []))),
                a["agent_id"],
            ))[0]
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


# Failures that mean "the Specialist could not do it this way", not a transient
# glitch: repeating the same Task text reproduces them (6 times in a row in one run).
NO_PROGRESS_MARKERS = ("tool-call limit", "time budget", "缺少交付物", "Missing deliverables",
                       "Invalid tool-call JSON", "Specialist is stuck")


def is_no_progress_error(text: Any) -> bool:
    value = str(text or "")
    return any(marker in value for marker in NO_PROGRESS_MARKERS)


def task_stuck_reason(conn, task_id: str) -> str | None:
    """Why re-queuing this Task unchanged would fail again, or None.

    A Task is stuck when its latest attempt ran out of rounds/time or produced no
    deliverable, or when QA rejected its latest result, and nothing about the
    Task (assignment) changed since then.
    """
    task = conn.execute("SELECT qa_status FROM sys_tasks WHERE id=?", (task_id,)).fetchone()
    if not task:
        return None
    latest = conn.execute(
        "SELECT execution_status,error_message,COALESCE(completed_at,started_at) AS ended FROM sys_task_executions "
        "WHERE task_id=? ORDER BY attempt_number DESC LIMIT 1",
        (task_id,),
    ).fetchone()
    reason = None
    if latest and latest["execution_status"] == "failed" and is_no_progress_error(latest["error_message"]):
        reason = str(latest["error_message"])[:200]
    elif task["qa_status"] == "failed":
        reason = "QA rejected the latest result"
    if not reason:
        return None
    if latest:
        reassigned = conn.execute(
            "SELECT 1 FROM sys_task_assignments WHERE task_id=? AND unassigned_at IS NULL AND assigned_at>?",
            (task_id, latest["ended"]),
        ).fetchone()
        if reassigned:
            return None
        if _agent_model_changed_since_failure(conn, task_id):
            return None
    return reason


def _agent_model_changed_since_failure(conn, task_id: str) -> bool:
    """True when the assigned Agent now uses a different model than in its latest failed attempt.

    Switching the model in Agent Management is a real change: a Task that a
    small model could not do may well pass with another one.
    """
    try:
        row = conn.execute(
            "SELECT result_json FROM sys_task_execution_results WHERE task_id=? ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (task_id,),
        ).fetchone()
        result = json.loads(row["result_json"] or "{}") if row else {}
        used_model, agent_id = result.get("model"), result.get("agent_id")
        if not used_model or not agent_id:
            return False
        agent = _agent_registry().get(str(agent_id))
        current = getattr(agent, "model", None) if agent else None
        return bool(current and current != used_model)
    except Exception:
        logger.debug("Model-change check failed for task %s", task_id, exc_info=True)
        return False


def latest_failure_evidence(conn, task_id: str, limit: int = 3) -> list[str]:
    """The last failing tool results of the Task's latest Specialist job (stderr, errors)."""
    job = conn.execute(
        "SELECT j.id FROM sys_task_execution_jobs j JOIN sys_agents a ON a.id=j.assigned_agent_id "
        "WHERE j.task_id=? AND a.role!='qa_agent' ORDER BY j.created_at DESC, j.rowid DESC LIMIT 1",
        (task_id,),
    ).fetchone()
    if not job:
        return []
    evidence: list[str] = []
    for row in conn.execute(
        "SELECT content FROM sys_task_execution_messages WHERE execution_job_id=? AND role='tool' ORDER BY sequence_no DESC",
        (job["id"],),
    ):
        content = str(row["content"] or "")
        if '"success": false' not in content and "Traceback" not in content:
            continue
        try:
            data = json.loads(content)
            inner = data.get("result") if isinstance(data.get("result"), dict) else data
            text = str(inner.get("stderr") or inner.get("error") or data.get("error") or "")
        except (TypeError, ValueError):
            text = content
        text = text.strip().splitlines()[-1] if text.strip() else ""
        tool = ""
        try:
            tool = str(json.loads(content).get("tool") or "")
        except (TypeError, ValueError):
            pass
        if text:
            evidence.append(f"{tool}: {text[:240]}" if tool else text[:240])
        if len(evidence) >= limit:
            break
    return list(reversed(evidence))


QA_FEEDBACK_NOTE = (
    "QA can be wrong. Check every QA finding against system_facts and the input files before changing anything. "
    "Fix each finding that is right. If a finding is wrong, keep your correct result and end your final answer with "
    "one line 'DISPUTE: <which finding is wrong> — <the evidence, e.g. the system_facts number>'. Only dispute a "
    "finding you have checked."
)
RETRY_STALE_FILES_NOTE = (
    "Files already in artifacts/ come from earlier failed attempts and may be wrong. "
    "Regenerate every deliverable from scratch in this attempt; do not reuse or patch them."
)


def _latest_attempt_feedback(conn, task_id: str, current_job_id: str) -> str:
    """Why the most recent earlier attempt was not accepted, and nothing older.

    Retries used to receive the newest failed job error *plus* the newest failed
    QA review, even when that review belonged to a much older attempt, so the
    model kept chasing a result that no longer existed ("196 records").
    """
    previous = conn.execute(
        "SELECT id,status,error_message,created_at FROM sys_task_execution_jobs "
        "WHERE task_id=? AND id!=? AND COALESCE(assigned_agent_id,'') NOT IN (SELECT id FROM sys_agents WHERE role='qa_agent') "
        "ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (task_id, current_job_id),
    ).fetchone()
    if not previous:
        return ""
    parts: list[str] = []
    if previous["status"] == "failed" and str(previous["error_message"] or "").strip():
        parts.append("Previous attempt failed: " + str(previous["error_message"]))
    else:
        review = conn.execute(
            "SELECT summary,findings_json FROM sys_task_quality_reviews WHERE task_id=? AND status='failed' AND created_at>=? "
            "ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (task_id, previous["created_at"]),
        ).fetchone()
        if review:
            parts.append("QA rejected the previous result: " + str(review["summary"] or "") + " " + str(review["findings_json"] or ""))
            if not _user_decided_dispute(conn, task_id):
                parts.append(QA_FEEDBACK_NOTE)
    if not parts:
        return ""
    parts.append(RETRY_STALE_FILES_NOTE)
    return "\n".join(parts)[:2000]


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
        # retry_count is the attempt counter of the *current retry window*; the
        # Main Agent resets it after fixing a Task. The execution history keeps
        # every attempt, so the stored attempt number continues from the
        # highest one already recorded instead of restarting at 1.
        window_attempt = int(task["retry_count"] or 0) + 1
        if window_attempt > 3:
            raise HTTPException(409, "Task retry limit reached. Main Agent must replan or request user intervention.")
        attempt = int(conn.execute("SELECT COALESCE(MAX(attempt_number),0) FROM sys_task_executions WHERE task_id=?", (task_id,)).fetchone()[0]) + 1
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
        conn.execute("UPDATE sys_tasks SET status='in_progress',actual_start=COALESCE(actual_start,?),retry_count=?,updated_at=? WHERE id=?", (stamp, window_attempt-1, stamp, task_id))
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
            previous_attempt_error = _latest_attempt_feedback(conn, task_id, execution_job_id)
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
        input_files = _sync_project_input_files(project_id)
        if input_files:
            context_data["input_files"] = input_files
            # V2.22.0.0: how pandas will read each input, so the Specialist does not guess types.
            preview = {name: _csv_column_types(_project_artifact_dir(project_id) / name)
                       for name in input_files if name.lower().endswith(".csv")}
            preview = {name: item for name, item in preview.items() if item}
            if preview:
                context_data["input_preview"] = preview
        facts = _project_data_facts(project_id, exclude=set(_deliverable_file_names(task_snapshot.get("deliverables_json"))))
        if facts:
            context_data["system_facts"] = facts
            context_data["system_facts_note"] = SYSTEM_FACTS_NOTE
        context = "ISOLATED PROJECT TASK CONTEXT\n" + json.dumps(context_data, ensure_ascii=False, default=str)
        instruction = task_snapshot["name"] + "\n\n" + task_snapshot["description"] + "\n\nCompletion criteria: " + task_snapshot["completion_criteria"]
        # V2.21.0.0: the structured specification and the Project's overall approach.
        spec_block, approach = _task_spec_context(project_id, task_snapshot)
        if spec_block:
            instruction += "\n\n" + spec_block
        if approach:
            instruction += "\n\nPROJECT APPROACH (how all Tasks fit together; do only your own Task):\n" + approach
        proven = method_hint(task_id)
        if proven:
            instruction += "\n\n" + proven
        if runtime_agent_id != "qa_agent":
            if attempt > 1:
                previous_script = _previous_script_note(project_id, task_id)
                if previous_script:
                    instruction += "\n\n" + previous_script
                previous_progress = _previous_progress_note(task_id, execution_job_id)
                if previous_progress:
                    instruction += "\n\n" + previous_progress
            scope = _task_scope_note(project_id, task_id)
            if scope:
                instruction += "\n\n" + scope
            if input_files:
                instruction += "\n\n" + _input_files_note(input_files)
            if _report_outputs(task_snapshot):
                instruction += "\n\n" + REPORT_NOTE
            if spec_block:
                from .checks import catalogue_text
                from ..services import task_spec as spec_module
                current_spec = spec_module.load_spec(task_snapshot.get("spec_json"))
                drafted = None
                if not current_spec.get("acceptance"):
                    drafted = await _system_drafted_acceptance(project_id, task_id, agent.model, instruction, facts)
                if drafted:
                    instruction += "\n\n" + drafted
                elif not current_spec.get("acceptance"):
                    instruction += "\n\n" + ACCEPTANCE_NOTE + catalogue_text()
                if spec_module.is_modelling_spec(current_spec, str(task_snapshot.get("name") or ""),
                                                 str(task_snapshot.get("description") or "")):
                    # V2.22.7.0: a short method card instead of hoping a small model recalls evaluation practice.
                    instruction += "\n\n" + spec_module.method_card()
                instruction += "\n\n" + SELF_CHECK_NOTE
        result = await dispatcher.dispatch(agent_id=runtime_agent_id, task=instruction, context=context, project_id=project_id, task_id=task_id, execution_scope="project", execution_job_id=execution_job_id, context_id=context_id)
    # A1: completion is decided by the backend checking real files, not by the
    # Specialist returning some text. A written plan is not a deliverable.
    run_started_ts = _task_run_started_ts(task_id, job_started_ts)
    found_files, missing_files = _verify_deliverables(project_id, task_snapshot, run_started_ts)
    is_qa_task = runtime_agent_id == "qa_agent"
    ran_out = (not result.get("success") and not is_qa_task
               and any(marker in str(result.get("error") or "") for marker in ("time budget", "tool-call limit")))
    if ran_out and found_files and not missing_files and _self_check_passed_after(task_id, found_files, run_started_ts):
        # V2.22.0.2: the Specialist ran out of time or rounds after writing every deliverable.
        # Completion is judged by the files, not by its final message: the deliverable and
        # contract checks below decide, and QA reviews as usual.
        zh = _project_is_chinese(project_id)
        note = (f"执行者用完了时间或轮数，没来得及写最终答复；交付物已全部生成（{', '.join(path.name for path in found_files)}），按交付物检查结果验收。"
                if zh else f"The Specialist ran out of time or rounds before its final answer; every deliverable was written "
                f"({', '.join(path.name for path in found_files)}), so the files are checked as the result.")
        logger.info("[Task] task=%s ran out after writing all deliverables; checking the files", task_id)
        result = {**result, "success": True, "content": note, "ran_out_with_deliverables": True, "error": None}
    if not is_qa_task and result.get("success") and not found_files and not missing_files:
        # V2.21.1.0 (A5): a Task that names no file still has to produce one. A reply
        # with no file at all is rework, not something to send to QA.
        found_files = _new_artifact_files(project_id, run_started_ts)
        if not found_files:
            result = {**result, "success": False,
                      "error": ("没有交付物：这次执行没有在 artifacts/ 目录生成或更新任何文件。只回复文字不算完成，必须调用工具生成交付文件。"
                                if _project_is_chinese(project_id) else
                                "No deliverable: this run did not create or update any file in artifacts/. A text reply is not "
                                "a result; call a tool to write the deliverable file.")}
    if not is_qa_task and missing_files and result.get("success"):
        # V2.22.5.4: in the language of the notice that quotes it (it was always Chinese), and
        # saying when a file exists but is older than this run, so the Specialist knows to rewrite it.
        zh = _project_is_chinese(project_id)
        stale = {name for name, _ in stale_deliverables(project_id, task_snapshot, run_started_ts)}
        old = [name for name in missing_files if name in stale]
        absent = [name for name in missing_files if name not in stale]
        parts = []
        if absent:
            parts.append(f"缺少交付物：{', '.join(absent)}。输出方案不算完成，必须调用工具生成文件（保存到 artifacts/ 目录，文件名与交付物一致）。"
                         if zh else f"Missing deliverables: {', '.join(absent)}. Describing the output is not enough; call a tool to "
                         "write each file to artifacts/ under exactly that name.")
        if old:
            parts.append(f"缺少交付物：{', '.join(old)} 是上一轮（返工或重置之前）留下的旧文件，这一轮没有重新生成。请按要求重新生成后再结束。"
                         if zh else f"Missing deliverables: {', '.join(old)} are left from before this round (before the rework or "
                         "reset) and were not written again in this round. Write them again, then finish.")
        result = {**result, "success": False, "error": " ".join(parts)}
    if not is_qa_task and result.get("success") and found_files:
        checks = check_deliverables(found_files)
        result["system_checks"] = checks["facts"]
        defects = list(checks["defects"])
        # V2.22.0.0 (L1): the Task's contract checks, run by the system. A failed check is
        # rework with the expected and actual values; a check the system could not run is
        # recorded as unverified and never held against the work.
        try:
            from .contracts import failure_message, run_contract, task_spec_of
            contract = run_contract(project_id, task_id, task_spec_of(task_snapshot), _project_artifact_dir(project_id),
                                    execution_id=execution_id, stage="system")
        except Exception:
            logger.exception("Contract checks could not run for task %s", task_id)
            contract = {"results": [], "passed": 0, "failed": 0, "unverified": 0}
        result["contract_checks"] = {key: contract[key] for key in ("passed", "failed", "unverified")}
        if defects:
            result = {**result, "success": False,
                      "error": "交付物检查未通过：" + "；".join(defects[:6]) + "。请修正这些文件后再结束。"}
        elif contract["failed"]:
            result = {**result, "success": False, "failure_kind": "deliverable_defect",
                      "error": failure_message(contract, zh=_project_is_chinese(project_id))}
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
            # A no-progress failure is retried once with feedback (that sometimes
            # works); a second one goes to the Main Agent instead of a third copy.
            no_progress = is_no_progress_error(result.get("error"))
            next_status = "blocked" if window_attempt >= 3 or (no_progress and window_attempt >= 2) else "rework_required"
            conn.execute("UPDATE sys_tasks SET status=?,retry_count=?,updated_at=? WHERE id=?", (next_status, min(window_attempt, 2), stamp, task_id))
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
            "SELECT * FROM sys_task_execution_results WHERE task_id=? AND review_status='pending' ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (task_id,),
        ).fetchone()
        if not result:
            return {"accepted": False, "reason": "No pending execution result exists."}
        if not task["completion_criteria"].strip() or not result_text:
            return {"accepted": False, "reason": "Completion criteria or Specialist output is empty; internal review is still required."}
        latest_job = conn.execute("SELECT j.status AS job_status,e.execution_status FROM sys_task_execution_jobs j LEFT JOIN sys_task_executions e ON e.execution_job_id=j.id WHERE j.task_id=? ORDER BY j.created_at DESC, j.rowid DESC LIMIT 1", (task_id,)).fetchone()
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
        result = conn.execute("SELECT * FROM sys_task_execution_results WHERE task_id=? AND review_status='pending' ORDER BY created_at DESC, rowid DESC LIMIT 1", (task_id,)).fetchone()
        if not result:
            raise HTTPException(409, "No pending Specialist result exists for this task.")
        stamp = now_iso()
        if payload.decision == "accept":
            if not task["completion_criteria"].strip():
                raise HTTPException(409, "Task completion criteria must be defined before acceptance.")
            if task["qa_required"] and task["qa_status"] != "passed":
                raise HTTPException(409, "Required Task-level QA must pass before acceptance.")
            latest_job = conn.execute("SELECT j.status AS job_status,e.execution_status FROM sys_task_execution_jobs j LEFT JOIN sys_task_executions e ON e.execution_job_id=j.id WHERE j.task_id=? ORDER BY j.created_at DESC, j.rowid DESC LIMIT 1", (task_id,)).fetchone()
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


@router.get("/projects/{project_id}/artifacts.zip")
def download_project_artifacts(project_id: str):
    """V2.22.10.0: every deliverable of the Project in one ZIP (hidden files and unpacked inputs left out).
    The path comes from the Project id only; the ZIP is built in a temporary file and removed after sending."""
    import tempfile
    from fastapi.responses import FileResponse
    from starlette.background import BackgroundTask
    from ..tools.archive_tools import create_zip
    with connect() as conn:
        row = _require_project(conn, project_id)
    folder = _project_artifact_dir(project_id)
    sources = [p for p in sorted(folder.iterdir()) if not p.name.startswith(".") and p.name != "extracted"] \
        if folder.is_dir() else []
    if not sources:
        raise HTTPException(404, "This Project has no deliverables yet.")
    handle = tempfile.NamedTemporaryFile(prefix="project-", suffix=".zip", delete=False)
    handle.close()
    try:
        create_zip(sources, Path(handle.name))
    except ValueError as exc:
        os.unlink(handle.name)
        raise HTTPException(400, str(exc)) from exc
    name = str((dict(row).get("name") if row is not None else "") or "project")
    name = re.sub(r"[^\w\u3400-\u9fff\- .()]+", "_", name).strip(" ._")[:60] or "project"
    return FileResponse(handle.name, media_type="application/zip", filename=f"{name}_deliverables.zip",
                        background=BackgroundTask(os.unlink, handle.name))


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


async def stop_project_execution(project_id: str, *, post_notice: bool = True) -> dict[str, Any]:
    """Stop: pause the run, interrupt the running attempt, and keep everything for Continue.

    The interrupted Task goes back to not_started without using up a retry: the
    user stopped it, it did not fail. The run is marked paused, so a backend
    restart does not resume it (resume_active_project_executions only picks
    active runs). "Continue execution" (resume_project_from_chat) undoes it.
    """
    stamp = now_iso()
    with connect() as conn:
        _require_project(conn, project_id)
        active = conn.execute("SELECT 1 FROM sys_project_execution_runs WHERE project_id=? AND status='active'", (project_id,)).fetchone()
        conn.execute("UPDATE sys_project_execution_runs SET status='paused',summary='Execution stopped by the user.' WHERE project_id=? AND status='active'", (project_id,))
    worker = _execution_workers.get(project_id)
    was_running = bool(worker and not worker.done())
    if was_running:
        worker.cancel()
        try:
            await asyncio.wait_for(worker, timeout=15)
        except (asyncio.CancelledError, asyncio.TimeoutError):
            pass
        except Exception:  # noqa: BLE001 - the worker's own error is already logged
            logger.exception("Worker raised while stopping project %s", project_id)
    interrupted: list[str] = []
    with connect() as conn:
        rows = conn.execute(
            "SELECT e.id,e.task_id,e.agent_id,e.execution_job_id,t.name FROM sys_task_executions e JOIN sys_tasks t ON t.id=e.task_id "
            "WHERE t.project_id=? AND e.execution_status='running'", (project_id,)).fetchall()
        for row in rows:
            conn.execute("UPDATE sys_task_executions SET execution_status='cancelled',completed_at=?,error_message='Stopped by the user.' WHERE id=?", (stamp, row["id"]))
            if row["execution_job_id"]:
                conn.execute("UPDATE sys_task_execution_jobs SET status='cancelled',completed_at=?,error_message='Stopped by the user.' WHERE id=? AND status IN ('queued','running')", (stamp, row["execution_job_id"]))
            if row["agent_id"]:
                conn.execute("UPDATE sys_agents SET status='available',updated_at=? WHERE id=? AND status!='disabled'", (stamp, row["agent_id"]))
            interrupted.append(str(row["name"]))
        conn.execute(
            "UPDATE sys_task_execution_jobs SET status='cancelled',completed_at=?,error_message='Stopped by the user.' "
            "WHERE status IN ('queued','running') AND task_id IN (SELECT id FROM sys_tasks WHERE project_id=?)", (stamp, project_id))
        for row in conn.execute("SELECT name FROM sys_tasks WHERE project_id=? AND status='in_progress' ORDER BY created_at", (project_id,)).fetchall():
            if str(row["name"]) not in interrupted:
                interrupted.append(str(row["name"]))
        # A stopped attempt is not a failure: back to not_started, retry count unchanged.
        conn.execute("UPDATE sys_tasks SET status='not_started',updated_at=? WHERE project_id=? AND status='in_progress'", (stamp, project_id))
        conn.execute("INSERT INTO sys_activity_logs(id,project_id,actor_type,action,details_json,created_at) VALUES(?,?, 'user','project.execution_stopped',?,?)",
                     (new_id(), project_id, json.dumps({"interrupted_tasks": interrupted, "worker_was_running": was_running}, ensure_ascii=False), stamp))
    zh = _project_is_chinese(project_id)
    reason = (("已中断正在执行的任务：" if zh else "Interrupted: ") + ("、" if zh else ", ").join(interrupted)) if interrupted else (
        ("执行已暂停，当前没有正在运行的任务。" if zh else "Execution is paused; no task was running.") if (active or was_running) else
        ("这个项目本来就没有在执行。" if zh else "This project was not running."))
    _set_workflow_execution_state(project_id, status="paused", step="stopped_by_user", reason=reason)
    if post_notice:
        _post_project_chat_notice(project_id, "stopped", reason)
    logger.info("[STOP] project=%s worker_was_running=%s interrupted=%s", project_id, was_running, interrupted)
    return {"success": True, "stopped": bool(active or was_running), "interrupted_tasks": interrupted, "message": reason,
            "execution_state": project_execution_state(project_id)}


@router.post("/projects/{project_id}/stop")
async def stop_project_from_ui(project_id: str):
    return await stop_project_execution(project_id)


@router.post("/projects/{project_id}/resume-from-chat")
async def resume_project_from_chat(project_id: str, payload: ResumeFromChatPayload | None = None):
    """Button-driven resume: same workflow as the Main Agent tool, plus a visible chat notice."""
    state = project_execution_state(project_id)
    if state["worker_running"]:
        return {"success": True, "already_running": True, "execution_state": state}
    if state["state"] == "completed":
        return {"success": True, "already_completed": True, "execution_state": state}
    with connect() as conn:
        dispute_waiting = _project_dispute_waiting(conn, project_id)
    if dispute_waiting:
        _post_project_chat_notice(project_id, "dispute_waiting")
        return {"success": False, "waiting_for_qa_dispute": True, "execution_state": state}
    requeued, still_stuck = requeue_blocked_tasks(project_id)
    pending = int(state.get("tasks_waiting_for_qa") or 0)
    with connect() as conn:
        ready = _ready_task_count(conn, project_id)
    if still_stuck and not (requeued or pending or ready):
        # Nothing can run: starting the worker would only post "resumed" and, a
        # moment later, the same pause again. Say once what is needed instead.
        _post_project_chat_notice(project_id, "nothing_to_run", "、".join(still_stuck) if _project_is_chinese(project_id) else ", ".join(still_stuck))
        return {"success": False, "nothing_to_run": True, "stuck_tasks": still_stuck, "execution_state": project_execution_state(project_id)}
    result = await start_or_resume_project_workflow(project_id, {
        "conversation_id": (payload.conversation_id if payload else None),
        "request_summary": "Resume requested from chat button",
    })
    zh = _project_is_chinese(project_id)
    parts = []
    if pending:
        parts.append(f"正在重新运行 QA 检查（{pending} 个任务），已完成的工作不会重做。" if zh
                     else f"Re-running QA for {pending} task(s); finished work is not redone.")
    if requeued:
        parts.append(("重新执行被阻塞的任务：" if zh else "Retrying blocked tasks: ") + ("、" if zh else ", ").join(requeued))
    if still_stuck:
        parts.append(("以下任务按原样重试仍会失败，需要先修改任务内容或换 Specialist（可以在对话里告诉 Main Agent 怎么改）：" if zh else
                      "These tasks would fail the same way if retried unchanged; change the task or its Specialist first "
                      "(tell the Main Agent what to change): ") + ("、" if zh else ", ").join(still_stuck))
    if parts:
        parts.append("完成或暂停时会在这里通知你。" if zh else "You will be notified here when it finishes or pauses.")
    _post_project_chat_notice(project_id, "resumed", "\n\n".join(parts))
    return {"success": bool(result.get("success", True)), "result_next_action": result.get("next_action"), "execution_state": project_execution_state(project_id)}


def requeue_blocked_tasks(project_id: str) -> tuple[list[str], list[str]]:
    """"Continue execution" clicked by the user: give blocked Tasks a fresh retry window.

    Before, the button only resumed the worker, which skips blocked Tasks, so a
    Task blocked by something since fixed outside the Task (a model that refused
    Thinking, Ollama being down) could only be restarted by the Main Agent. A
    Task that is stuck on its own content (ran out of rounds/time, no deliverable,
    QA rejected it) stays blocked: an unchanged retry would fail the same way.
    Returns (requeued task names, still-stuck task names).
    """
    requeued: list[str] = []
    stuck: list[str] = []
    with connect() as conn:
        rows = conn.execute("SELECT id,name FROM sys_tasks WHERE project_id=? AND status='blocked' ORDER BY created_at,rowid", (project_id,)).fetchall()
        for row in rows:
            if task_stuck_reason(conn, row["id"]):
                stuck.append(str(row["name"]))
                continue
            conn.execute("UPDATE sys_tasks SET status='not_started',retry_count=0,updated_at=? WHERE id=?", (now_iso(), row["id"]))
            requeued.append(str(row["name"]))
    if requeued or stuck:
        logger.info("[RESUME] project=%s requeued_blocked=%s still_stuck=%s", project_id, requeued, stuck)
    return requeued, stuck


def _project_is_chinese(project_id: str) -> bool:
    with connect() as conn:
        row = conn.execute("SELECT name,objective FROM sys_projects WHERE id=?", (project_id,)).fetchone()
    return is_zh(f"{row['name'] or ''}{row['objective'] or ''}" if row else None)
