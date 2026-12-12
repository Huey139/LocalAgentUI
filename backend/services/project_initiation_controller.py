"""Deterministic, persistent controller for the pre-authorization Discovery workflow.

The LLM supplies analysis; this controller owns workflow state, stage transitions,
checkpointing and idempotent event recording. It never authorizes a Project.
"""
from __future__ import annotations

import json
from typing import Any

from ..database import connect, new_id, now_iso

STAGES = (
    "request_understanding",
    "business_context_analysis",
    "resource_discovery",
    "resource_assessment",
    "requirement_analysis",
    "feasibility_assessment",
    "planning_team_recommendation",
    "discovery_validation",
    "proposal_preparation",
)


def _loads(value: Any, default: Any) -> Any:
    try:
        return json.loads(value or "")
    except (TypeError, json.JSONDecodeError):
        return default


def ensure_workflow(discovery_id: str) -> dict[str, Any]:
    """Create the workflow and its ordered stage rows exactly once."""
    stamp = now_iso()
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM sys_discovery_workflow_runs WHERE discovery_id=?", (discovery_id,)
        ).fetchone()
        if row is None:
            workflow_id = new_id()
            conn.execute(
                "INSERT INTO sys_discovery_workflow_runs(workflow_id,discovery_id,created_at,updated_at) VALUES(?,?,?,?)",
                (workflow_id, discovery_id, stamp, stamp),
            )
            for order, stage in enumerate(STAGES, 1):
                conn.execute(
                    "INSERT INTO sys_discovery_workflow_stages(id,workflow_id,stage_key,stage_order,updated_at) VALUES(?,?,?,?,?)",
                    (new_id(), workflow_id, stage, order, stamp),
                )
            _event(conn, workflow_id, "request_understanding", "workflow_created", {"stages": list(STAGES)})
            row = conn.execute(
                "SELECT * FROM sys_discovery_workflow_runs WHERE workflow_id=?", (workflow_id,)
            ).fetchone()
    return _decode_run(row)


def _event(conn: Any, workflow_id: str, stage_key: str, event_type: str,
           details: dict[str, Any] | None = None, actor_type: str = "system") -> None:
    conn.execute(
        "INSERT INTO sys_discovery_workflow_events(id,workflow_id,stage_key,event_type,actor_type,details_json,created_at) VALUES(?,?,?,?,?,?,?)",
        (new_id(), workflow_id, stage_key, event_type, actor_type,
         json.dumps(details or {}, ensure_ascii=False, default=str), now_iso()),
    )


def _decode_run(row: Any) -> dict[str, Any]:
    result = dict(row)
    result["state"] = _loads(result.pop("state_json", "{}"), {})
    with connect() as conn:
        stages = conn.execute(
            "SELECT * FROM sys_discovery_workflow_stages WHERE workflow_id=? ORDER BY stage_order",
            (result["workflow_id"],),
        ).fetchall()
    result["stages"] = []
    for stage in stages:
        item = dict(stage)
        item["input"] = _loads(item.pop("input_json"), {})
        item["output"] = _loads(item.pop("output_json"), {})
        result["stages"].append(item)
    return result


def get_workflow(discovery_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM sys_discovery_workflow_runs WHERE discovery_id=?", (discovery_id,)
        ).fetchone()
    return _decode_run(row) if row else None


def set_stage_status(discovery_id: str, stage_key: str, status: str, *,
                     input_data: dict[str, Any] | None = None,
                     output_data: dict[str, Any] | None = None,
                     error: str = "", actor_type: str = "system") -> dict[str, Any]:
    """Persist a stage checkpoint; repeated completion is idempotent."""
    if stage_key not in STAGES:
        raise ValueError(f"Unknown Discovery workflow stage: {stage_key}")
    if status not in {"ready", "running", "completed", "blocked", "failed", "skipped"}:
        raise ValueError(f"Invalid stage status: {status}")
    ensure_workflow(discovery_id)
    stamp = now_iso()
    with connect() as conn:
        run = conn.execute(
            "SELECT * FROM sys_discovery_workflow_runs WHERE discovery_id=?", (discovery_id,)
        ).fetchone()
        stage = conn.execute(
            "SELECT * FROM sys_discovery_workflow_stages WHERE workflow_id=? AND stage_key=?",
            (run["workflow_id"], stage_key),
        ).fetchone()
        if stage["status"] == "completed":
            return _decode_run(run)
        attempts = int(stage["attempt_count"] or 0) + (1 if status == "running" else 0)
        started_at = stage["started_at"] or (stamp if status == "running" else None)
        completed_at = stamp if status in {"completed", "skipped"} else None
        conn.execute(
            "UPDATE sys_discovery_workflow_stages SET status=?,input_json=COALESCE(?,input_json),output_json=COALESCE(?,output_json),attempt_count=?,error_message=?,started_at=?,completed_at=?,updated_at=? WHERE id=?",
            (status,
             json.dumps(input_data, ensure_ascii=False, default=str) if input_data is not None else None,
             json.dumps(output_data, ensure_ascii=False, default=str) if output_data is not None else None,
             attempts, error, started_at, completed_at, stamp, stage["id"]),
        )
        # Current stage is the earliest non-completed/non-skipped stage.
        pending = conn.execute(
            "SELECT stage_key,status FROM sys_discovery_workflow_stages WHERE workflow_id=? AND status NOT IN ('completed','skipped') ORDER BY stage_order LIMIT 1",
            (run["workflow_id"],),
        ).fetchone()
        current_stage = pending["stage_key"] if pending else STAGES[-1]
        run_status = "active"
        if status == "blocked":
            run_status = "waiting_user"
        elif status == "failed":
            run_status = "failed"
        elif pending is None:
            run_status = "completed"
        conn.execute(
            "UPDATE sys_discovery_workflow_runs SET current_stage=?,status=?,last_error=?,updated_at=?,completed_at=? WHERE workflow_id=?",
            (current_stage, run_status, error, stamp, stamp if run_status == "completed" else None, run["workflow_id"]),
        )
        _event(conn, run["workflow_id"], stage_key, f"stage_{status}",
               {"error": error, "output_keys": sorted((output_data or {}).keys())}, actor_type)
        updated = conn.execute(
            "SELECT * FROM sys_discovery_workflow_runs WHERE workflow_id=?", (run["workflow_id"],)
        ).fetchone()
    return _decode_run(updated)



_STAGE_ACTIONS = {
    "request_understanding": ("main_agent", "analyse_user_request"),
    "business_context_analysis": ("main_agent", "analyse_business_context"),
    "resource_discovery": ("backend", "discover_candidate_resources"),
    "resource_assessment": ("backend", "assess_selected_resources"),
    "requirement_analysis": ("main_agent", "derive_requirements_from_evidence"),
    "feasibility_assessment": ("main_agent", "assess_feasibility_and_gaps"),
    "planning_team_recommendation": ("main_agent", "prepare_plan_and_team_recommendation"),
    "discovery_validation": ("backend", "validate_discovery_readiness"),
    "proposal_preparation": ("main_agent_and_backend", "prepare_proposal_draft"),
}

def get_next_action(discovery_id: str) -> dict[str, Any]:
    """Return the deterministic next action contract for the current workflow state."""
    workflow = get_workflow(discovery_id)
    if workflow is None:
        workflow = ensure_workflow(discovery_id)
    if workflow.get("status") in {"completed", "cancelled"}:
        return {"workflow_id": workflow["workflow_id"], "status": workflow["status"],
                "current_stage": workflow.get("current_stage"), "action": "none",
                "actor": "none", "reason": "workflow_terminal"}
    stage_key = str(workflow.get("current_stage") or STAGES[0])
    stage = next((item for item in workflow.get("stages", []) if item.get("stage_key") == stage_key), None)
    if stage and stage.get("status") == "blocked":
        return {"workflow_id": workflow["workflow_id"], "status": "waiting_user",
                "current_stage": stage_key, "action": "request_blocker_resolution",
                "actor": "main_agent", "reason": stage.get("error_message") or "stage_blocked"}
    actor, action = _STAGE_ACTIONS.get(stage_key, ("backend", "inspect_workflow"))
    return {"workflow_id": workflow["workflow_id"], "discovery_id": discovery_id,
            "status": workflow.get("status"), "current_stage": stage_key,
            "stage_status": stage.get("status") if stage else "pending",
            "actor": actor, "action": action,
            "completed_stages": [item["stage_key"] for item in workflow.get("stages", [])
                                 if item.get("status") in {"completed", "skipped"}],
            "governance": {"may_create_proposal": stage_key == "proposal_preparation",
                           "may_authorize_project": False, "may_dispatch_specialists": False}}

def infer_and_sync_discovery_progress(discovery: dict[str, Any]) -> dict[str, Any]:
    """Synchronize deterministic evidence already persisted on the Discovery.

    This does not infer user consent, readiness, or Proposal authorization.
    """
    did = str(discovery.get("discovery_id") or "").strip()
    if not did:
        raise ValueError("Discovery ID is required.")
    ensure_workflow(did)
    completed: list[str] = ["request_understanding"]
    if discovery.get("business_objective"):
        completed.append("business_context_analysis")
    selected = [x for x in (discovery.get("data_sources") or [])
                if isinstance(x, dict) and x.get("selection_status") == "selected"]
    if selected:
        completed.append("resource_discovery")
    assessed_ids = {str(x.get("resource_id")) for x in (discovery.get("assessments") or []) if isinstance(x, dict)}
    if selected and any(str(x.get("resource_id")) in assessed_ids for x in selected):
        completed.append("resource_assessment")
    if discovery.get("requirements") and discovery.get("expected_outputs"):
        completed.append("requirement_analysis")
    if discovery.get("feasibility"):
        completed.append("feasibility_assessment")
    if discovery.get("planning") and discovery.get("team_recommendation"):
        completed.append("planning_team_recommendation")
    # The baseline is only marked complete when backend validation explicitly
    # records readiness; this function never grants that state.
    if discovery.get("status") in {"ready_for_initiation", "converted_to_proposal"}:
        completed.append("discovery_validation")
    if discovery.get("linked_proposal_id") or discovery.get("status") == "converted_to_proposal":
        completed.append("proposal_preparation")
    for stage in completed:
        set_stage_status(did, stage, "completed", output_data={"evidence": "persisted_discovery_record"})
    return get_workflow(did) or {}


def record_stage_failure(discovery_id: str, stage_key: str, error: str) -> dict[str, Any]:
    return set_stage_status(discovery_id, stage_key, "failed", error=str(error)[:2000])
