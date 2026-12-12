# Structured Logging Architecture

## Overview

LocalAgentUI uses a centralized Python Logging Manager configured before the
FastAPI application is imported. The backend launcher is `python -m backend.run`.
Application logs are UTF-8 JSON Lines (one JSON object per line).

## Launcher controls

Edit the logging section near the top of `START_LOCAL_AGENT.command`:

| Setting | Values | Default |
|---|---|---|
| `LOG_ENABLED` | `true` / `false` | `true` |
| `LOG_MODE` | `FULL`, `NORMAL`, `ERROR_ONLY`, `DISABLED` | `NORMAL` |
| `LOG_LEVEL` | blank or `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` | blank |
| `LOG_ACCESS_ENABLED` | `true` / `false` | `true` |
| `LOG_RUNTIME_ENABLED` | `true` / `false` | `true` |
| `LOG_MAX_SIZE_MB` | 1–500 | `10` |
| `LOG_BACKUP_COUNT` | 1–100 | `10` |

`LOG_MODE` chooses the default threshold: FULL=DEBUG, NORMAL=INFO,
ERROR_ONLY=ERROR. A non-empty valid `LOG_LEVEL` overrides that threshold.
`LOG_ENABLED=false` or `LOG_MODE=DISABLED` disables file handlers. In
DISABLED mode, only CRITICAL Python diagnostics are sent to stderr.

Settings are read when Backend starts. Stop and restart LocalAgentUI for
launcher changes to take effect. If the Backend is already running, the
launcher does not silently restart it.

## Files

Default directory: `.local-agent-run/logs/`

- `app.jsonl`: application, orchestration, and Uvicorn error events.
- `error.jsonl`: ERROR and CRITICAL records (also retained in app.jsonl).
- `model_runtime.jsonl`: records from `local_agent.runtime`.
- `access.jsonl`: completed HTTP request records with correlation identifiers.
- `backend-startup.stderr.log`: raw stderr diagnostics from backend startup;
  this is separate from the structured log channels.
- `frontend.log`: Vite frontend output.

Each JSONL channel uses size-based rotation. The configured backup count is
applied independently to each channel. The launcher can set
`LOCAL_AGENT_LOG_DIR` to override the default log directory.

## JSON event fields

Standard fields include `timestamp` (UTC), `level`, `logger`, `module`,
`event`, `message`, and `process_id`. When available, records also include
`request_id`, `correlation_id`, `chat_id`, `project_id`, `task_id`,
`agent_id`, and `execution_id`. HTTP access events include method, path,
status code, and elapsed milliseconds.

Correlation IDs are generated per HTTP request unless a valid
`X-Correlation-ID` is supplied. Chat turns use their durable request ID as
the execution correlation ID. Specialist dispatches override the agent/task
context while inheriting the parent Chat correlation.

## Performance and safety

File handlers are synchronous rotating handlers in this release. This avoids
introducing a background queue lifecycle before performance measurements
justify it. Keep routine logging at NORMAL; use FULL temporarily for
diagnostics. Credential-like values are redacted from messages and exception
text. Complete prompts, message bodies, and model reasoning are not logged by
this logging layer.

DISABLED means no structured file channels. CRITICAL diagnostics remain on
stderr and are captured in `backend-startup.stderr.log` by the launcher.


## Diagnostic transport payload capture (V2.11.1.9)

`LOG_PAYLOAD_ENABLED=true` enables `payload.jsonl`. It captures the validated frontend Chat request and response, outbound SSE events, the exact native Ollama `/api/chat` request JSON, raw Ollama response chunks, and the normalized model response. Events carry the active request/chat/execution correlation fields where available.

Payload capture is disabled by default because it can contain private user prompts, conversation history, tool schemas, and tool results. The diagnostic launcher enables it explicitly. Credential-like values are redacted and each payload is capped by `LOG_PAYLOAD_MAX_BYTES` (default 524288; allowed range 16384–2097152 bytes). Oversized payloads are marked with `_truncated`, `original_bytes`, and a preview. Disable it after collecting the diagnostic trace.
