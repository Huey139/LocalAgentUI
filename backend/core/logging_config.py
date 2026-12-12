"""Centralized JSONL logging configuration for LocalAgentUI.

The launcher supplies environment variables. This module owns all Python
logger levels, handlers, routing, redaction, rotation, and shutdown flushing.
"""
from __future__ import annotations

import atexit
import json
import logging
import os
import re
import sys
import traceback
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Mapping

from .logging_context import get_log_context

_CONFIGURED = False
_OWNED_LOGGERS = ("", "local_agent", "local_agent.runtime", "local_agent.access",
                  "uvicorn", "uvicorn.error", "uvicorn.access", "local_agent.payload")

_SECRET_PATTERNS = (
    re.compile(r"(?i)([\"']?\b(?:api[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret|password|passwd|secret)\b[\"']?\s*[:=]\s*[\"']?)([^\"'\s,;}]+)"),
    re.compile(r"(?i)(\bBearer\s+)[A-Za-z0-9._~+/=-]+"),
    re.compile(r"\bsk-[A-Za-z0-9]{12,}\b"),
)
_SAFE_EXTRA_FIELDS = {
    "http_method", "http_path", "status_code", "duration_ms",
    "model", "phase", "attempt", "target_num_ctx", "actual_num_ctx",
    "loaded", "keep_alive", "reason", "agent_role", "execution_scope",
    "tool_name", "task_status", "direction", "transport", "payload_bytes", "payload_truncated",
}
_CONTEXT_FIELDS = (
    "request_id", "correlation_id", "chat_id", "project_id",
    "task_id", "agent_id", "execution_id",
)


def redact_text(value: str) -> str:
    """Redact common credential patterns from messages and exception text."""
    text = str(value)
    for pattern in _SECRET_PATTERNS:
        if pattern.pattern.startswith("(?i)(\\bBearer"):
            text = pattern.sub(r"\1[REDACTED]", text)
        elif r"sk-" in pattern.pattern:
            text = pattern.sub("[REDACTED]", text)
        else:
            text = pattern.sub(r"\1[REDACTED]", text)
    return text


class _MinimumLevelFilter(logging.Filter):
    def __init__(self, minimum: int) -> None:
        super().__init__()
        self.minimum = minimum

    def filter(self, record: logging.LogRecord) -> bool:
        return record.levelno >= self.minimum


class _RuntimeDisabledFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return not record.name.startswith("local_agent.runtime")


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        message = redact_text(record.getMessage())
        context = get_log_context()
        event = getattr(record, "event", None)
        if not event:
            event = "model_runtime" if "[MODEL_RUNTIME]" in message else "log_record"

        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "module": record.module,
            "event": str(event),
            "message": message,
            "process_id": record.process,
        }
        for key in _CONTEXT_FIELDS:
            value = context.get(key)
            if value is None:
                value = getattr(record, key, None)
            if value is not None:
                payload[key] = str(value)[:256]

        for key in _SAFE_EXTRA_FIELDS:
            value = getattr(record, key, None)
            if value is not None:
                if isinstance(value, (str, int, float, bool)):
                    payload[key] = redact_text(str(value)) if isinstance(value, str) else value

        raw_payload = getattr(record, "payload_json", None)
        if raw_payload is not None:
            safe_payload_text = redact_text(str(raw_payload))
            try:
                payload["payload"] = json.loads(safe_payload_text)
            except (TypeError, ValueError):
                payload["payload"] = safe_payload_text

        if record.exc_info:
            payload["exception"] = redact_text("".join(traceback.format_exception(*record.exc_info)))
        elif record.exc_text:
            payload["exception"] = redact_text(record.exc_text)

        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)


def log_payload(event: str, payload_data: Any, **fields: Any) -> None:
    """Write an opt-in, redacted JSON payload trace to payload.jsonl.

    Payload capture is disabled by default because prompts and transport bodies can
    contain private user data. Oversized payloads are explicitly marked/truncated.
    """
    payload_logger = logging.getLogger("local_agent.payload")
    if payload_logger.disabled or not payload_logger.isEnabledFor(logging.INFO):
        return
    try:
        serialized = json.dumps(payload_data, ensure_ascii=False, default=str, separators=(",", ":"))
    except Exception as exc:
        serialized = json.dumps({"serialization_error": type(exc).__name__, "preview": str(payload_data)[:2000]}, ensure_ascii=False)
    settings_limit = 524288
    try:
        settings_limit = max(16384, min(2097152, int(os.getenv("LOG_PAYLOAD_MAX_BYTES", "524288"))))
    except (TypeError, ValueError):
        pass
    raw_size = len(serialized.encode("utf-8"))
    truncated = raw_size > settings_limit
    if truncated:
        preview = serialized[: max(4096, settings_limit // 2)]
        serialized = json.dumps({"_truncated": True, "original_bytes": raw_size, "preview": preview}, ensure_ascii=False)
    extra = {"event": event, "payload_json": serialized, "payload_bytes": raw_size,
             "payload_truncated": truncated}
    for key in ("direction", "transport", "http_method", "http_path", "status_code"):
        if key in fields:
            extra[key] = fields[key]
    payload_logger.info("Transport payload captured", extra=extra)


def _truthy(value: str | None, default: bool = True) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _read_settings(env: Mapping[str, str]) -> dict[str, Any]:
    enabled = _truthy(env.get("LOG_ENABLED"), True)
    mode = (env.get("LOG_MODE") or "NORMAL").strip().upper()
    if mode not in {"FULL", "NORMAL", "ERROR_ONLY", "DISABLED"}:
        mode = "NORMAL"
    disabled = not enabled or mode == "DISABLED"

    mode_levels = {"FULL": logging.DEBUG, "NORMAL": logging.INFO,
                   "ERROR_ONLY": logging.ERROR, "DISABLED": logging.CRITICAL}
    level_name = (env.get("LOG_LEVEL") or "").strip().upper()
    if level_name:
        level = getattr(logging, level_name, None)
        if not isinstance(level, int):
            level = mode_levels[mode]
    else:
        level = mode_levels[mode]

    try:
        max_mb = max(1, min(500, int(env.get("LOG_MAX_SIZE_MB", "10"))))
    except (TypeError, ValueError):
        max_mb = 10
    try:
        backups = max(1, min(100, int(env.get("LOG_BACKUP_COUNT", "10"))))
    except (TypeError, ValueError):
        backups = 10

    run_dir = Path(env.get("LOCAL_AGENT_RUN_DIR") or (Path(__file__).resolve().parents[2] / ".local-agent-run")).expanduser()
    log_dir = Path(env.get("LOCAL_AGENT_LOG_DIR") or (run_dir / "logs")).expanduser()
    try:
        payload_max_bytes = max(16_384, min(2_097_152, int(env.get("LOG_PAYLOAD_MAX_BYTES", "524288"))))
    except (TypeError, ValueError):
        payload_max_bytes = 524_288
    return {
        "enabled": enabled and not disabled,
        "mode": "DISABLED" if disabled else mode,
        "level": level,
        "level_name": logging.getLevelName(level),
        "access_enabled": _truthy(env.get("LOG_ACCESS_ENABLED"), True) and not disabled,
        "runtime_enabled": _truthy(env.get("LOG_RUNTIME_ENABLED"), True) and not disabled,
        "payload_enabled": _truthy(env.get("LOG_PAYLOAD_ENABLED"), False) and not disabled,
        "payload_max_bytes": payload_max_bytes,
        "max_bytes": max_mb * 1024 * 1024,
        "backup_count": backups,
        "log_dir": log_dir,
    }


def _close_handlers(logger: logging.Logger) -> None:
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        try:
            handler.flush()
            handler.close()
        except Exception:
            pass


def shutdown_logging() -> None:
    """Flush and close handlers owned by LocalAgentUI."""
    for name in _OWNED_LOGGERS:
        _close_handlers(logging.getLogger(name))


def configure_logging(*, env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Configure JSONL handlers once per process; safe to call again."""
    global _CONFIGURED
    source = os.environ if env is None else env
    settings = _read_settings(source)

    for name in _OWNED_LOGGERS:
        _close_handlers(logging.getLogger(name))

    root_logger = logging.getLogger()
    root_logger.disabled = False
    root_logger.setLevel(settings["level"])

    formatter = _JsonFormatter()
    if settings["enabled"]:
        try:
            settings["log_dir"].mkdir(parents=True, exist_ok=True)
            app_handler = RotatingFileHandler(
                settings["log_dir"] / "app.jsonl",
                maxBytes=settings["max_bytes"],
                backupCount=settings["backup_count"],
                encoding="utf-8",
            )
            app_handler.setLevel(settings["level"])
            app_handler.setFormatter(formatter)
            if not settings["runtime_enabled"]:
                app_handler.addFilter(_RuntimeDisabledFilter())
            root_logger.addHandler(app_handler)

            error_handler = RotatingFileHandler(
                settings["log_dir"] / "error.jsonl",
                maxBytes=settings["max_bytes"],
                backupCount=settings["backup_count"],
                encoding="utf-8",
            )
            error_handler.setLevel(logging.ERROR)
            error_handler.addFilter(_MinimumLevelFilter(logging.ERROR))
            error_handler.setFormatter(formatter)
            root_logger.addHandler(error_handler)

            if settings["runtime_enabled"]:
                runtime_handler = RotatingFileHandler(
                    settings["log_dir"] / "model_runtime.jsonl",
                    maxBytes=settings["max_bytes"],
                    backupCount=settings["backup_count"],
                    encoding="utf-8",
                )
                runtime_handler.setLevel(settings["level"])
                runtime_handler.setFormatter(formatter)
                logging.getLogger("local_agent.runtime").addHandler(runtime_handler)

            payload_logger = logging.getLogger("local_agent.payload")
            if settings["payload_enabled"]:
                payload_handler = RotatingFileHandler(
                    settings["log_dir"] / "payload.jsonl",
                    maxBytes=settings["max_bytes"],
                    backupCount=settings["backup_count"],
                    encoding="utf-8",
                )
                payload_handler.setLevel(logging.INFO)
                payload_handler.setFormatter(formatter)
                payload_logger.addHandler(payload_handler)
            payload_logger.propagate = False
            payload_logger.disabled = not settings["payload_enabled"]
            payload_logger.setLevel(logging.INFO)

            access_logger = logging.getLogger("local_agent.access")
            if settings["access_enabled"]:
                access_handler = RotatingFileHandler(
                    settings["log_dir"] / "access.jsonl",
                    maxBytes=settings["max_bytes"],
                    backupCount=settings["backup_count"],
                    encoding="utf-8",
                )
                access_handler.setLevel(logging.INFO)
                access_handler.setFormatter(formatter)
                access_logger.addHandler(access_handler)
            access_logger.propagate = False
            access_logger.setLevel(settings["level"])
        except OSError as exc:
            # Logging setup must not prevent the application from starting.
            _close_handlers(root_logger)
            emergency = logging.StreamHandler(sys.stderr)
            emergency.setLevel(logging.ERROR)
            emergency.setFormatter(formatter)
            root_logger.addHandler(emergency)
            root_logger.setLevel(logging.ERROR)
            print(f"[LocalAgent] Logging initialization failed: {redact_text(str(exc))}", file=sys.stderr)
            settings["enabled"] = False
            settings["initialization_error"] = str(exc)

    else:
        # DISABLED means no application log files. Keep only CRITICAL on stderr
        # so fatal startup/runtime failures remain diagnosable.
        emergency = logging.StreamHandler(sys.stderr)
        emergency.setLevel(logging.CRITICAL)
        emergency.addFilter(_MinimumLevelFilter(logging.CRITICAL))
        emergency.setFormatter(formatter)
        root_logger.addHandler(emergency)

    app_logger = logging.getLogger("local_agent")
    app_logger.disabled = False
    app_logger.setLevel(logging.NOTSET)
    app_logger.propagate = True

    runtime_logger = logging.getLogger("local_agent.runtime")
    runtime_logger.disabled = False
    runtime_logger.setLevel(logging.NOTSET)
    runtime_logger.propagate = True

    payload_logger = logging.getLogger("local_agent.payload")
    payload_logger.disabled = not settings["payload_enabled"]
    payload_logger.propagate = False
    payload_logger.setLevel(logging.INFO)

    access_logger = logging.getLogger("local_agent.access")
    access_logger.disabled = not settings["access_enabled"]
    access_logger.propagate = False

    uvicorn_error = logging.getLogger("uvicorn.error")
    uvicorn_error.disabled = False
    uvicorn_error.setLevel(settings["level"])
    uvicorn_error.propagate = True

    uvicorn_access = logging.getLogger("uvicorn.access")
    uvicorn_access.disabled = True  # Access events are emitted by our ASGI middleware.
    uvicorn_access.propagate = False

    if not _CONFIGURED:
        atexit.register(shutdown_logging)
        _CONFIGURED = True
    return settings
