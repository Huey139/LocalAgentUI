"""ASGI request context and structured HTTP access logging."""
from __future__ import annotations

import logging
import re
import time
import uuid
from typing import Any, Awaitable, Callable

from .logging_context import bind_log_context, reset_log_context

access_logger = logging.getLogger("local_agent.access")
error_logger = logging.getLogger("local_agent")

_SAFE_ID = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_CHAT_PATH = re.compile(r"^/api/chats/([^/]+)")
_PROJECT_TASK_PATH = re.compile(r"^/api/(?:v1/)?projects/([^/]+)/tasks/([^/]+)")
_PROJECT_PATH = re.compile(r"^/api/(?:v1/)?projects/([^/]+)")


class RequestContextMiddleware:
    """Propagate request/chat/project identifiers and log completed HTTP requests."""

    def __init__(self, app: Callable[..., Awaitable[Any]]) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Callable[..., Awaitable[Any]], send: Callable[..., Awaitable[Any]]) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        headers = {key.decode("latin1").lower(): value.decode("latin1") for key, value in scope.get("headers", [])}
        supplied_correlation = headers.get("x-correlation-id", "")
        supplied_request = headers.get("x-request-id", "")
        correlation_id = supplied_correlation if _SAFE_ID.fullmatch(supplied_correlation) else uuid.uuid4().hex
        request_id = supplied_request if _SAFE_ID.fullmatch(supplied_request) else uuid.uuid4().hex
        path = str(scope.get("path") or "/")
        chat_match = _CHAT_PATH.match(path)
        project_task_match = _PROJECT_TASK_PATH.match(path)
        project_match = _PROJECT_PATH.match(path)
        query = scope.get("query_string", b"").decode("latin1")
        project_id = headers.get("x-project-id")
        task_id = project_task_match.group(2) if project_task_match else None
        if not project_id and project_task_match:
            project_id = project_task_match.group(1)
        if not project_id and project_match:
            project_id = project_match.group(1)
        if not project_id:
            for pair in query.split("&"):
                if pair.startswith("project_id="):
                    project_id = pair.split("=", 1)[1][:128]
                    break

        token = bind_log_context(
            request_id=request_id,
            correlation_id=correlation_id,
            chat_id=chat_match.group(1) if chat_match else None,
            project_id=project_id,
            task_id=task_id,
        )
        started = time.perf_counter()
        status_code = 500

        async def send_with_headers(message: dict[str, Any]) -> None:
            nonlocal status_code
            if message.get("type") == "http.response.start":
                status_code = int(message.get("status", 200))
                response_headers = list(message.get("headers", []))
                response_headers.extend([
                    (b"x-request-id", request_id.encode("ascii")),
                    (b"x-correlation-id", correlation_id.encode("ascii")),
                ])
                message = {**message, "headers": response_headers}
            await send(message)

        try:
            await self.app(scope, receive, send_with_headers)
        except Exception:
            error_logger.exception(
                "HTTP request failed",
                extra={"event": "http_request_failed", "http_method": scope.get("method", ""),
                       "http_path": path, "status_code": 500},
            )
            raise
        finally:
            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            access_logger.info(
                "HTTP request completed",
                extra={"event": "http_request", "http_method": scope.get("method", ""),
                       "http_path": path, "status_code": status_code,
                       "duration_ms": duration_ms},
            )
            reset_log_context(token)
