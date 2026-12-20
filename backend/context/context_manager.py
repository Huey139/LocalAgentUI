from __future__ import annotations

from datetime import datetime
from typing import Any


def build_session_context(
    *,
    conversation_id: str,
    model: str,
    context_files: list[str] | None = None,
    project_id: str | None = None,
    session_id: str | None = None,
    work_mode: str = "chat",
    task_id: str | None = None,
    context_id: str | None = None,
    execution_job_id: str | None = None,
) -> dict[str, Any]:
    """Build bounded P5 metadata with a host-local current timestamp."""
    return {
        "conversation_id": conversation_id,
        "session_id": session_id or conversation_id,
        "project_id": project_id,
        "model": model,
        "context_file_count": len(context_files or []),
        "work_mode": work_mode,
        "task_id": task_id,
        "context_id": context_id,
        "execution_job_id": execution_job_id,
        "current_datetime_local": _user_now().isoformat(timespec="seconds"),
        "timezone_name": _user_zone_name(),
        "location": _user_location(),
    }


def _user_now() -> datetime:
    try:
        from ..core.language import local_now
        return local_now()
    except Exception:
        return datetime.now().astimezone()


def _user_zone_name() -> str:
    try:
        from ..core.language import effective_timezone
        return effective_timezone() or datetime.now().astimezone().tzname() or "local"
    except Exception:
        return datetime.now().astimezone().tzname() or "local"


def _user_location() -> str:
    try:
        from ..core.language import user_location
        return user_location()
    except Exception:
        return ""


def build_task_context(*, task_id: str | None = None, task_description: str = "", supplied_context: str = "") -> str:
    parts = []
    if task_id:
        parts.append(f"Task ID: {task_id}")
    if task_description.strip():
        parts.append("Task Description:\n" + task_description.strip())
    if supplied_context.strip():
        parts.append("Relevant Context:\n" + supplied_context.strip())
    return "\n\n".join(parts)


def build_discovery_context(*, discovery: dict[str, Any], decisions: list[dict[str, Any]] | None = None,
                           workflow: dict[str, Any] | None = None, next_action: dict[str, Any] | None = None,
                           max_chars: int = 9000) -> str:
    """Create a bounded, structured P5 context from persisted business state.

    Original chat history remains in SQLite; only decision-relevant fields are
    included in the model request. Confirmed/delegated decisions are explicit.
    """
    def compact(value: Any, limit: int = 1800) -> Any:
        text = __import__("json").dumps(value, ensure_ascii=False, default=str)
        if len(text) <= limit:
            return value
        return {"summary": text[: max(0, limit - 80)] + "…[bounded; full record remains persisted]"}

    decision_items = []
    for item in decisions or []:
        decision_items.append({
            "decision_key": item.get("decision_key"),
            "status": item.get("semantic_status") or item.get("decision_status"),
            "authority": item.get("authority"),
            "value": compact(item.get("decision_value"), 900),
            "evidence": str(item.get("evidence_text") or "")[:500],
        })
    stage_items = []
    for item in (workflow or {}).get("stages", []):
        stage_items.append({"stage": item.get("stage_key"), "status": item.get("status")})
    payload = {
        "discovery_id": discovery.get("discovery_id"),
        "title": discovery.get("title"),
        "status": discovery.get("status"),
        "business_objective": discovery.get("business_objective"),
        "requirements": compact(discovery.get("requirements") or [], 1400),
        "expected_outputs": compact(discovery.get("expected_outputs") or [], 900),
        "data_sources": compact(discovery.get("data_sources") or [], 1000),
        "assessments": compact(discovery.get("assessments") or [], 1800),
        "feasibility": compact(discovery.get("feasibility") or {}, 1000),
        "planning": compact(discovery.get("planning") or {}, 1000),
        "team_recommendation": compact(discovery.get("team_recommendation") or {}, 1000),
        "acceptance_criteria": compact(discovery.get("acceptance_criteria") or [], 900),
        "decisions": decision_items,
        "workflow": {"current_stage": (workflow or {}).get("current_stage"),
                     "status": (workflow or {}).get("status"), "stages": stage_items},
        "next_action": next_action or {},
    }
    json_module = __import__("json")
    rendered = json_module.dumps(payload, ensure_ascii=False, default=str)
    if len(rendered) > max_chars:
        # Rebuild a valid smaller object rather than cutting JSON mid-token.
        compact_payload = {
            "discovery_id": payload["discovery_id"],
            "title": str(payload.get("title") or "")[:160],
            "status": payload.get("status"),
            "business_objective": str(payload.get("business_objective") or "")[:500],
            "requirements": compact(discovery.get("requirements") or [], 500),
            "expected_outputs": compact(discovery.get("expected_outputs") or [], 350),
            "data_sources": compact(discovery.get("data_sources") or [], 350),
            "decisions": [{"decision_key": x.get("decision_key"), "status": x.get("status"),
                           "authority": x.get("authority"), "value": compact(x.get("value"), 300)}
                          for x in decision_items[:20]],
            "workflow": {"current_stage": (workflow or {}).get("current_stage"),
                         "status": (workflow or {}).get("status"),
                         "stages": stage_items},
            "next_action": next_action or {},
            "context_budget_applied": True,
        }
        rendered = json_module.dumps(compact_payload, ensure_ascii=False, default=str)
        if len(rendered) > max_chars:
            compact_payload["decisions"] = compact_payload["decisions"][:8]
            compact_payload["workflow"]["stages"] = compact_payload["workflow"]["stages"][:5]
            rendered = json_module.dumps(compact_payload, ensure_ascii=False, default=str)
    return (
        "PERSISTED DISCOVERY CONTEXT (authoritative backend state):\n" + rendered +
        "\nDecision rules: CONFIRMED is binding; DELEGATED_TO_ANALYSIS_TEAM is assigned work, not missing user input; "
        "PENDING_USER_INPUT blocks only when genuinely essential; PROPOSED is not user-approved; CONFLICTED requires resolution. "
        "Do not ask users to repeat confirmed or delegated decisions. Discovery completion never authorizes a Project. "
        "Proposal approval remains a separate governance gate."
    )
