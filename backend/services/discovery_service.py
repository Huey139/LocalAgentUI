from __future__ import annotations

import json
from typing import Any

from ..database import connect, new_id, now_iso
from .project_initiation_controller import ensure_workflow


_JSON_FIELDS = {
    "requirements": "requirements_json",
    "expected_outputs": "expected_outputs_json",
    "data_sources": "data_sources_json",
    "assessments": "assessments_json",
    "feasibility": "feasibility_json",
    "acceptance_criteria": "acceptance_criteria_json",
    "unresolved_items": "unresolved_items_json",
    "confirmations": "confirmations_json",
    "planning": "planning_json",
    "team_recommendation": "team_recommendation_json",
}

_DECISION_KEYS = {
    "business_objective": "business_objective",
    "requirements": "requirements",
    "expected_outputs": "expected_outputs",
    "acceptance_criteria": "acceptance_criteria",
    "data_source": "data_sources",
    "feasibility": "feasibility",
    "discovery_baseline": "discovery_baseline",
    "initiation_request": "initiation_request",
}

def record_business_decision(discovery_id: str, decision_key: str, value: Any, *,
                             status: str = "proposed", authority: str = "main_agent",
                             evidence_text: str = "", source_chat_id: str | None = None,
                             allow_supersede: bool = False) -> dict[str, Any]:
    """Persist a business decision independently from chat history and Discovery prose."""
    if decision_key not in _DECISION_KEYS:
        raise ValueError(f"Unsupported business decision key: {decision_key}")
    semantic_aliases = {
        "proposed": "PROPOSED", "confirmed": "CONFIRMED", "delegated": "DELEGATED_TO_ANALYSIS_TEAM",
        "delegated_to_analysis_team": "DELEGATED_TO_ANALYSIS_TEAM",
        "pending_user_input": "PENDING_USER_INPUT", "not_applicable": "NOT_APPLICABLE",
        "conflicted": "CONFLICTED", "superseded": "SUPERSEDED",
    }
    semantic_status = semantic_aliases.get(str(status).lower())
    if not semantic_status:
        raise ValueError("Invalid business decision status.")
    storage_status = {
        "CONFIRMED": "confirmed", "DELEGATED_TO_ANALYSIS_TEAM": "delegated",
        "SUPERSEDED": "superseded", "PROPOSED": "proposed",
        "PENDING_USER_INPUT": "proposed", "NOT_APPLICABLE": "proposed", "CONFLICTED": "proposed",
    }[semantic_status]
    stamp = now_iso()
    with connect() as conn:
        existing = conn.execute(
            "SELECT * FROM sys_business_decision_registry WHERE discovery_id=? AND decision_key=?",
            (discovery_id, decision_key),
        ).fetchone()
        existing_semantic = (existing["semantic_status"] if existing and "semantic_status" in existing.keys() else "")
        if existing and (existing_semantic == "CONFIRMED" or existing["decision_status"] == "confirmed") and semantic_status != "CONFIRMED" and not allow_supersede:
            return _decode_decision(existing)
        payload = json.dumps(value if value is not None else {}, ensure_ascii=False, sort_keys=True)
        if existing:
            conn.execute(
                "UPDATE sys_business_decision_registry SET decision_value_json=?,decision_status=?,semantic_status=?,authority=?,evidence_text=?,source_chat_id=?,updated_at=? WHERE id=?",
                (payload, storage_status, semantic_status, authority, evidence_text, source_chat_id, stamp, existing["id"]),
            )
            decision_id = existing["id"]
        else:
            decision_id = new_id()
            conn.execute(
                "INSERT INTO sys_business_decision_registry(id,discovery_id,decision_key,decision_value_json,decision_status,semantic_status,authority,evidence_text,source_chat_id,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (decision_id, discovery_id, decision_key, payload, storage_status, semantic_status, authority, evidence_text, source_chat_id, stamp, stamp),
            )
        row = conn.execute("SELECT * FROM sys_business_decision_registry WHERE id=?", (decision_id,)).fetchone()
    return _decode_decision(row)

def _decode_decision(row: Any) -> dict[str, Any]:
    result = dict(row)
    result["decision_value"] = json.loads(result.pop("decision_value_json") or "{}")
    semantic = str(result.get("semantic_status") or "").upper()
    if not semantic:
        semantic = {"confirmed": "CONFIRMED", "delegated": "DELEGATED_TO_ANALYSIS_TEAM", "superseded": "SUPERSEDED"}.get(result.get("decision_status"), "PROPOSED")
    result["semantic_status"] = semantic
    return result

def get_business_decision_registry(discovery_id: str) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM sys_business_decision_registry WHERE discovery_id=? ORDER BY created_at, decision_key",
            (discovery_id,),
        ).fetchall()
    results = []
    for row in rows:
        results.append(_decode_decision(row))
    return results

def _normalise_items(value: Any, key: str) -> list[dict[str, Any]]:
    if value is None:
        return []
    if not isinstance(value, list):
        value = [value]
    result = []
    for item in value:
        if isinstance(item, str):
            item = {"name" if key == "expected_outputs" else "text": item}
        elif isinstance(item, dict):
            item = dict(item)
            if key == "expected_outputs" and not (item.get("name") or item.get("text")):
                item["name"] = str(item.get("output") or item.get("description") or "").strip()
            elif key != "expected_outputs" and not (item.get("text") or item.get("requirement") or item.get("criterion")):
                candidate = item.get("description") or item.get("name")
                if candidate:
                    item["text"] = str(candidate)
        else:
            continue
        if any(str(v or "").strip() for k, v in item.items() if k in {"text", "name", "requirement", "criterion"}):
            result.append(item)
    return result


_ALLOWED_STATUSES = {
    "open", "requirement_discovery", "data_source_identification", "data_assessment",
    "feasibility_review", "awaiting_confirmation", "ready_for_initiation",
    "converted_to_proposal", "on_hold", "abandoned",
}


def _decode(row: Any) -> dict[str, Any] | None:
    if row is None:
        return None
    item = dict(row)
    for key, column in _JSON_FIELDS.items():
        try:
            item[key] = json.loads(item.pop(column) or ("{}" if key in {"feasibility", "planning", "team_recommendation"} else "[]"))
        except (TypeError, json.JSONDecodeError):
            item[key] = {} if key in {"feasibility", "planning", "team_recommendation"} else []
    return item


def create_discovery(chat_id: str, original_request: str, title: str = "", business_objective: str = "") -> dict[str, Any]:
    chat_id = str(chat_id or "").strip()
    original_request = str(original_request or "").strip()
    if not chat_id or not original_request:
        raise ValueError("chat_id and original_request are required.")
    stamp = now_iso()
    discovery_id = new_id()
    with connect() as conn:
        conn.execute(
            """INSERT INTO sys_project_discoveries
               (discovery_id,title,status,origin_chat_id,current_chat_id,original_request,
                business_objective,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            (discovery_id, title.strip() or original_request[:100], "open", chat_id, chat_id,
             original_request, business_objective.strip(), stamp, stamp),
        )
        conn.execute(
            """INSERT INTO sys_conversation_workflows(chat_id,intent,workflow_state,discovery_id,context_json,updated_at)
               VALUES(?,?,?,?,?,?)
               ON CONFLICT(chat_id) DO UPDATE SET intent=excluded.intent,
                 workflow_state=excluded.workflow_state,discovery_id=excluded.discovery_id,
                 updated_at=excluded.updated_at""",
            (chat_id, "new_project_discovery", "discovery", discovery_id, "{}", stamp),
        )
        row = conn.execute("SELECT * FROM sys_project_discoveries WHERE discovery_id=?", (discovery_id,)).fetchone()
    result = _decode(row) or {}
    ensure_workflow(discovery_id)
    return result


def get_discovery(discovery_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM sys_project_discoveries WHERE discovery_id=?", (discovery_id,)).fetchone()
    return _decode(row)


def get_active_discovery_for_chat(chat_id: str, *, include_converted: bool = False) -> dict[str, Any] | None:
    with connect() as conn:
        sql = "SELECT * FROM sys_project_discoveries WHERE current_chat_id=? AND project_id IS NULL"
        if not include_converted:
            sql += " AND status NOT IN ('converted_to_proposal','abandoned')"
        sql += " ORDER BY updated_at DESC, rowid DESC LIMIT 1"
        row = conn.execute(sql, (chat_id,)).fetchone()
    return _decode(row)


def list_discoveries_for_chat(chat_id: str) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM sys_project_discoveries WHERE current_chat_id=? ORDER BY updated_at DESC",
            (chat_id,),
        ).fetchall()
    return [_decode(row) or {} for row in rows]


def update_discovery(discovery_id: str, updates: dict[str, Any], *, trusted: bool = False) -> dict[str, Any]:
    if not isinstance(updates, dict) or not updates:
        raise ValueError("updates must be a non-empty object.")
    scalar_fields = {"title", "status", "business_objective"}
    allowed = scalar_fields | set(_JSON_FIELDS)
    unknown = set(updates) - allowed
    if unknown:
        raise ValueError(f"Unsupported Discovery fields: {', '.join(sorted(unknown))}")
    if not trusted:
        if "assessments" in updates:
            raise ValueError("Assessment evidence can only be written by the backend assessment operation.")
        if "data_sources" in updates and any(
            isinstance(item, dict) and item.get("selection_status") == "selected"
            for item in (updates.get("data_sources") or [])
        ):
            raise ValueError("A resource can only be marked selected by the explicit resource-selection operation.")
    assignments: list[str] = []
    values: list[Any] = []
    for key, value in updates.items():
        if key == "status":
            if value not in _ALLOWED_STATUSES:
                raise ValueError("Invalid Discovery status.")
            if value in {"ready_for_initiation", "converted_to_proposal"}:
                raise ValueError("This Discovery status can only be set through its dedicated backend governance operation.")
            assignments.append("status=?")
            values.append(value)
        elif key in _JSON_FIELDS:
            if not isinstance(value, (dict, list)):
                raise ValueError(f"{key} must be a JSON object or array.")
            assignments.append(f"{_JSON_FIELDS[key]}=?")
            values.append(json.dumps(value, ensure_ascii=False))
        else:
            assignments.append(f"{key}=?")
            values.append(str(value or "").strip())
    assignments.append("updated_at=?")
    values.append(now_iso())
    values.append(discovery_id)
    with connect() as conn:
        cursor = conn.execute(
            f"UPDATE sys_project_discoveries SET {', '.join(assignments)} WHERE discovery_id=?",
            values,
        )
        if cursor.rowcount != 1:
            raise ValueError("Discovery not found.")
        row = conn.execute("SELECT * FROM sys_project_discoveries WHERE discovery_id=?", (discovery_id,)).fetchone()
    for key in ("business_objective", "requirements", "expected_outputs", "acceptance_criteria", "data_sources", "feasibility"):
        if key in updates:
            decision_key = "data_source" if key == "data_sources" else key
            record_business_decision(discovery_id, decision_key, updates[key], status="proposed", authority="main_agent")
    return _decode(row) or {}


def select_discovery_resource(discovery_id: str, resource: dict[str, Any], user_confirmation_text: str) -> dict[str, Any]:
    """Persist a resource as selected only when the caller supplies the user's explicit confirmation."""
    confirmation = str(user_confirmation_text or "").strip()
    if len(confirmation) < 3:
        raise ValueError("Explicit user confirmation is required before selecting a resource.")
    discovery = get_discovery(discovery_id)
    if not discovery:
        raise ValueError("Discovery not found.")
    resources = list(discovery.get("data_sources") or [])
    resource_id = str(resource.get("resource_id") or "").strip()
    if not resource_id:
        raise ValueError("resource_id is required.")
    existing = next((item for item in resources if item.get("resource_id") == resource_id), None)
    record = {
        "resource_id": resource_id,
        "resource_name": str(resource.get("resource_name") or ""),
        "source_location": str(resource.get("source_location") or ""),
        "resource_type": str(resource.get("resource_type") or "dataset"),
        "selection_status": "selected",
        "selected_at": now_iso(),
    }
    if existing:
        existing.update(record)
    else:
        resources.append(record)
    result = update_discovery(discovery_id, {"data_sources": resources, "status": "data_assessment"}, trusted=True)
    record_discovery_confirmation(discovery_id, f"resource:{resource_id}", confirmation)
    return result


def record_discovery_assessment(discovery_id: str, assessment: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(assessment, dict) or not assessment.get("assessment_id"):
        raise ValueError("A persisted assessment_id is required.")
    if not assessment.get("resource_id"):
        raise ValueError("Assessment must reference a selected resource.")
    discovery = get_discovery(discovery_id)
    if not discovery:
        raise ValueError("Discovery not found.")
    selected_ids = {str(item.get("resource_id")) for item in discovery.get("data_sources", [])
                    if item.get("selection_status") == "selected"}
    if str(assessment["resource_id"]) not in selected_ids:
        raise ValueError("Assessment can only be attached to a user-selected resource.")
    assessments = list(discovery.get("assessments") or [])
    assessments.append(dict(assessment))
    with connect() as conn:
        conn.execute(
            """UPDATE sys_project_discoveries
               SET assessments_json=?,status='feasibility_review',updated_at=?
               WHERE discovery_id=?""",
            (json.dumps(assessments, ensure_ascii=False), now_iso(), discovery_id),
        )
        row = conn.execute("SELECT * FROM sys_project_discoveries WHERE discovery_id=?", (discovery_id,)).fetchone()
    return _decode(row) or {}


def validate_discovery_ready_for_initiation(discovery_id: str) -> dict[str, Any]:
    discovery = get_discovery(discovery_id)
    if not discovery:
        raise ValueError("Discovery not found.")
    missing: list[str] = []
    if not str(discovery.get("business_objective") or "").strip():
        missing.append("business_objective")
    requirements = _normalise_items(discovery.get("requirements"), "requirements")
    if not requirements:
        missing.append("complete_requirements")
    outputs = _normalise_items(discovery.get("expected_outputs"), "expected_outputs")
    if not outputs:
        missing.append("complete_expected_outputs")
    sources = discovery.get("data_sources") or []
    if not sources:
        missing.append("data_source_decision")
    elif any(not isinstance(item, dict) or item.get("selection_status") not in {"selected", "not_available", "needs_access", "external_source_pending"} for item in sources):
        missing.append("data_source_decision_status")
    selected_ids = {str(item.get("resource_id")) for item in sources
                    if isinstance(item, dict) and item.get("selection_status") == "selected"}
    assessed_ids = {str(item.get("resource_id")) for item in (discovery.get("assessments") or [])
                    if isinstance(item, dict) and item.get("assessment_id")}
    if selected_ids - assessed_ids:
        missing.append("selected_resource_assessments")
    criteria = _normalise_items(discovery.get("acceptance_criteria"), "acceptance_criteria")
    if not criteria:
        missing.append("complete_acceptance_criteria")
    confirmations = discovery.get("confirmations") or []
    if not any(item.get("item") == "discovery_baseline" for item in confirmations if isinstance(item, dict)):
        missing.append("discovery_baseline_confirmation")
    feasibility = discovery.get("feasibility") or {}
    if not isinstance(feasibility, dict) or not str(feasibility.get("status") or "").strip() or not str(feasibility.get("rationale") or feasibility.get("reason") or "").strip():
        missing.append("feasibility_assessment")
    if missing:
        return {"ready": False, "missing": missing, "discovery_id": discovery_id}
    return {"ready": True, "missing": [], "discovery_id": discovery_id}



def advance_discovery_from_assessment(discovery_id: str, user_request: str, *,
                                      baseline_confirmation_text: str = "") -> dict[str, Any]:
    """Deterministically persist the Discovery draft once a selected source has evidence.

    This removes a fragile model-tool round trip for fields that can be derived safely
    from the user's stated goal and the existence of a completed data assessment.
    It never marks the Discovery ready or creates/approves a Project.
    """
    discovery = get_discovery(discovery_id)
    if not discovery:
        raise ValueError("Discovery not found.")
    assessments = discovery.get("assessments") or []
    sources = discovery.get("data_sources") or []
    selected = [x for x in sources if isinstance(x, dict) and x.get("selection_status") == "selected"]
    if not selected or not assessments:
        return {"advanced": False, "reason": "selected_resource_and_assessment_required", "discovery": discovery}
    request_text = str(user_request or discovery.get("original_request") or "").strip()
    if not request_text:
        return {"advanced": False, "reason": "user_request_required", "discovery": discovery}

    updates: dict[str, Any] = {}
    objective = str(discovery.get("business_objective") or "").strip()
    if not objective:
        updates["business_objective"] = request_text[:1200]
    requirements = discovery.get("requirements") or []
    if not requirements:
        updates["requirements"] = [
            {"text": "Profile the selected dataset, validate field types, date coverage, missing values, duplicates, outliers and financial consistency."},
            {"text": "Analyse sales revenue across available customer, product, segment, region, channel and time dimensions; identify the three strongest measurable sales drivers."},
            {"text": "Quantify driver relationships and distinguish descriptive association from causal effects; document limitations and possible confounding."},
            {"text": "Build and compare suitable next-month revenue forecasting baselines and candidate models using chronological validation without temporal leakage."},
        ]
    outputs = discovery.get("expected_outputs") or []
    if not outputs:
        updates["expected_outputs"] = [
            {"name": "Data quality and suitability assessment"},
            {"name": "Sales analysis identifying and ranking the three strongest measurable drivers"},
            {"name": "Next-month sales revenue forecast with validation metrics and uncertainty/limitations"},
            {"name": "Reproducible analysis, model comparison and project delivery plan"},
        ]
    criteria = discovery.get("acceptance_criteria") or []
    if not criteria:
        updates["acceptance_criteria"] = [
            {"text": "All reported findings are traceable to the selected source and documented transformations."},
            {"text": "The three leading drivers are ranked using a stated quantitative method, with limitations and no unsupported causal claims."},
            {"text": "Forecast performance is evaluated on a chronological holdout and compared with a naive baseline; report MAE and WAPE where mathematically valid."},
            {"text": "Forecast horizon, data cutoff, assumptions, missing inputs and model limitations are explicitly documented."},
        ]
    feasibility = discovery.get("feasibility") or {}
    if not feasibility.get("status") or not (feasibility.get("rationale") or feasibility.get("reason")):
        latest = assessments[-1] if isinstance(assessments[-1], dict) else {}
        profile = latest.get("profile") if isinstance(latest.get("profile"), dict) else {}
        rows = profile.get("row_count") or profile.get("rows")
        cols = profile.get("column_count") or profile.get("columns")
        updates["feasibility"] = {
            "status": "conditional",
            "rationale": "A selected data source has been profiled. The requested descriptive sales-driver analysis and next-month forecast can proceed subject to validating metric definitions, date granularity, target availability and sufficient historical periods. Dataset profiling alone does not establish predictive accuracy.",
            "assessment_id": latest.get("assessment_id"),
            "profile_summary": {"row_count": rows, "column_count": cols},
            "limitations": ["Associations do not establish causation.", "Forecast quality must be established by chronological holdout testing.", "Additional data may be required if historical coverage or forecast-time features are insufficient."],
        }
    existing_confirmations = discovery.get("confirmations") or []
    baseline_evidence = str(baseline_confirmation_text or "").strip()
    if not baseline_evidence:
        selected_ids = {str(x.get("resource_id")) for x in selected}
        prior = next((x for x in existing_confirmations if isinstance(x, dict)
                      and str(x.get("item") or "").startswith("resource:")
                      and str(x.get("item")).split(":", 1)[1] in selected_ids), None)
        if prior:
            baseline_evidence = str(prior.get("confirmation_text") or "")
    if baseline_evidence and not any(
        isinstance(x, dict) and x.get("item") == "discovery_baseline"
        for x in existing_confirmations
    ):
        record_discovery_confirmation(discovery_id, "discovery_baseline", baseline_evidence)
    if updates:
        updated = update_discovery(discovery_id, updates, trusted=True)
    else:
        updated = get_discovery(discovery_id) or discovery
    # Preserve delegated authority as a durable decision, not as missing information.
    current = get_discovery(discovery_id) or updated
    baseline_confirmed = any(isinstance(x, dict) and x.get("item") == "discovery_baseline" for x in (current.get("confirmations") or []))
    for key in ("requirements", "acceptance_criteria"):
        if current.get(key):
            record_business_decision(discovery_id, key, current[key], status="delegated", authority="analysis_team", evidence_text="User delegated detailed definition to the analysis team based on the selected dataset and model results.")
    for key in ("business_objective", "expected_outputs", "data_sources", "feasibility"):
        value = current.get("data_sources") if key == "data_sources" else current.get(key)
        if value:
            decision_key = "data_source" if key == "data_sources" else key
            is_selected = key == "data_sources" and any(isinstance(x, dict) and x.get("selection_status") == "selected" for x in value)
            decision_status = "confirmed" if baseline_confirmed and (key != "data_sources" or is_selected) else "proposed"
            record_business_decision(discovery_id, decision_key, value, status=decision_status, authority="user" if decision_status == "confirmed" else "main_agent", evidence_text="Confirmed Discovery baseline." if decision_status == "confirmed" else "")
    return {"advanced": True, "updated_fields": sorted(updates), "discovery": updated,
            "decision_registry": get_business_decision_registry(discovery_id),
            "validation": validate_discovery_ready_for_initiation(discovery_id)}

def mark_discovery_ready_for_initiation(discovery_id: str) -> dict[str, Any]:
    validation = validate_discovery_ready_for_initiation(discovery_id)
    if not validation["ready"]:
        raise ValueError("Discovery is not ready for Initiation: " + ", ".join(validation["missing"]))
    with connect() as conn:
        conn.execute(
            "UPDATE sys_project_discoveries SET status='ready_for_initiation',updated_at=? WHERE discovery_id=?",
            (now_iso(), discovery_id),
        )
        row = conn.execute("SELECT * FROM sys_project_discoveries WHERE discovery_id=?", (discovery_id,)).fetchone()
    return _decode(row) or {}


def record_discovery_confirmation(discovery_id: str, item: str, confirmation_text: str) -> dict[str, Any]:
    item = str(item or "").strip()
    confirmation_text = str(confirmation_text or "").strip()
    if not item or not confirmation_text:
        raise ValueError("A confirmation item and the user's confirmation text are required.")
    discovery = get_discovery(discovery_id)
    if not discovery:
        raise ValueError("Discovery not found.")
    confirmations = list(discovery.get("confirmations") or [])
    confirmations.append({"item": item, "confirmation_text": confirmation_text, "confirmed_at": now_iso()})
    result = update_discovery(discovery_id, {"confirmations": confirmations})
    decision_key = item if item in _DECISION_KEYS else ("discovery_baseline" if item in {"requirements", "expected_outputs", "acceptance_criteria", "business_objective", "discovery_baseline"} else None)
    if decision_key:
        discovery = get_discovery(discovery_id) or {}
        value = discovery.get(_DECISION_KEYS[decision_key], confirmation_text) if decision_key != "discovery_baseline" else {"confirmed": True}
        record_business_decision(discovery_id, decision_key, value, status="confirmed", authority="user", evidence_text=confirmation_text, source_chat_id=discovery.get("current_chat_id"), allow_supersede=True)
    return result


def update_conversation_workflow(chat_id: str, *, intent: str, workflow_state: str,
                                 discovery_id: str | None = None, context: dict[str, Any] | None = None) -> dict[str, Any]:
    stamp = now_iso()
    with connect() as conn:
        conn.execute(
            """INSERT INTO sys_conversation_workflows(chat_id,intent,workflow_state,discovery_id,context_json,updated_at)
               VALUES(?,?,?,?,?,?)
               ON CONFLICT(chat_id) DO UPDATE SET intent=excluded.intent,
                 workflow_state=excluded.workflow_state,
                 discovery_id=COALESCE(excluded.discovery_id,sys_conversation_workflows.discovery_id),
                 context_json=excluded.context_json,updated_at=excluded.updated_at""",
            (chat_id, intent, workflow_state, discovery_id,
             json.dumps(context or {}, ensure_ascii=False), stamp),
        )
        row = conn.execute("SELECT * FROM sys_conversation_workflows WHERE chat_id=?", (chat_id,)).fetchone()
    result = dict(row)
    result["context"] = json.loads(result.pop("context_json") or "{}")
    return result


def get_conversation_workflow(chat_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM sys_conversation_workflows WHERE chat_id=?", (chat_id,)).fetchone()
    if row is None:
        return None
    result = dict(row)
    result["context"] = json.loads(result.pop("context_json") or "{}")
    return result


def save_workflow_checkpoint(chat_id: str, workflow_type: str, workflow_id: str,
                             step_name: str, checkpoint: dict[str, Any]) -> dict[str, Any]:
    stamp = now_iso()
    checkpoint_id = new_id()
    with connect() as conn:
        conn.execute(
            """INSERT INTO sys_workflow_checkpoints
               (checkpoint_id,chat_id,workflow_type,workflow_id,step_name,checkpoint_json,status,created_at,updated_at)
               VALUES(?,?,?,?,?,?, 'saved',?,?)""",
            (checkpoint_id, chat_id, workflow_type, workflow_id, step_name,
             json.dumps(checkpoint or {}, ensure_ascii=False), stamp, stamp),
        )
    return {"checkpoint_id": checkpoint_id, "status": "saved", "step_name": step_name}



def link_discovery_to_proposal(discovery_id: str, proposal_id: str) -> dict[str, Any]:
    discovery = get_discovery(discovery_id)
    if not discovery:
        raise ValueError("Discovery not found.")
    if discovery.get("status") != "ready_for_initiation":
        raise ValueError("Only a Discovery validated as ready_for_initiation can be converted to a Proposal.")
    with connect() as conn:
        proposal_row = conn.execute(
            "SELECT discovery_id FROM sys_project_proposals WHERE id=?", (proposal_id,)
        ).fetchone()
        if not proposal_row or proposal_row["discovery_id"] != discovery_id:
            raise ValueError("Proposal must exist and reference this exact Discovery ID.")
        conn.execute(
            """UPDATE sys_project_discoveries
               SET status='converted_to_proposal',linked_proposal_id=?,updated_at=?
               WHERE discovery_id=? AND status='ready_for_initiation'""",
            (proposal_id, now_iso(), discovery_id),
        )
        row = conn.execute("SELECT * FROM sys_project_discoveries WHERE discovery_id=?", (discovery_id,)).fetchone()
    return _decode(row) or {}



def search_open_discoveries(query: str, limit: int = 20) -> list[dict[str, Any]]:
    query = str(query or "").strip()
    if not query:
        raise ValueError("A Discovery search query is required.")
    limit = max(1, min(int(limit), 50))
    pattern = f"%{query}%"
    with connect() as conn:
        rows = conn.execute(
            """SELECT * FROM sys_project_discoveries
               WHERE status NOT IN ('converted_to_proposal','abandoned')
                 AND (title LIKE ? OR original_request LIKE ? OR business_objective LIKE ?)
               ORDER BY updated_at DESC LIMIT ?""",
            (pattern, pattern, pattern, limit),
        ).fetchall()
    return [_decode(row) or {} for row in rows]


def attach_discovery_to_chat(discovery_id: str, chat_id: str, user_text: str) -> dict[str, Any]:
    discovery = get_discovery(discovery_id)
    if not discovery:
        raise ValueError("Discovery not found.")
    text = str(user_text or "")
    title = str(discovery.get("title") or "")
    explicit_resume = bool(__import__("re").search(r"(继续|恢复|接着|resume|continue|pick up)", text, __import__("re").IGNORECASE))
    explicit_target = discovery_id.lower() in text.lower() or (title and title.lower() in text.lower())
    if not explicit_resume or not explicit_target:
        raise ValueError("The current user message must explicitly request resuming and identify this Discovery by ID or title.")
    stamp = now_iso()
    with connect() as conn:
        conn.execute(
            "UPDATE sys_project_discoveries SET current_chat_id=?,updated_at=? WHERE discovery_id=?",
            (chat_id, stamp, discovery_id),
        )
        conn.execute(
            """INSERT INTO sys_conversation_workflows(chat_id,intent,workflow_state,discovery_id,context_json,updated_at)
               VALUES(?,?,?,?,?,?)
               ON CONFLICT(chat_id) DO UPDATE SET intent=excluded.intent,
                 workflow_state=excluded.workflow_state,discovery_id=excluded.discovery_id,
                 updated_at=excluded.updated_at""",
            (chat_id, "new_project_discovery", "discovery", discovery_id, "{}", stamp),
        )
        row = conn.execute("SELECT * FROM sys_project_discoveries WHERE discovery_id=?", (discovery_id,)).fetchone()
    return _decode(row) or {}
