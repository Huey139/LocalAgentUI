from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .services.project_scope_service import (
    approve_scope_version,
    create_scope_version,
    get_scope_version,
    list_scope_versions,
    request_scope_changes,
    submit_scope_version,
)

router = APIRouter(prefix="/api/v1/projects/{project_id}/scopes", tags=["Project Scope"])


class ScopeVersionCreate(BaseModel):
    scope_type: Literal["business", "data", "technical"]
    snapshot: dict[str, Any] = Field(default_factory=dict)
    change_summary: str = ""
    created_by: str = "user"


class ScopeApproval(BaseModel):
    approved_by: str = "user"


@router.post("")
def create_project_scope(project_id: str, payload: ScopeVersionCreate) -> dict[str, Any]:
    try:
        scope = create_scope_version(project_id, payload.scope_type, payload.snapshot, payload.change_summary, payload.created_by)
        return {"success": True, "scope": scope}
    except ValueError as exc:
        message = str(exc)
        raise HTTPException(status_code=404 if message == "Project not found." else 422, detail=message) from exc


@router.get("")
def get_project_scopes(project_id: str, scope_type: Literal["business", "data", "technical"] | None = None) -> dict[str, Any]:
    return {"project_id": project_id, "scopes": list_scope_versions(project_id, scope_type)}


@router.get("/{scope_version_id}")
def get_project_scope(project_id: str, scope_version_id: str) -> dict[str, Any]:
    scope = get_scope_version(scope_version_id)
    if not scope or scope["project_id"] != project_id:
        raise HTTPException(status_code=404, detail="Scope version not found.")
    return {"scope": scope}


@router.post("/{scope_version_id}/submit")
def submit_project_scope(project_id: str, scope_version_id: str) -> dict[str, Any]:
    scope = get_scope_version(scope_version_id)
    if not scope or scope["project_id"] != project_id:
        raise HTTPException(status_code=404, detail="Scope version not found.")
    raise HTTPException(status_code=409, detail="Scope components are not approved independently. Submit a Project Change Request and approve the resulting change package.")


@router.post("/{scope_version_id}/approve")
def approve_project_scope(project_id: str, scope_version_id: str, payload: ScopeApproval) -> dict[str, Any]:
    scope = get_scope_version(scope_version_id)
    if not scope or scope["project_id"] != project_id:
        raise HTTPException(status_code=404, detail="Scope version not found.")
    raise HTTPException(status_code=409, detail="Scope components are approved through the Project Initiation Package or an approved Project Change Request, not individually.")


@router.post("/{scope_version_id}/request-changes")
def return_project_scope_for_changes(project_id: str, scope_version_id: str) -> dict[str, Any]:
    scope = get_scope_version(scope_version_id)
    if not scope or scope["project_id"] != project_id:
        raise HTTPException(status_code=404, detail="Scope version not found.")
    try:
        return {"success": True, "scope": request_scope_changes(scope_version_id)}
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
