"""Playbooks: reuse the way a project actually succeeded.

A Playbook is procedural memory, not knowledge. It is saved (with the user's
consent) from a project whose Tasks all passed QA and records:

* the requirement checklist and the Task structure (names, descriptions,
  deliverables, Specialist, dependencies, which requirement each Task owned),
* per Task, the tool calls of the attempt that passed (for python_run: the script).

A new project whose request matches a Playbook skips the planning model call:
the system builds the Task Plan from the Playbook, and each Specialist receives
the method that worked last time as a starting point. Without this, the same
goal was re-planned and re-scripted from scratch on every run, so a goal that
succeeded once could fail the next time.
"""
from __future__ import annotations

import json
import re
from typing import Any

from fastapi import APIRouter, HTTPException

from ..database import connect, new_id, now_iso
from ..core.language import is_zh
from . import requirements as req

router = APIRouter(prefix="/api/v1", tags=["Playbooks"])

MATCH_THRESHOLD = 0.6
_METHOD_TOOL_LIMIT = 4
_ARG_CHARS = 4000
_HINT_CHARS = 7000


def _text_of(name: str, objective: str, requirement_texts: list[str]) -> str:
    return " ".join([str(name or ""), str(objective or ""), *[str(item) for item in requirement_texts or []]])


def find_match(name: str, objective: str, requirement_texts: list[str]) -> dict[str, Any] | None:
    """Best active Playbook for a draft, or None. Both directions must overlap."""
    draft = _text_of(name, objective, requirement_texts)
    best: tuple[float, dict[str, Any]] | None = None
    with connect() as conn:
        rows = conn.execute("SELECT id,name,objective,requirements_json,plan_json,use_count,success_count FROM sys_playbooks WHERE status='active'").fetchall()
    for row in rows:
        try:
            stored = json.loads(row["requirements_json"] or "[]")
        except (TypeError, json.JSONDecodeError):
            stored = []
        other = _text_of(row["name"], row["objective"], stored)
        score = min(req.similarity(draft, other), req.similarity(other, draft))
        if score >= MATCH_THRESHOLD and (best is None or score > best[0]):
            try:
                task_count = len((json.loads(row["plan_json"] or "{}") or {}).get("tasks") or [])
            except (TypeError, json.JSONDecodeError):
                task_count = 0
            best = (score, {"id": row["id"], "name": row["name"], "score": round(score, 2), "task_count": task_count,
                            "success_count": int(row["success_count"] or 0)})
    return best[1] if best else None


# --- saving -------------------------------------------------------------------

def _tool_failed(content: str) -> bool:
    text = str(content or "").lstrip()
    return text.startswith('{"success": false') or text.startswith('{"success":false')


def _trim(value: Any) -> Any:
    if isinstance(value, str):
        return value if len(value) <= _ARG_CHARS else value[:_ARG_CHARS] + "\n# …(truncated)"
    if isinstance(value, dict):
        return {key: _trim(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_trim(item) for item in value[:50]]
    return value


def _fold_script_patches(conn, task_id: str, calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """python_patch_run edits mean nothing next time: record the final script as one python_run."""
    if not any(call["tool"] == "python_patch_run" for call in calls):
        return calls
    from ..agent_config_paths import get_agent_workspace
    from ..tools.python_tools import load_saved_script
    row = conn.execute("SELECT project_id FROM sys_tasks WHERE id=?", (task_id,)).fetchone()
    saved = load_saved_script(get_agent_workspace(), row["project_id"], task_id) if row else None
    folded = [call for call in calls if call["tool"] not in {"python_run", "python_patch_run"}]
    if saved and not saved["error"]:
        folded.append({"tool": "python_run", "arguments": _trim({"code": saved["code"]})})
    return folded


def _successful_method(conn, task_id: str) -> list[dict[str, Any]]:
    """Tool calls of the Specialist attempt that passed, failed calls left out."""
    row = conn.execute(
        "SELECT e.execution_job_id FROM sys_task_executions e WHERE e.task_id=? AND e.execution_status='succeeded' "
        "AND e.execution_job_id IS NOT NULL ORDER BY e.started_at DESC LIMIT 1",
        (task_id,),
    ).fetchone()
    if not row:
        return []
    messages = conn.execute(
        "SELECT role,content,tool_call_json FROM sys_task_execution_messages WHERE execution_job_id=? ORDER BY sequence_no",
        (row["execution_job_id"],),
    ).fetchall()
    calls: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []
    for message in messages:
        if message["role"] == "assistant" and message["tool_call_json"]:
            try:
                raw = json.loads(message["tool_call_json"]) or []
            except (TypeError, json.JSONDecodeError):
                raw = []
            pending = []
            for call in raw if isinstance(raw, list) else []:
                function = (call or {}).get("function") or {}
                arguments = function.get("arguments")
                if isinstance(arguments, str):
                    try:
                        arguments = json.loads(arguments)
                    except json.JSONDecodeError:
                        arguments = {"raw": arguments}
                pending.append({"tool": str(function.get("name") or ""), "arguments": _trim(arguments or {})})
        elif message["role"] == "tool" and pending:
            call = pending.pop(0)
            if call["tool"] and not _tool_failed(message["content"]):
                calls.append(call)
    calls = _fold_script_patches(conn, task_id, calls)
    # Read-only inspection calls are not the method; keep the calls that produced output.
    producing = [call for call in calls if not re.search(r"inspect|list|read|preview|describe", call["tool"])]
    return (producing or calls)[-_METHOD_TOOL_LIMIT:]


def save_from_project(project_id: str, name: str | None = None) -> dict[str, Any]:
    with connect() as conn:
        project = conn.execute("SELECT id,name,objective,status FROM sys_projects WHERE id=?", (project_id,)).fetchone()
        if not project:
            raise HTTPException(404, "Project not found")
        existing = conn.execute(
            "SELECT id,name,plan_json FROM sys_playbooks WHERE source_project_id=? AND status='active' ORDER BY created_at DESC LIMIT 1",
            (project_id,),
        ).fetchone()
        if existing:
            # A second click (or "保存为 Playbook" typed after clicking) must not duplicate it.
            plan_tasks = (json.loads(existing["plan_json"] or "{}") or {}).get("tasks") or []
            return {"id": existing["id"], "name": existing["name"], "task_count": len(plan_tasks),
                    "method_count": sum(len(task.get("method") or []) for task in plan_tasks), "already_saved": True}
        tasks = [dict(row) for row in conn.execute(
            "SELECT id,name,description,completion_criteria,deliverables_json,required_capabilities_json,status,qa_status "
            "FROM sys_tasks WHERE project_id=? AND status!='cancelled' ORDER BY created_at,rowid", (project_id,),
        ).fetchall()]
        if not tasks or any(task["status"] != "completed" for task in tasks):
            raise HTTPException(409, "Only a project whose Tasks all completed can be saved as a Playbook.")
        keys = {task["id"]: f"t{index}" for index, task in enumerate(tasks, 1)}
        plan_tasks = []
        for task in tasks:
            agent = conn.execute(
                "SELECT ag.name,ag.role FROM sys_task_assignments a JOIN sys_agents ag ON ag.id=a.agent_id "
                "WHERE a.task_id=? AND a.assignment_type='primary' ORDER BY a.assigned_at DESC LIMIT 1", (task["id"],),
            ).fetchone()
            depends = [keys[row[0]] for row in conn.execute(
                "SELECT depends_on_task_id FROM sys_task_dependencies WHERE task_id=?", (task["id"],)) if row[0] in keys]
            plan_tasks.append({
                "task_key": keys[task["id"]],
                "name": task["name"],
                "description": req.strip_requirement_block(task["description"]),
                "completion_criteria": task["completion_criteria"] or "",
                "deliverables": json.loads(task["deliverables_json"] or "[]"),
                "required_capabilities": json.loads(task["required_capabilities_json"] or "[]"),
                "assigned_agent": (agent["role"] or agent["name"]) if agent else "",
                "requirements": [item["text"] for item in req.task_requirements(task["id"], conn)],
                "depends_on": depends,
                "method": _successful_method(conn, task["id"]),
            })
        requirement_texts = [item["text"] for item in req.project_requirements(project_id, conn)]
        playbook_name = (name or project["name"] or "Playbook").strip()[:80]
        stamp = now_iso()
        conn.execute("UPDATE sys_playbooks SET status='archived',updated_at=? WHERE name=? AND status='active'", (stamp, playbook_name))
        playbook_id = new_id()
        conn.execute(
            "INSERT INTO sys_playbooks(id,name,objective,requirements_json,plan_json,source_project_id,status,use_count,success_count,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,'active',0,1,?,?)",
            (playbook_id, playbook_name, project["objective"] or "", json.dumps(requirement_texts, ensure_ascii=False),
             json.dumps({"tasks": plan_tasks}, ensure_ascii=False), project_id, stamp, stamp),
        )
    return {"id": playbook_id, "name": playbook_name, "task_count": len(plan_tasks),
            "method_count": sum(len(task["method"]) for task in plan_tasks)}


# --- applying -----------------------------------------------------------------

def plan_payload(playbook_id: str, requirements: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, str]], dict[str, Any]]:
    """Task Plan arguments built from a Playbook, mapped to this project's checklist."""
    with connect() as conn:
        row = conn.execute("SELECT name,plan_json FROM sys_playbooks WHERE id=?", (playbook_id,)).fetchone()
    if not row:
        raise ValueError("Playbook not found")
    plan = json.loads(row["plan_json"] or "{}")
    tasks = []
    for item in plan.get("tasks") or []:
        tasks.append({key: item.get(key) for key in (
            "task_key", "name", "description", "completion_criteria", "deliverables", "required_capabilities", "assigned_agent")})
        tasks[-1]["requirements"] = []
    owners = req.block_owners(requirements)
    placed: dict[str, int] = {}
    for requirement in requirements:
        inherited = placed.get(owners.get(str(requirement["code"]), ""))
        named = req.named_task(requirement["text"], plan.get("tasks") or [])
        if tasks and (inherited is not None or named is not None):
            index = inherited if inherited is not None else named
            tasks[index]["requirements"].append(requirement["code"])
            placed[str(requirement["code"])] = index
            continue
        best_index, best_score = len(tasks) - 1, -1.0
        for index, item in enumerate(plan.get("tasks") or []):
            reference = " ".join(item.get("requirements") or []) + f" {item.get('name')} {item.get('description')} {item.get('deliverables')}"
            score = req.similarity(requirement["text"], reference)
            if score > best_score:
                best_index, best_score = index, score
        if tasks:
            tasks[best_index]["requirements"].append(requirement["code"])
            placed[str(requirement["code"])] = best_index
    dependencies = [{"task_key": item["task_key"], "depends_on": dep}
                    for item in plan.get("tasks") or [] for dep in item.get("depends_on") or []]
    return tasks, dependencies, {"name": row["name"], "plan": plan}


def link_project(project_id: str, playbook_id: str, plan_result: dict[str, Any]) -> None:
    task_map = {str(item["task_id"]): str(item["task_key"]) for item in plan_result.get("tasks") or [] if item.get("task_id")}
    stamp = now_iso()
    with connect() as conn:
        conn.execute("INSERT OR REPLACE INTO sys_project_playbook_links(project_id,playbook_id,task_map_json,applied_at) VALUES(?,?,?,?)",
                     (project_id, playbook_id, json.dumps(task_map), stamp))
        conn.execute("UPDATE sys_playbooks SET use_count=use_count+1,updated_at=? WHERE id=?", (stamp, playbook_id))


def record_project_success(project_id: str) -> None:
    with connect() as conn:
        link = conn.execute("SELECT playbook_id FROM sys_project_playbook_links WHERE project_id=?", (project_id,)).fetchone()
        if link:
            conn.execute("UPDATE sys_playbooks SET success_count=success_count+1,updated_at=? WHERE id=?", (now_iso(), link["playbook_id"]))


def project_playbook(project_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT p.id,p.name FROM sys_project_playbook_links l JOIN sys_playbooks p ON p.id=l.playbook_id WHERE l.project_id=?",
            (project_id,),
        ).fetchone()
    return dict(row) if row else None


def _content_outline(content: str) -> str:
    """Headings of a previously written document, without its data."""
    headings = [line.strip() for line in str(content).splitlines() if line.lstrip().startswith("#")]
    outline = " / ".join(headings[:12]) or "(free text)"
    return f"<write new content from this run's data; last time's structure: {outline}>"


def method_hint(task_id: str | None) -> str:
    """The proven method for a Task created from a Playbook, for the Specialist."""
    if not task_id:
        return ""
    with connect() as conn:
        row = conn.execute(
            "SELECT l.task_map_json,p.name,p.plan_json FROM sys_tasks t JOIN sys_project_playbook_links l ON l.project_id=t.project_id "
            "JOIN sys_playbooks p ON p.id=l.playbook_id WHERE t.id=?",
            (task_id,),
        ).fetchone()
    if not row:
        return ""
    try:
        key = (json.loads(row["task_map_json"] or "{}") or {}).get(task_id)
        task = next((item for item in (json.loads(row["plan_json"] or "{}") or {}).get("tasks") or [] if item.get("task_key") == key), None)
    except (TypeError, json.JSONDecodeError):
        task = None
    if not task or not task.get("method"):
        return ""
    lines = [
        f"PROVEN METHOD (Playbook \"{row['name']}\"): last time this Task passed QA with the tool calls below. "
        "Start from them: reuse the same tools and the same script structure, and change only what this Task's "
        "requirements change (file names, counts, fields). Do not explore from scratch. "
        "The data is new in this run: take every number and fact from this run's tool output, never from last time."
    ]
    for index, call in enumerate(task["method"], 1):
        arguments = dict(call.get("arguments") or {})
        code = arguments.pop("code", None) if call.get("tool") == "python_run" else None
        if isinstance(arguments.get("content"), str):
            # A written document carries last run's numbers. A small model copied
            # them verbatim into this run's README, so only the structure is shown.
            arguments["content"] = _content_outline(arguments["content"])
        lines.append(f"{index}. {call.get('tool')} {json.dumps(arguments, ensure_ascii=False)[:1500]}")
        if code:
            lines.append("```python\n" + str(code) + "\n```")
    text = "\n".join(lines)
    return text if len(text) <= _HINT_CHARS else text[:_HINT_CHARS] + "\n…(truncated)"


# --- API ------------------------------------------------------------------------

@router.get("/playbooks")
def list_playbooks() -> dict[str, Any]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT id,name,objective,requirements_json,plan_json,source_project_id,status,use_count,success_count,created_at,updated_at "
            "FROM sys_playbooks WHERE status='active' ORDER BY updated_at DESC"
        ).fetchall()
    items = []
    for row in rows:
        item = dict(row)
        item["requirements"] = json.loads(item.pop("requirements_json") or "[]")
        item["plan"] = json.loads(item.pop("plan_json") or "{}")
        items.append(item)
    return {"items": items}


def saved_message(saved: dict[str, Any], zh: bool) -> str:
    if zh:
        prefix = "这个项目之前已经保存为" if saved.get("already_saved") else "✅ 已保存"
        return (f"{prefix} Playbook「{saved['name']}」：{saved['task_count']} 个任务，记录了 {saved['method_count']} 个成功的工具调用。"
                "以后提出相似的需求时，确认卡片上会提示使用它。")
    prefix = "This project was already saved as" if saved.get("already_saved") else "✅ Saved"
    return (f"{prefix} Playbook \"{saved['name']}\": {saved['task_count']} tasks and {saved['method_count']} successful tool calls. "
            "A similar request will offer it on the confirmation card.")


def retire_save_buttons(conn, project_id: str) -> tuple[str | None, bool]:
    """Remove "Save as Playbook" from the project's completion notices.

    Returns (chat_id of the latest completion notice, whether it is Chinese).
    """
    chat_id, zh = None, is_zh("中文")  # no notice yet: same default as before (Chinese) unless a language is set
    rows = conn.execute(
        "SELECT id,chat_id,content,metadata_json FROM sys_chat_messages "
        "WHERE json_extract(metadata_json,'$.project_id')=? AND json_extract(metadata_json,'$.notice_kind')='completed' ORDER BY sequence",
        (project_id,),
    ).fetchall()
    for row in rows:
        metadata = json.loads(row["metadata_json"] or "{}")
        actions = [item for item in metadata.get("ui_actions") or [] if item.get("type") != "project.save_playbook"]
        if actions != (metadata.get("ui_actions") or []):
            if actions:
                metadata["ui_actions"] = actions
            else:
                metadata.pop("ui_actions", None)
            conn.execute("UPDATE sys_chat_messages SET metadata_json=? WHERE id=?", (json.dumps(metadata, ensure_ascii=False), row["id"]))
        chat_id, zh = row["chat_id"], is_zh(row["content"] or "")
    return chat_id, zh


@router.post("/projects/{project_id}/playbook")
def save_project_playbook(project_id: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """Save from the completion notice's button, and answer in that chat.

    The confirmation is written into the chat (and the button removed) so every
    page that shows the chat gives the same feedback after its refresh.
    """
    saved = save_from_project(project_id, (payload or {}).get("name"))
    message = None
    with connect() as conn:
        chat_id, zh = retire_save_buttons(conn, project_id)
        message = saved_message(saved, zh)
        if chat_id:
            sequence = int(conn.execute("SELECT COALESCE(MAX(sequence),0)+1 FROM sys_chat_messages WHERE chat_id=?", (chat_id,)).fetchone()[0])
            metadata = {"origin": "system", "project_id": project_id, "project_notice": True, "notice_kind": "playbook_saved"}
            conn.execute(
                "INSERT INTO sys_chat_messages(id,chat_id,sequence,role,content,tool_calls_json,tool_call_id,name,metadata_json,created_at) "
                "VALUES(?,?,?,?,?,NULL,NULL,NULL,?,?)",
                (new_id(), chat_id, sequence, "assistant", message, json.dumps(metadata, ensure_ascii=False), now_iso()),
            )
    return {"success": True, "playbook": saved, "message": message}


@router.delete("/playbooks/{playbook_id}")
def archive_playbook(playbook_id: str) -> dict[str, Any]:
    with connect() as conn:
        changed = conn.execute("UPDATE sys_playbooks SET status='archived',updated_at=? WHERE id=?", (now_iso(), playbook_id)).rowcount
    if not changed:
        raise HTTPException(404, "Playbook not found")
    return {"success": True}
