"""Compact prompt profile for Project planning / orchestration turns.

Small local models pay for every prompt token on every inference round, and the
backend re-sends the system prompt each time. This module holds a short,
non-contradictory rule set used only when ``compact_task_planning`` applies
(task decomposition, replan/reassign, start/continue project execution).
"""
from __future__ import annotations

import json
import re
from collections import Counter
from typing import Any, Iterable

# Replaces the long RUNTIME EVIDENCE CONTRACT for planning turns.
PLANNING_TRUTH_RULES = (
    "\n\n# Truthfulness\n"
    "- State only IDs, statuses, files and results that appear in this turn's context or tool results; never invent IDs, controls, paths or dates.\n"
    "- An action is done only when its tool result confirms success. Otherwise say it was not done and why; never simulate execution or edit status to look successful.\n"
    "- Call tools directly instead of narrating plans. After tool results, continue until you can give a final answer."
)

# Replaces MAIN AGENT ROUTING MODE + PROJECT TASK DECOMPOSITION + governance +
# ORCHESTRATION REQUEST blocks for planning turns.
PLANNING_RULES = (
    "\n\n# Project Planning Rules\n"
    "- The Project is the one bound to this Chat; ignore any model-supplied project_id. Do not create a Proposal.\n"
    "- Inspect first: get_project_orchestration_context, list_project_tasks, list_available_agents. Do not replay old chat.\n"
    "- Save the plan with ONE create_project_task_plan call (tasks + dependencies). It saves dependencies too: never call add_task_dependency for them. Do not duplicate existing tasks; use create_project_task only for a single extra task.\n"
    "- Use only capabilities/tools that registered Specialists really have (see list_available_agents); leave out speculative requirements. For demo/sample data, plan synthetic-data tasks.\n"
    "- The user's start/continue-execution instruction already authorises routine plan approval, assignment and dispatch. After saving, call start_or_resume_project_execution once; do not repeat it to wait. Escalate only material scope changes or genuinely missing resources/permissions.\n"
    "- Write task text in the user's language."
)

# Added only when the user asked for a project-wide replan/reassignment.
REPLAN_RULES = (
    "\n\n# Replan\n"
    "- Do not trust old Completed status: judge by execution jobs/results. Keep history; never delete.\n"
    "- Use create_project_task_plan with replace_existing=true (old tasks are retired, history kept, new tasks get new IDs). Then call start_or_resume_project_execution with reassign_all=true.\n"
    "- Never mark tasks completed or bypass dependency validation to look executable. Report capability gaps and tool errors as they are."
)

# Trailing sentence appended after the advisory route JSON in planning turns.
PLANNING_ROUTE_NOTE = "\nCURRENT CONVERSATION ROUTE (advisory; backend gates are authoritative): "

_LITERAL_NL = re.compile(r"\\n")
_PLACEHOLDER_BODY = re.compile(
    r"^(No [\w\s&\-]+ recorded\.|Scope details have not yet been defined\.)$", re.IGNORECASE
)
_DATA_POLICY_DEFAULT_PREFIX = "- Define required business data, fields, scope, granularity"
_PROJECT_WIDE_DEFAULT_PREFIX = "- All agents working on this project must follow this project prompt."
_DATA_POLICY_SHORT = (
    "Data policy: use only resources bound to this project; do not silently change the data window, fields or "
    "granularity; report material data gaps to the Main Agent."
)
_PROJECT_WIDE_SHORT = (
    "Project rules: follow this prompt; do not silently change scope, deliverables, timeline or acceptance criteria; "
    "escalate material changes to the Product Owner."
)


def compact_project_prompt(text: str, *, max_chars: int = 3500) -> str:
    """Drop empty placeholder sections and unmodified boilerplate from a Project Prompt.

    Customised sections are preserved verbatim; only default template text and
    "No ... recorded." placeholders are removed or shortened. Literal ``\\n``
    sequences (a historical serialisation artefact) become real newlines.
    """
    value = _LITERAL_NL.sub("\n", str(text or "")).strip()
    chunks = re.split(r"\n(?=## )", value)
    kept: list[str] = [chunks[0].rstrip()] if chunks else []
    for chunk in chunks[1:]:
        heading, _, body = chunk.partition("\n")
        body = body.strip()
        if not body or _PLACEHOLDER_BODY.match(body):
            continue
        if heading.strip() == "## Data Requirements & Usage Policy" and body.startswith(_DATA_POLICY_DEFAULT_PREFIX):
            kept.append(_DATA_POLICY_SHORT)
            continue
        if heading.strip() == "## Project-wide Instructions" and body.startswith(_PROJECT_WIDE_DEFAULT_PREFIX):
            kept.append(_PROJECT_WIDE_SHORT)
            continue
        if heading.strip() == "## Project Identity":
            body = "\n".join(line for line in body.splitlines() if not line.strip().startswith("- Project ID:"))
        kept.append(heading + "\n" + body.strip())
    result = "\n\n".join(part for part in kept if part.strip())
    if len(result) > max_chars:
        result = result[:max_chars].rstrip() + "\n[Project Prompt truncated for bounded planning context.]"
    return result


# ---------------------------------------------------------------------------
# Tool-schema pruning and model-boundary result slimming (planning turns)
# ---------------------------------------------------------------------------
# Everything a planning / replan / start-or-continue-execution turn can need.
# Discovery, proposal, chat-history and generic delegation tools only add prompt weight here.
PLANNING_TOOL_NAMES = frozenset({
    "get_project_orchestration_context",
    "list_project_tasks",
    "list_available_agents",
    "create_project_task_plan",
    "create_project_task",
    "add_task_dependency",
    "assign_task_agent",
    "update_project_task",
    "start_or_resume_project_execution",
})
# After the plan is saved these must disappear: create_project_task_plan already saved
# the dependencies, and repeating them cost four full inference rounds in a real run.
PLAN_WRITE_TOOL_NAMES = frozenset({
    "create_project_task_plan",
    "create_project_task",
    "add_task_dependency",
})


def _schema_name(schema: Any) -> str:
    if not isinstance(schema, dict):
        return ""
    function = schema.get("function")
    if isinstance(function, dict) and function.get("name"):
        return str(function["name"])
    return str(schema.get("name") or "")


def plan_was_saved(messages: Iterable[dict]) -> bool:
    """True once a successful create_project_task_plan result is in this turn's messages."""
    for message in messages or []:
        if not isinstance(message, dict) or message.get("role") != "tool":
            continue
        try:
            data = json.loads(message.get("content") or "")
        except (TypeError, ValueError):
            continue
        if isinstance(data, dict) and data.get("tool") == "create_project_task_plan" and data.get("success") is True:
            return True
    return False


def select_planning_tools(schemas: list, *, plan_saved: bool = False) -> list:
    """Keep only the tools a planning/orchestration turn needs.

    Falls back to the full list when the Chat has no Project orchestration tools at all,
    so a non-Project Chat is never left without tools.
    """
    schemas = list(schemas or [])
    wanted = set(PLANNING_TOOL_NAMES)
    if plan_saved:
        wanted -= PLAN_WRITE_TOOL_NAMES
    names = {_schema_name(item) for item in schemas}
    if not names & {"get_project_orchestration_context", "start_or_resume_project_execution"}:
        return schemas
    return [item for item in schemas if _schema_name(item) in wanted]


def _clip(value: Any, limit: int) -> Any:
    if isinstance(value, str) and len(value) > limit:
        return value[:limit].rstrip() + "…"
    return value


def _drop_empty(data: dict) -> dict:
    return {key: value for key, value in data.items() if value not in (None, "", [], {})}


_TASK_KEYS = (
    "id", "name", "status", "priority", "assigned_agent", "qa_status", "retry_count",
    "estimated_duration_minutes", "completion_criteria", "output_summary", "description",
)


def _slim_task_list(inner: dict, *, drop_cancelled: bool) -> dict:
    tasks = inner.get("tasks")
    if not isinstance(tasks, list):
        return inner
    kept, omitted = [], 0
    for task in tasks:
        if not isinstance(task, dict):
            continue
        if drop_cancelled and str(task.get("status")) == "cancelled":
            omitted += 1
            continue
        kept.append(_drop_empty({key: _clip(task.get(key), 160) for key in _TASK_KEYS if key in task}))
    slim = {"success": inner.get("success"), "project_id": inner.get("project_id"), "count": len(kept), "tasks": kept}
    if omitted:
        slim["cancelled_omitted"] = omitted
        slim["note"] = "Cancelled/retired tasks are history and are omitted here."
    return _drop_empty(slim)


def _slim_start_execution(inner: dict) -> dict:
    outer = inner.get("workflow") if isinstance(inner.get("workflow"), dict) else {}
    workflow = outer.get("workflow") if isinstance(outer.get("workflow"), dict) else {}
    steps = [item for item in (outer.get("steps") or []) if isinstance(item, dict)]
    events = [item for item in (outer.get("events") or []) if isinstance(item, dict)]
    execution = inner.get("execution") if isinstance(inner.get("execution"), dict) else {}
    run = execution.get("run") if isinstance(execution.get("run"), dict) else {}
    assignment = execution.get("assignment") if isinstance(execution.get("assignment"), dict) else {}
    assigned = [item for item in (assignment.get("assigned") or []) if isinstance(item, dict)]
    readiness = inner.get("data_readiness") if isinstance(inner.get("data_readiness"), dict) else {}
    first_dispatch = execution.get("first_dispatch")
    if isinstance(first_dispatch, dict):
        first_dispatch = {k: _clip(v, 200) for k, v in first_dispatch.items() if not isinstance(v, (dict, list))}
    slim = {
        "success": inner.get("success"),
        "resumed": inner.get("resumed"),
        "next_action": inner.get("next_action"),
        "workflow": _drop_empty({key: workflow.get(key) for key in ("status", "current_step", "execution_run_id")}),
        "steps": [
            _drop_empty({"step_key": s.get("step_key"), "status": s.get("status"), "error": _clip(s.get("error_message"), 200)})
            for s in steps
        ],
        # Events are newest-first; the full history stays in the persisted transcript.
        "recent_events": [_drop_empty({"event_type": e.get("event_type"), "created_at": e.get("created_at")}) for e in events[:3]],
        "events_omitted": max(0, len(events) - 3),
        "execution": _drop_empty({
            "success": execution.get("success"),
            "already_running": execution.get("already_running"),
            "run": _drop_empty({"id": run.get("id"), "status": run.get("status"), "started_at": run.get("started_at")}),
            "dispatch_status": execution.get("dispatch_status"),
            "next_action": execution.get("next_action"),
            "first_dispatch": first_dispatch,
            "assigned_count": len(assigned),
            "assigned_by_status": dict(Counter(str(item.get("status")) for item in assigned)),
            "unresolved": (assignment.get("unresolved") or [])[:10],
        }),
        "data_readiness": _drop_empty({
            "status": readiness.get("status"),
            "requirement_count": len(readiness.get("requirements") or []),
            "available_resource_count": readiness.get("available_resource_count"),
        }),
        "data_readiness_warning": inner.get("data_readiness_warning"),
    }
    return _drop_empty(slim)


def slim_tool_result_for_model(content: str, *, drop_cancelled_tasks: bool = False) -> str:
    """Shrink two known-oversized Project tool results *at the model boundary only*.

    The persisted Chat transcript keeps the full result. Without this, results over the
    8,000-character context cap were replaced by a content-free stub, so the model reported
    "started" without seeing what actually started.
    """
    text = str(content or "")
    if len(text) < 1500:
        return text
    try:
        root = json.loads(text)
    except (TypeError, ValueError):
        return text
    if not isinstance(root, dict):
        return text
    tool = root.get("tool")
    inner = root.get("result")
    if not isinstance(inner, dict):
        return text
    if tool == "list_project_tasks":
        slimmed = _slim_task_list(inner, drop_cancelled=drop_cancelled_tasks)
    elif tool == "start_or_resume_project_execution":
        slimmed = _slim_start_execution(inner)
    else:
        return text
    slim_root = {**{k: v for k, v in root.items() if k != "result"}, "result": slimmed}
    rendered = json.dumps(slim_root, ensure_ascii=False, default=str)
    return rendered if len(rendered) < len(text) else text
