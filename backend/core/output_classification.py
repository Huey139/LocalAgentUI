"""Deterministic classification of Main Agent model-turn outputs.

This classifies protocol outcomes, not the semantic meaning of arbitrary prose.
Only backend-validated final responses are eligible for user delivery.
"""
from __future__ import annotations

from typing import Any


ACTION = "action"
RESPONSE = "response"
INCOMPLETE = "incomplete"
EMPTY = "empty"


def classify_main_agent_output(message: dict[str, Any], finish_reason: str | None) -> str:
    """Classify a model turn by its structured protocol result."""
    if str(finish_reason or "").lower() in {"length", "max_tokens", "token_limit"}:
        return INCOMPLETE
    calls = message.get("tool_calls")
    if isinstance(calls, list) and calls:
        return ACTION
    content = message.get("content")
    if not isinstance(content, str) or not content.strip():
        return EMPTY
    return RESPONSE


def is_user_deliverable(classification: str) -> bool:
    return classification == RESPONSE
