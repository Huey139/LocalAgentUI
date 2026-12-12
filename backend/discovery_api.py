from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .services.discovery_service import (
    get_discovery, list_discoveries_for_chat, update_discovery,
    validate_discovery_ready_for_initiation, mark_discovery_ready_for_initiation,
    get_conversation_workflow,
)
from .services.project_initiation_controller import get_workflow as get_discovery_workflow, get_next_action as get_discovery_next_action

router = APIRouter(prefix="/api", tags=["Project Discovery"])


class DiscoveryUpdatePayload(BaseModel):
    updates: dict[str, Any] = Field(default_factory=dict)


@router.get("/chats/{chat_id}/discoveries")
def get_chat_discoveries(chat_id: str):
    return {"discoveries": list_discoveries_for_chat(chat_id)}



@router.get("/chats/{chat_id}/workflow")
def get_chat_workflow(chat_id: str):
    return get_conversation_workflow(chat_id) or {
        "chat_id": chat_id, "intent": "general_conversation", "workflow_state": "general",
        "discovery_id": None, "context": {},
    }


@router.get("/discoveries/{discovery_id}")
def read_discovery(discovery_id: str):
    item = get_discovery(discovery_id)
    if not item:
        raise HTTPException(404, "Discovery not found.")
    return item


@router.get("/discoveries/{discovery_id}/workflow")
def read_discovery_workflow(discovery_id: str):
    item = get_discovery(discovery_id)
    if not item:
        raise HTTPException(404, "Discovery not found.")
    workflow = get_discovery_workflow(discovery_id)
    if workflow is None:
        raise HTTPException(404, "Discovery workflow not found.")
    return workflow


@router.patch("/discoveries/{discovery_id}")
def patch_discovery(discovery_id: str, payload: DiscoveryUpdatePayload):
    try:
        return update_discovery(discovery_id, payload.updates)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/discoveries/{discovery_id}/validate-initiation")
def validate_discovery(discovery_id: str):
    try:
        return validate_discovery_ready_for_initiation(discovery_id)
    except ValueError as exc:
        raise HTTPException(404 if str(exc) == "Discovery not found." else 409, str(exc)) from exc


@router.post("/discoveries/{discovery_id}/mark-ready")
def mark_discovery_ready(discovery_id: str):
    try:
        return mark_discovery_ready_for_initiation(discovery_id)
    except ValueError as exc:
        raise HTTPException(404 if str(exc) == "Discovery not found." else 409, str(exc)) from exc


@router.get("/discoveries/{discovery_id}/next-action")
def read_discovery_next_action(discovery_id: str):
    item = get_discovery(discovery_id)
    if not item:
        raise HTTPException(404, "Discovery not found.")
    return get_discovery_next_action(discovery_id)
