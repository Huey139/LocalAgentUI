from __future__ import annotations

import json
from typing import Any

from ..database import connect, new_id, now_iso

SCOPE_TYPES = ("business", "data", "technical")
REQUIRED_SECTIONS = ("requirements_traceability", "scope", "readiness", "project_plan", "resource_analysis", "team_plan", "deliverables", "risks", "acceptance_criteria")


def _decode(row: Any) -> dict[str, Any]:
    item = dict(row)
    item["package"] = json.loads(item.pop("package_json"))
    item["validation"] = json.loads(item.pop("validation_json") or "{}")
    return item


def _nonempty(value: Any) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, set, dict)):
        return bool(value)
    return value is not None


def validate_initiation_package(package: dict[str, Any], proposal_id: str | None = None) -> dict[str, Any]:
    """Validate package structure and resolve readiness evidence against persisted records."""
    if not isinstance(package, dict):
        raise ValueError("Initiation package must be a JSON object.")
    missing = [key for key in REQUIRED_SECTIONS if key not in package]
    if missing:
        raise ValueError("Initiation package is missing required sections: " + ", ".join(missing))
    traceability = package.get("requirements_traceability")
    if not isinstance(traceability, dict) or not _nonempty(traceability.get("source_request_summary")):
        raise ValueError("requirements_traceability must preserve a non-empty source_request_summary from the user's request.")
    requirements = traceability.get("requirements")
    deliverables_for_trace = package.get("deliverables")
    if not isinstance(requirements, list) or not requirements:
        raise ValueError("requirements_traceability.requirements must contain the confirmed requirements.")
    if not isinstance(deliverables_for_trace, list) or not deliverables_for_trace:
        raise ValueError("Initiation Package requires at least one deliverable.")
    for index, requirement in enumerate(requirements):
        if not isinstance(requirement, dict) or not _nonempty(requirement.get("requirement")):
            raise ValueError(f"requirements_traceability.requirements[{index}] must include requirement text.")
        covered_by = requirement.get("covered_by")
        if not isinstance(covered_by, list) or not covered_by:
            raise ValueError(f"Requirement {index + 1} is not mapped to a deliverable.")
        if any(str(item) not in {str(value) for value in deliverables_for_trace} for item in covered_by):
            raise ValueError(f"Requirement {index + 1} references a deliverable that is not in the Initiation Package.")
    scope = package.get("scope")
    if not isinstance(scope, dict):
        raise ValueError("scope must be an object containing business, data and technical scopes.")
    missing_scope = [key for key in SCOPE_TYPES if not isinstance(scope.get(key), dict)]
    if missing_scope:
        raise ValueError("Missing scope components: " + ", ".join(missing_scope))
    minimum_scope_fields = {
        "business": ("objectives", "objective", "business_outcomes"),
        "data": ("sources", "source_resources", "resource_ids"),
        "technical": ("approach", "stack", "tools", "runtime"),
    }
    for dimension, candidates in minimum_scope_fields.items():
        if not any(_nonempty(scope[dimension].get(key)) for key in candidates):
            raise ValueError(f"{dimension} scope is incomplete: provide at least one of {', '.join(candidates)}.")
    if not any(_nonempty(scope["business"].get(key)) for key in ("out_of_scope", "constraints", "success_metrics")):
        raise ValueError("business scope must state out_of_scope, constraints or success_metrics.")
    if not any(_nonempty(scope["data"].get(key)) for key in ("fields", "required_fields", "data_requirements")):
        raise ValueError("data scope is incomplete: specify fields, required_fields or data_requirements.")
    if not any(_nonempty(scope["data"].get(key)) for key in ("time_coverage", "date_range", "coverage_policy", "time_window")):
        raise ValueError("data scope must state time_coverage, date_range, coverage_policy or time_window.")
    for key in ("readiness", "project_plan", "resource_analysis", "team_plan"):
        if not isinstance(package.get(key), dict):
            raise ValueError(f"{key} must be a JSON object.")
    readiness = package["readiness"]
    readiness_status = str(readiness.get("status", "unknown")).lower()
    if readiness_status not in {"ready", "partially_ready"}:
        raise ValueError("Initiation cannot be submitted: readiness must be ready or partially_ready; unknown/blocked is not approval-ready.")
    blockers = readiness.get("blocking_items", [])
    if not isinstance(blockers, list):
        raise ValueError("readiness.blocking_items must be a JSON array.")
    if blockers:
        raise ValueError("Initiation cannot be submitted while readiness has blocking_items.")
    items = readiness.get("items")
    if not isinstance(items, list) or not items:
        raise ValueError("Readiness requires at least one assessed item with verifiable evidence.")
    verified_evidence: list[dict[str, str]] = []
    assessed_dimensions: dict[str, set[str]] = {dimension: set() for dimension in SCOPE_TYPES}
    data_resource_verified = False
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise ValueError(f"readiness.items[{index}] must be an object.")
        dimension = str(item.get("dimension", "")).lower()
        status = str(item.get("status", "unknown")).lower()
        if dimension not in SCOPE_TYPES:
            raise ValueError(f"readiness.items[{index}].dimension must be business, data or technical.")
        if status not in {"ready", "partially_ready", "blocked", "unknown"}:
            raise ValueError(f"readiness.items[{index}].status is invalid.")
        assessed_dimensions[dimension].add(status)
        if status in {"partially_ready", "blocked", "unknown"} and not _nonempty(item.get("resolution_plan")):
            raise ValueError(f"Readiness item '{dimension}' is {status} and must include a resolution_plan.")
        refs = item.get("evidence_refs")
        if status == "ready" and (not isinstance(refs, list) or not refs):
            raise ValueError(f"Readiness item '{dimension}' claims ready but has no verifiable evidence_refs.")
        if refs is not None and not isinstance(refs, list):
            raise ValueError(f"Readiness item '{dimension}' evidence_refs must be an array.")
        for ref in refs or []:
            if not isinstance(ref, dict) or ref.get("type") not in {"resource", "execution_evidence"} or not str(ref.get("id", "")).strip():
                raise ValueError(f"Readiness item '{dimension}' contains an invalid evidence reference.")
            with connect() as conn:
                if ref["type"] == "resource":
                    row = conn.execute("SELECT resource_type,access_status,inspection_status,row_count,schema_json FROM sys_resources WHERE resource_id=?", (ref["id"],)).fetchone()
                    if not row:
                        raise ValueError(f"Readiness evidence resource '{ref['id']}' does not exist in the Resource Registry.")
                    if row["access_status"] != "available" or row["inspection_status"] != "inspected":
                        raise ValueError(f"Readiness evidence resource '{ref['id']}' is not accessible and inspected.")
                    if dimension == "data":
                        if row["resource_type"] != "dataset" or not row["schema_json"] or json.loads(row["schema_json"]) == [] or not row["row_count"]:
                            raise ValueError("Data readiness requires an inspected dataset with a non-empty schema and at least one row.")
                        data_resource_verified = True
                else:
                    row = conn.execute("SELECT status,result_json FROM sys_execution_evidence WHERE evidence_id=?", (ref["id"],)).fetchone()
                    if not row or row["status"] != "succeeded" or not json.loads(row["result_json"] or "{}"): 
                        raise ValueError(f"Readiness execution evidence '{ref['id']}' is missing, empty or not successful.")
            verified_evidence.append({"type": ref["type"], "id": ref["id"]})
    missing_dimensions = [dimension for dimension in SCOPE_TYPES if not assessed_dimensions[dimension]]
    if missing_dimensions:
        raise ValueError("Readiness must assess all three dimensions: " + ", ".join(missing_dimensions) + ".")
    if "ready" in assessed_dimensions["data"] and not data_resource_verified:
        raise ValueError("Data readiness marked ready requires a verified Resource Registry dataset reference; execution text alone is insufficient.")
    if any("blocked" in statuses for statuses in assessed_dimensions.values()):
        raise ValueError("Blocked Readiness items must be resolved before package submission.")
    if readiness_status == "ready" and any(statuses != {"ready"} for statuses in assessed_dimensions.values()):
        raise ValueError("Readiness status cannot be ready while any dimension is partially_ready, blocked or unknown.")
    if readiness_status == "partially_ready" and all(statuses == {"ready"} for statuses in assessed_dimensions.values()):
        raise ValueError("Use readiness status ready when all three dimensions are ready.")
    for key in ("deliverables", "risks", "acceptance_criteria"):
        if not isinstance(package.get(key), list):
            raise ValueError(f"{key} must be a JSON array.")
    return {
        "valid": True,
        "readiness_status": readiness_status,
        "scope_types": list(SCOPE_TYPES),
        "required_sections": list(REQUIRED_SECTIONS),
        "verified_evidence": verified_evidence,
        "blocking_items": [],
    }


def save_initiation_package_draft(proposal_id: str, package: dict[str, Any], created_by: str = "main_agent") -> dict[str, Any]:
    if not isinstance(package, dict):
        raise ValueError("Initiation package must be a JSON object.")
    try:
        validation = validate_initiation_package(package, proposal_id)
    except ValueError as exc:
        validation = {"valid": False, "errors": [str(exc)], "blocking_items": []}
    stamp = now_iso()
    with connect() as conn:
        proposal = conn.execute("SELECT id, project_id, status FROM sys_project_proposals WHERE id=?", (proposal_id,)).fetchone()
        if not proposal:
            raise ValueError("Proposal not found.")
        pending = conn.execute("SELECT 1 FROM sys_project_initiation_packages WHERE proposal_id=? AND status='pending_approval' LIMIT 1", (proposal_id,)).fetchone()
        if pending:
            raise ValueError("The current Initiation Package is pending Product Owner approval and cannot be edited.")
        if proposal["project_id"] or proposal["status"] in {"pending_approval", "approved", "rejected"}:
            raise ValueError("A submitted or formally decided proposal cannot be changed; submit a Project Change Request or await the current decision.")
        current = conn.execute("SELECT * FROM sys_project_initiation_packages WHERE proposal_id=? AND status IN ('draft','ready_for_approval') ORDER BY version DESC LIMIT 1", (proposal_id,)).fetchone()
        if current:
            conn.execute("UPDATE sys_project_initiation_packages SET package_json=?,validation_json=?,status='draft',updated_at=? WHERE id=?",
                         (json.dumps(package, ensure_ascii=False, sort_keys=True), json.dumps(validation, ensure_ascii=False), stamp, current["id"]))
            package_id = current["id"]
        else:
            version = int(conn.execute("SELECT COALESCE(MAX(version),0)+1 FROM sys_project_initiation_packages WHERE proposal_id=?", (proposal_id,)).fetchone()[0])
            package_id = new_id()
            conn.execute("INSERT INTO sys_project_initiation_packages(id,proposal_id,version,status,package_json,validation_json,created_by,created_at,updated_at) VALUES(?,?,?,'draft',?,?,?,?,?)",
                         (package_id, proposal_id, version, json.dumps(package, ensure_ascii=False, sort_keys=True), json.dumps(validation, ensure_ascii=False), created_by, stamp, stamp))
        row = conn.execute("SELECT * FROM sys_project_initiation_packages WHERE id=?", (package_id,)).fetchone()
    return _decode(row)


def validate_and_mark_initiation_package_ready(proposal_id: str) -> dict[str, Any]:
    stamp = now_iso()
    with connect() as conn:
        proposal = conn.execute("SELECT id,project_id,status FROM sys_project_proposals WHERE id=?", (proposal_id,)).fetchone()
        if not proposal:
            raise ValueError("Proposal not found.")
        if proposal["project_id"] or proposal["status"] not in {"discussion", "proposal_draft", "changes_requested"}:
            raise ValueError("Only a discussion, draft or changes-requested Proposal can have its Initiation Package validated.")
        row = conn.execute("SELECT * FROM sys_project_initiation_packages WHERE proposal_id=? ORDER BY version DESC LIMIT 1", (proposal_id,)).fetchone()
        if not row:
            raise ValueError("Save an Initiation Package draft before validating it.")
        if row["status"] not in {"draft", "ready_for_approval"}:
            raise ValueError("Only a Draft or ready Initiation Package can be validated.")
        package = json.loads(row["package_json"])
        validation = validate_initiation_package(package, proposal_id)
        conn.execute("UPDATE sys_project_initiation_packages SET validation_json=?,status='ready_for_approval',updated_at=? WHERE id=?",
                     (json.dumps(validation, ensure_ascii=False), stamp, row["id"]))
        result = conn.execute("SELECT * FROM sys_project_initiation_packages WHERE id=?", (row["id"],)).fetchone()
    return _decode(result)


def create_or_update_initiation_package(proposal_id: str, package: dict[str, Any], created_by: str = "main_agent") -> dict[str, Any]:
    """Backward-compatible name; saving always persists a Draft, never marks it ready."""
    return save_initiation_package_draft(proposal_id, package, created_by)


def get_initiation_package(proposal_id: str, package_id: str | None = None) -> dict[str, Any] | None:
    with connect() as conn:
        if package_id:
            row = conn.execute("SELECT * FROM sys_project_initiation_packages WHERE proposal_id=? AND id=?", (proposal_id, package_id)).fetchone()
        else:
            row = conn.execute("SELECT * FROM sys_project_initiation_packages WHERE proposal_id=? ORDER BY version DESC LIMIT 1", (proposal_id,)).fetchone()
    return _decode(row) if row else None


def submit_initiation_package(proposal_id: str, requested_by: str = "main_agent") -> dict[str, Any]:
    stamp = now_iso()
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        proposal = conn.execute("SELECT * FROM sys_project_proposals WHERE id=?", (proposal_id,)).fetchone()
        if not proposal:
            raise ValueError("Proposal not found.")
        if proposal["project_id"] or proposal["status"] not in {"discussion", "proposal_draft", "changes_requested"}:
            raise ValueError("Only a discussion, draft or changes-requested Proposal can submit an Initiation Package.")
        row = conn.execute("SELECT * FROM sys_project_initiation_packages WHERE proposal_id=? ORDER BY version DESC LIMIT 1", (proposal_id,)).fetchone()
        if not row:
            raise ValueError("Create a complete Project Initiation Package before submitting for approval.")
        if row["status"] != "ready_for_approval":
            raise ValueError("Validate the latest Initiation Package draft and mark it ready before submitting for approval.")
        package = json.loads(row["package_json"])
        validation = validate_initiation_package(package, proposal_id)
        approval_id = new_id()
        request_payload = {"approval_type": "project_initiation", "proposal_id": proposal_id, "initiation_package_id": row["id"], "package_version": row["version"], "validation": validation, "summary": package.get("summary", proposal["title"])}
        conn.execute("INSERT INTO sys_approval_requests(id,subject_type,subject_id,requested_by_type,status,request_payload_json,created_at,updated_at) VALUES(?,'project_proposal',?,?,'pending',?,?,?)",
                     (approval_id, proposal_id, requested_by, json.dumps(request_payload, ensure_ascii=False), stamp, stamp))
        conn.execute("UPDATE sys_project_initiation_packages SET status='pending_approval',approval_request_id=?,submitted_at=?,updated_at=? WHERE id=?", (approval_id, stamp, stamp, row["id"]))
        conn.execute("UPDATE sys_project_proposals SET status='pending_approval',approval_request_id=?,updated_at=? WHERE id=?", (approval_id, stamp, proposal_id))
        result = conn.execute("SELECT * FROM sys_project_initiation_packages WHERE id=?", (row["id"],)).fetchone()
    return _decode(result)


def get_active_project_baseline(project_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM sys_project_baselines WHERE project_id=? AND status='active'", (project_id,)).fetchone()
        if not row:
            return None
        baseline = dict(row)
        baseline["baseline"] = json.loads(baseline.pop("baseline_json"))
        items = conn.execute("SELECT * FROM sys_project_baseline_items WHERE baseline_id=? ORDER BY object_type,object_key", (row["id"],)).fetchall()
        baseline["items"] = []
        for item in items:
            value = dict(item)
            value["snapshot"] = json.loads(value.pop("snapshot_json"))
            baseline["items"].append(value)
    return baseline
