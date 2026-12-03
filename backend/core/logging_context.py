"""Context propagation helpers for structured application logs."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar, Token
from typing import Any, Iterator

_ALLOWED_CONTEXT_KEYS = {
    "request_id", "correlation_id", "chat_id", "project_id",
    "task_id", "agent_id", "execution_id",
}
_log_context: ContextVar[dict[str, Any]] = ContextVar("local_agent_log_context", default={})


def get_log_context() -> dict[str, Any]:
    """Return a copy of the current execution context."""
    return dict(_log_context.get())


def bind_log_context(**values: Any) -> Token:
    """Bind non-empty, approved context values and return a reset token."""
    current = dict(_log_context.get())
    for key, value in values.items():
        if key in _ALLOWED_CONTEXT_KEYS and value is not None and value != "":
            current[key] = str(value)[:256]
    return _log_context.set(current)


def reset_log_context(token: Token) -> None:
    """Restore the context that was active before bind_log_context."""
    _log_context.reset(token)


@contextmanager
def log_context(**values: Any) -> Iterator[None]:
    """Temporarily add execution identifiers to all logs in this context."""
    token = bind_log_context(**values)
    try:
        yield
    finally:
        reset_log_context(token)
