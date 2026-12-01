from __future__ import annotations

from pathlib import Path
from typing import Any

from ..project_prompts import load_project_prompt
from ..context.runtime_environment import format_runtime_environment

PROMPT_ROOT = Path(__file__).resolve().parent


def _read(relative_path: str, *, required: bool = True) -> str:
    path = PROMPT_ROOT / relative_path
    try:
        content = path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        if required:
            raise RuntimeError(f"Required prompt file is missing: {relative_path}") from exc
        return ""
    if required and not content:
        raise RuntimeError(f"Required prompt file is empty: {relative_path}")
    return content


def _safe_text(value: Any, default: str = "not supplied") -> str:
    if value is None:
        return default
    return str(value).strip() or default


def assemble_runtime_prompt(
    *,
    agent_id: str,
    agent_role_prompt: str | None = None,
    project_id: str | None = None,
    session_context: dict[str, Any] | None = None,
    task_context: str | None = None,
    current_instruction: str | None = None,
    agent_catalog: list[dict[str, str]] | None = None,
    project_catalog: list[dict[str, str]] | None = None,
    runtime_environment: dict[str, Any] | None = None,
    compact_task_planning: bool = False,
) -> str:
    """Build the canonical P0-P6 prompt; task planning can use a bounded profile."""
    session_context = session_context or {}
    p0 = _read("system/p0_platform_safety.md")
    p1 = _read("system/p1_system_core.md")

    if agent_role_prompt is None:
        role_path = "roles/main_agent.md" if agent_id == "main_agent" else f"roles/{agent_id}.md"
        agent_role_prompt = _read(role_path)

    p3 = _read("global_rules/approved_global_rules.md", required=False)
    if not p3:
        p3 = "# P3 — Approved Global Rules\nNo approved global rules are currently published."

    try:
        p4, project_meta = load_project_prompt(project_id)
    except FileNotFoundError as exc:
        raise RuntimeError(str(exc)) from exc
    if not project_id:
        p4 = "# P4 — Project Instructions\nThis request is not associated with a project."
        project_meta = {"project_id": None, "status": "not_applicable", "version": 0}

    if compact_task_planning and agent_id == "main_agent":
        compact_role = (
            "You are the Main Agent acting as Project Planner. For an existing bound Project, "
            "read its current tasks, then decompose the approved objective and scope into a "
            "complete, actionable task plan. Each task needs a unique task_key, concise name, "
            "description, deliverables, completion criteria, priority and estimated effort. "
            "Define dependencies only where required and avoid cycles. Do not create a Proposal, "
            "placeholder task, Team, Assignment or start execution. When the user explicitly asks to write the decomposed tasks to the Task table, that request itself authorises the batch save; do not ask for redundant confirmation. Call create_project_task_plan once with the complete task list and dependencies. "
            "The backend supplies the trusted Project ID from this Chat. Report actual saved task "
            "IDs and plan status only from the tool result. If no Project is bound, stop and ask "
            "the user to open a Chat from the intended Project. Keep the plan concise."
        )
        p4 = p4[:7000] + ("\n[Project Prompt excerpt truncated for bounded task-planning context.]" if len(p4) > 7000 else "")
        p5 = "# P5 — Task Planning Session\n" + " | ".join((
            f"Chat={_safe_text(session_context.get('conversation_id'))}",
            f"Project={_safe_text(project_id, 'none')}",
            f"Model={_safe_text(session_context.get('model'), 'runtime-selected')}",
            f"P4={project_meta.get('status', 'unknown')}@{project_meta.get('version', 0)}",
        ))
        p0_5 = "# P0.5 — Runtime\nUse only tools explicitly supplied in this request."
        p2 = "# P2 — Main Agent Task Planning Role\n" + compact_role
        layers = [p0, p0_5, p1, p2, p3, p4, p5]
        if current_instruction is not None:
            layers.append("# P6 — Current User Request / Task Instruction\n" + (current_instruction or "").strip())
        return "\n\n---\n\n".join(layer for layer in layers if layer.strip())

    # P5 is compact metadata, not a second copy of project/agent prompts.
    p5_lines = [
        "# P5 — Session and Task Context",
        " | ".join((
            f"Chat={_safe_text(session_context.get('conversation_id'))}",
            f"Session={_safe_text(session_context.get('session_id'), 'n/a')}",
            f"Project={_safe_text(project_id, 'none')}",
            f"Model={_safe_text(session_context.get('model'), 'runtime-selected')}",
            f"Files={session_context.get('context_file_count', 0)}",
            f"WorkMode={_safe_text(session_context.get('work_mode'), 'chat')}",
            f"Task={_safe_text(session_context.get('task_id'), 'none')}",
            f"LocalTime={_safe_text(session_context.get('current_datetime_local'), 'not supplied')}",
            f"Timezone={_safe_text(session_context.get('timezone_name'), 'local')}",
            f"Root={_safe_text(session_context.get('project_root'))}",
            f"Read={'on' if session_context.get('read_enabled') is True else 'off'}",
            f"Write={'on' if session_context.get('write_enabled') is True else 'off'}",
            f"P4={project_meta.get('status', 'unknown')}@{project_meta.get('version', 0)}",
        )),
    ]
    if task_context and task_context.strip():
        p5_lines.extend(["", "Task:", task_context.strip()])
    if agent_catalog is not None and agent_id == "main_agent":
        p5_lines.extend(["", "Registered Specialist IDs (identity only): " + "; ".join(
            f"{item['agent_id']}={item['display_name']}" for item in agent_catalog
        )])
    if project_catalog is not None and agent_id == "main_agent":
        p5_lines.extend(["", "Formal Project catalog (reference only): " + "; ".join(
            f"{item['id']}={item['name']}[{item.get('status', 'unknown')}]"
            for item in project_catalog
        )])
        p5_lines.append("Resolve only explicit project references; ask if ambiguous. Never infer from recency.")
    p5_lines.append("Claim dispatch/tool execution only after runtime confirmation.")
    p5 = "\n".join(p5_lines)

    p6 = "# P6 — Current User Request / Task Instruction\n" + (current_instruction or "").strip()
    p0_5 = format_runtime_environment(runtime_environment) if runtime_environment else (
        "# P0.5 — Verified Runtime Environment Context\nNo runtime environment snapshot was supplied for this invocation. "
        "Do not guess technical environment details or capability availability."
    )
    layers = [p0, p0_5, p1, "# P2 — Agent Role Instructions\n" + agent_role_prompt.strip(), p3, p4, p5]
    if current_instruction is not None:
        layers.append(p6)
    return "\n\n---\n\n".join(layer for layer in layers if layer.strip())


def assemble_main_agent_prompt(
    *,
    project_context: dict[str, Any] | None = None,
    session_context: dict[str, Any] | None = None,
    user_request: str | None = None,
    agent_catalog: list[dict[str, str]] | None = None,
    project_id: str | None = None,
    project_catalog: list[dict[str, str]] | None = None,
    runtime_environment: dict[str, Any] | None = None,
    compact_task_planning: bool = False,
) -> str:
    """Backward-compatible Main Agent wrapper around the canonical P0-P6 builder."""
    project_context = project_context or {}
    session_context = session_context or {}
    return assemble_runtime_prompt(
        agent_id="main_agent",
        project_id=project_id,
        session_context={
            **session_context,
            "conversation_id": session_context.get("conversation_id", session_context.get("chat_id")),
            "project_root": project_context.get("project_root"),
            "read_enabled": project_context.get("read_enabled"),
            "write_enabled": project_context.get("write_enabled"),
        },
        current_instruction=user_request,
        agent_catalog=agent_catalog,
        project_catalog=project_catalog,
        runtime_environment=runtime_environment,
        compact_task_planning=compact_task_planning,
    )
