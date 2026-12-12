from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from ..project_prompts import load_project_prompt
from ..context.runtime_environment import format_runtime_environment
from .compact_profiles import compact_project_prompt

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
    compact_specialist: bool = False,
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
            "You are the Main Agent acting as Project Planner for the Project bound to this Chat; the backend supplies the "
            "trusted Project ID. Derive a complete, actionable plan from the approved objective and scope and save it with one "
            "create_project_task_plan call. Each task needs a unique task_key, concise name, short description, deliverables, "
            "measurable completion criteria, priority and estimated effort. Keep dependencies minimal and acyclic, and the plan concise. "
            "Every non-QA task's deliverables must name a concrete file (e.g. sales_report.xlsx); tasks without a file output are not allowed. "
            "同一个文件由一个任务一次生成；不要把'创建结构 / 写入数据 / 计算'拆成多个任务。数据生成、计算和写 Excel 应合并为一个任务，用 python_run 完成。"
            "Add one final QA task that depends on all other tasks. Use at most 6 tasks. "
            "Report task IDs and plan status only from tool results. If no Project is bound, stop and ask the user to open a Chat from the intended Project."
        )
        p4 = compact_project_prompt(p4)
        p5 = "# P5 — Task Planning Session\n" + " | ".join((
            f"Chat={_safe_text(session_context.get('conversation_id'))}",
            f"Project={_safe_text(project_id, 'none')}",
            f"Model={_safe_text(session_context.get('model'), 'runtime-selected')}",
            f"P4={project_meta.get('status', 'unknown')}@{project_meta.get('version', 0)}",
        ))
        p0_5 = "# P0.5 — Runtime\nUse only tools explicitly supplied in this request."
        p2 = "# P2 — Main Agent Task Planning Role\n" + compact_role
        if p3.startswith("# P3 — Approved Global Rules\nNo approved global rules") or "No additional global rules have been approved" in p3:
            p3 = ""  # nothing to enforce; skip the empty layer in bounded planning turns
        layers = [p0, p0_5, p1, p2, p3, p4, p5]
        if current_instruction is not None:
            layers.append("# P6 — Current User Request / Task Instruction\n" + (current_instruction or "").strip())
        return "\n\n---\n\n".join(layer for layer in layers if layer.strip())

    if compact_specialist and agent_id != "main_agent":
        # D2: a small model executing one Project Task gets only what it needs.
        # The full P0.5/P1/P3/P4 background (~9k chars) made 4B models drift
        # into acting like the Main Agent and writing project plans.
        p4_short = project_scope_and_deliverables(p4, max_chars=800)
        p5 = "# P5 — Task Context\n" + " | ".join((
            f"Project={_safe_text(project_id, 'none')}",
            f"Task={_safe_text(session_context.get('task_id'), 'none')}",
            f"Model={_safe_text(session_context.get('model'), 'runtime-selected')}",
        ))
        if task_context and task_context.strip():
            p5 += "\n\n" + task_context.strip()
        rules = (
            "# Execution Rules\n"
            "- 你只检查 artifacts/ 目录下的交付文件，不能修改或创建文件；不要做项目规划。\n"
            "- 先调用工具实际打开、检查每个交付文件，再给结论。\n"
            "- 只返回一个 JSON 对象：decision (pass/fail/blocked)、summary、findings (数组)、evidence (数组)。"
        ) if agent_id == "qa_agent" else (
            "# Execution Rules\n"
            "- 你的输出目录是 artifacts/；必须用工具生成文件，文件名与任务 deliverables 一致。\n"
            "- 不要做项目规划，不要写方案或计划；直接调用工具完成这一个任务。\n"
            "- 只能调用本次请求提供的工具。工具返回成功后，用一句话列出生成的文件名。\n"
            "- 如果 previous_attempt_error 存在，先针对它修正。"
        )
        layers = [p0, "# P2 — Agent Role Instructions\n" + agent_role_prompt.strip(), p4_short, p5, rules]
        if current_instruction is not None:
            layers.append("# P6 — Current User Request / Task Instruction\n" + (current_instruction or "").strip())
        return "\n\n---\n\n".join(layer for layer in layers if layer and layer.strip())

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


def project_scope_and_deliverables(p4: str, *, max_chars: int = 800) -> str:
    """Keep only the Project Scope and Deliverables sections of a Project Prompt."""
    text = str(p4 or "").replace("\\n", "\n").strip()
    kept: list[str] = []
    for chunk in re.split(r"\n(?=## )", text):
        heading, _, body = chunk.partition("\n")
        title = heading.strip().lstrip("#").strip().lower()
        body = body.strip()
        if not body or body.startswith(("Scope details have not yet been defined", "No deliverables recorded")):
            continue
        if title.startswith(("project scope", "scope", "deliverables")):
            kept.append(heading.strip() + "\n" + body)
    if not kept:
        return ""
    result = "# P4 — Project Scope & Deliverables\n" + "\n\n".join(kept)
    if len(result) > max_chars:
        result = result[:max_chars].rstrip() + "\n[truncated]"
    return result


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


def assemble_minimal_recovery_prompt(
    *, current_instruction: str, session_context: dict[str, Any] | None = None,
    project_id: str | None = None, discovery_context: str = "",
) -> str:
    """Build a compact P1-P6 recovery profile when normal context assembly fails.

    It preserves platform safety, core system/role instructions, applicable P3/P4,
    authoritative P5 business state and the complete current P6 request. Historical
    chat is deliberately omitted, never deleted.
    """
    session_context = session_context or {}
    p0 = _read("system/p0_platform_safety.md")[:1800]
    p1 = _read("system/p1_system_core.md")[:4200]
    p2 = _read("roles/main_agent.md")[:4200]
    p3 = _read("global_rules/approved_global_rules.md", required=False)[:1200]
    if not p3:
        p3 = "No additional approved global rules are published."
    p4 = "No active Project Prompt applies to this Global Chat."
    if project_id:
        try:
            project_prompt, _ = load_project_prompt(project_id)
            p4 = project_prompt[:2500]
        except (OSError, ValueError, FileNotFoundError):
            p4 = "Active Project Prompt could not be loaded; do not invent project-specific rules."
    p5 = {
        "chat_id": session_context.get("conversation_id"),
        "project_id": project_id,
        "work_mode": session_context.get("work_mode", "chat"),
        "discovery_context": discovery_context[:4500],
        "recovery_mode": "historical messages omitted from this inference only; originals remain persisted",
    }
    p6 = str(current_instruction or "")
    return "\n\n---\n\n".join((
        "# P0 — Platform Safety\n" + p0,
        "# P1 — System Core\n" + p1,
        "# P2 — Main Agent Role\n" + p2,
        "# P3 — Approved Global Rules\n" + p3,
        "# P4 — Project Instructions\n" + p4,
        "# P5 — Bounded Recovery Context\n" + __import__("json").dumps(p5, ensure_ascii=False, default=str),
        "# P6 — Current User Request\n" + p6,
    ))
