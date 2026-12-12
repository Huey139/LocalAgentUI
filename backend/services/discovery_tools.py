from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from ..services.discovery_service import (
    create_discovery, get_discovery, get_active_discovery_for_chat,
    update_discovery, record_discovery_confirmation, select_discovery_resource,
    record_discovery_assessment, validate_discovery_ready_for_initiation,
    mark_discovery_ready_for_initiation, search_open_discoveries,
    attach_discovery_to_chat, get_business_decision_registry, _normalise_items,
)
from ..services.resource_registry import list_resources, profile_dataset_file
from ..database import connect


def _explicit_confirmation(text: str) -> bool:
    value = (text or "").strip()
    if re.search(r"(我确认|我同意|确认这个|确认需求|确认以上|确认全部|同意这个|同意方案|同意以上|同意全部|没问题|就按这个|按这个方案|批准|approved|confirmed|that's correct|sounds good|yes,? proceed)", value, re.IGNORECASE):
        return True
    return bool(re.fullmatch(r"(确认|同意|确定|可以|好的|yes|approved|confirmed)[，。.! ]*", value, re.IGNORECASE))


def _explicitly_selects_resource(text: str, resource: dict[str, Any]) -> bool:
    value = (text or "").lower()
    name = str(resource.get("resource_name") or "").lower()
    rid = str(resource.get("resource_id") or "").lower()
    source_name = Path(str(resource.get("source_location") or "")).name.lower()
    selection_cue = bool(re.search(r"(使用|选择|采用|就用|用这个|use|select|choose|use the)", value, re.IGNORECASE))
    return selection_cue and bool((name and name in value) or (source_name and source_name in value) or (rid and rid in value))


def register_discovery_tools(tool_manager, *, chat_id: str, user_text: str, workspace_root: Path,
                             resume_mode: bool = False) -> None:
    """Register Discovery tools scoped to this Chat; global resources are candidates only."""
    active = get_active_discovery_for_chat(chat_id)
    schemas: list[tuple[dict[str, Any], Any]] = []

    if active is None and resume_mode:
        schemas.append(({
            "type": "function", "function": {
                "name": "search_project_discoveries",
                "description": "Search open historical Discovery records. Use only when the user explicitly asks to resume a prior Discovery. Search results are candidates and do not attach anything to this Chat.",
                "parameters": {"type": "object", "properties": {
                    "query": {"type": "string"}
                }, "required": ["query"], "additionalProperties": False}
            }
        }, lambda args: {"discoveries": search_open_discoveries(str(args.get("query") or ""))}))
        schemas.append(({
            "type": "function", "function": {
                "name": "resume_project_discovery",
                "description": "Attach a historical Discovery to this Chat only when the current user message explicitly requests resumption and identifies the exact Discovery by title or ID.",
                "parameters": {"type": "object", "properties": {
                    "discovery_id": {"type": "string"}
                }, "required": ["discovery_id"], "additionalProperties": False}
            }
        }, lambda args: attach_discovery_to_chat(str(args.get("discovery_id") or ""), chat_id, user_text)))
    elif active is None:
        schemas.append(({
            "type": "function", "function": {
                "name": "create_project_discovery",
                "description": "Create an independent Discovery record for a new project idea. This is NOT a Proposal or Project. Use only when the user has expressed intent to explore a new project. After creating it, continue requirements discovery and ask the next essential question; do not create an Initiation Package.",
                "parameters": {"type": "object", "properties": {
                    "title": {"type": "string"},
                    "original_request": {"type": "string"},
                    "business_objective": {"type": "string"}
                }, "required": ["original_request"], "additionalProperties": False}
            }
        }, lambda args: create_discovery(
            chat_id, user_text,
            str(args.get("title") or ""), ""
        )))
    else:
        discovery_id = active["discovery_id"]
        schemas.append(({
            "type": "function", "function": {
                "name": "get_project_discovery",
                "description": "Read the active Discovery record for this Chat.",
                "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}
            }
        }, lambda args: get_discovery(discovery_id) or {}))
        schemas.append(({
            "type": "function", "function": {
                "name": "get_business_decision_registry",
                "description": "Read durable user confirmations and delegated decisions for the active Discovery. Reuse confirmed decisions; treat delegated items as assigned authority, not missing user input. Never ask the user to repeat a stored decision unless a material conflict exists.",
                "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}
            }
        }, lambda args: {"discovery_id": discovery_id, "decisions": get_business_decision_registry(discovery_id)}))
        schemas.append(({
            "type": "function", "function": {
                "name": "update_project_discovery",
                "description": "Update draft Discovery information based on the user's current discussion. This cannot confirm requirements or mark Discovery ready.",
                "parameters": {"type": "object", "properties": {
                    "updates": {"type": "object", "description": "Allowed fields: title, business_objective, requirements, expected_outputs, data_sources, feasibility, planning, team_recommendation, acceptance_criteria, unresolved_items."}
                }, "required": ["updates"], "additionalProperties": False}
            }
        }, lambda args: _update_discovery_draft(discovery_id, args.get("updates") or {})))
        schemas.append(({
            "type": "function", "function": {
                "name": "record_discovery_user_confirmation",
                "description": "Record an explicit confirmation from the current user message. The backend verifies that the current message contains affirmative confirmation language and stores that exact message as evidence.",
                "parameters": {"type": "object", "properties": {
                    "item": {"type": "string"}
                }, "required": ["item"], "additionalProperties": False}
            }
        }, lambda args: (
            record_discovery_confirmation(discovery_id, str(args.get("item") or ""), user_text)
            if _explicit_confirmation(user_text) else
            {"success": False, "error": "The current user message does not contain an explicit confirmation."}
        )))
        if re.search(r"(数据|文件|csv|excel|dataset|data source|数据表|数据库)", user_text, re.IGNORECASE):
            schemas.append(({
                "type": "function", "function": {
                    "name": "list_discovery_resource_candidates",
                    "description": "FIRST STEP for data-source discovery: list registered Workspace resources. Treat the returned resource_id as the only valid selection identifier; never guess IDs from filenames. Listing never selects or binds a resource to this Discovery.",
                    "parameters": {"type": "object", "properties": {
                        "resource_type": {"type": "string", "enum": ["dataset", "database", "file"]}
                    }, "required": [], "additionalProperties": False}
                }
            }, lambda args: {
                "discovery_id": discovery_id,
                "resources": _list_discovery_candidates(str(args.get("resource_type") or "dataset")),
                "notice": "Candidate resources only. Use the exact resource_id returned here. None are selected or bound until the user explicitly chooses one."
            }))
            schemas.append(({
                "type": "function", "function": {
                    "name": "select_discovery_resource",
                    "description": "Select a candidate using the exact resource_id returned by list_discovery_resource_candidates. The backend also resolves an exact filename for compatibility. Only select if the current user message explicitly chose that exact file; never invent or normalize a filename.",
                    "parameters": {"type": "object", "properties": {
                        "resource_id": {"type": "string"}
                    }, "required": ["resource_id"], "additionalProperties": False}
                }
            }, lambda args: _select_resource(discovery_id, str(args.get("resource_id") or ""), user_text)))
            schemas.append(({
                "type": "function", "function": {
                    "name": "assess_discovery_resource",
                    "description": "Profile a user-selected CSV file from the workspace. This creates measured assessment evidence but does not itself mean the data is feasible or accepted.",
                    "parameters": {"type": "object", "properties": {
                        "resource_id": {"type": "string"}
                    }, "required": ["resource_id"], "additionalProperties": False}
                }
            }, lambda args: _assess_resource(discovery_id, str(args.get("resource_id") or ""), workspace_root)))
        schemas.append(({
            "type": "function", "function": {
                "name": "validate_discovery_for_initiation",
                "description": "Check whether the Discovery contains required objective, requirements, outputs, acceptance criteria, feasibility assessment and user confirmation. Validation does not create a Proposal.",
                "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}
            }
        }, lambda args: validate_discovery_ready_for_initiation(discovery_id)))
        schemas.append(({
            "type": "function", "function": {
                "name": "mark_discovery_ready_for_initiation",
                "description": "Mark Discovery ready for Initiation only after backend validation succeeds. Does not create a Proposal or approve a Project.",
                "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}
            }
        }, lambda args: mark_discovery_ready_for_initiation(discovery_id)))

    for schema, handler in schemas:
        tool_manager.register_schema(schema, handler)


def _update_discovery_draft(discovery_id: str, updates: dict[str, Any]) -> dict[str, Any]:
    updates = dict(updates or {})
    if "data_source_decision" in updates:
        decision = updates.pop("data_source_decision")
        # This is a planning decision only. It cannot select a resource; explicit
        # select_discovery_resource remains the sole selection operation.
        if "data_sources" not in updates:
            if isinstance(decision, dict):
                status = str(decision.get("status") or decision.get("decision") or "pending").lower()
                allowed = {"pending", "not_available", "needs_access", "external_source_pending"}
                status = status if status in allowed else "pending"
                updates["data_sources"] = [{"selection_status": status, "decision_note": str(decision.get("rationale") or decision.get("note") or "")}]
            elif isinstance(decision, str):
                updates["data_sources"] = [{"selection_status": "pending", "decision_note": decision}]
            else:
                raise ValueError("data_source_decision must be text or an object.")
    if "status" in updates:
        raise ValueError("Discovery status is controlled by backend workflow operations.")
    if "assessments" in updates:
        raise ValueError("Assessment evidence can only be written by the backend assessment operation.")
    for field in ("requirements", "expected_outputs", "acceptance_criteria"):
        if field in updates:
            updates[field] = _normalise_items(updates[field], field)
    # Stage advancement is derived from the type of information being persisted.
    if "acceptance_criteria" in updates:
        updates["status"] = "awaiting_confirmation"
    elif "feasibility" in updates:
        updates["status"] = "feasibility_review"
    elif "data_sources" in updates:
        updates["status"] = "data_source_identification"
    elif any(key in updates for key in ("business_objective", "requirements", "expected_outputs")):
        updates["status"] = "requirement_discovery"
    return update_discovery(discovery_id, updates)


def _list_discovery_candidates(resource_type: str) -> list[dict[str, Any]]:
    # CSV uploads are registered as datasets, while older tool prompts sometimes
    # request "file". Return both compatible classes instead of an empty list.
    if resource_type == "file":
        resources = list_resources(None)
        return [item for item in resources if item.get("resource_type") in {"dataset", "file", "document"}]
    return list_resources(resource_type if resource_type in {"dataset", "database", "document"} else "dataset")


def _select_resource(discovery_id: str, resource_id: str, user_text: str) -> dict[str, Any]:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM sys_resources WHERE resource_id=? OR resource_name=? OR source_location=? ORDER BY updated_at DESC LIMIT 1",
            (resource_id, resource_id, resource_id),
        ).fetchone()
    if row is None:
        raise ValueError("Resource not found. Call list_discovery_resource_candidates and use its exact resource_id; do not substitute or rename the filename.")
    resource = dict(row)
    if not _explicitly_selects_resource(user_text, resource):
        raise ValueError("The current user message must explicitly select this resource by name or ID.")
    return select_discovery_resource(discovery_id, resource, user_text)


def _assess_resource(discovery_id: str, resource_id: str, workspace_root: Path) -> dict[str, Any]:
    discovery = get_discovery(discovery_id)
    if not discovery:
        raise ValueError("Discovery not found.")
    selected = next((item for item in discovery.get("data_sources", [])
                     if item.get("resource_id") == resource_id and item.get("selection_status") == "selected"), None)
    if not selected:
        raise ValueError("The resource must be selected by the user before assessment.")
    source = (workspace_root / str(selected.get("source_location") or "")).resolve()
    root = workspace_root.resolve()
    if source != root and root not in source.parents:
        raise ValueError("Resource path is outside the configured workspace.")
    profile = profile_dataset_file(source)
    assessment = {
        "assessment_id": __import__("uuid").uuid4().hex,
        "resource_id": resource_id,
        "status": "assessed",
        "profile": profile,
    }
    updated = record_discovery_assessment(discovery_id, assessment)
    return {"discovery_id": discovery_id, "assessment": assessment, "discovery": updated}
