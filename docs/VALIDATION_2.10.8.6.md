# V2.10.8.6 Validation — Chat Team Formation Dispatch

## Why this patch exists

The V2.10.8.5 source contains a pre-LLM Team Formation route, but the user's live Chat continued to return the old generic model-generated role list. The most likely explanation is that the backend process had not reloaded the updated Python source after files were replaced.

## What changed

- `START_LOCAL_AGENT.command` compares the live `/api/status` version with the on-disk `VERSION`.
- If port 8000 is served by this exact LocalAgentUI checkout and the running version is stale, the launcher restarts only that backend process.
- If port 8000 belongs to another process or checkout, the launcher refuses to terminate it.
- `/api/status` now reports `team_formation_dispatch=service_v1`.
- Team Formation routing emits structured log events for intent interception, service start, completion, and failure.
- The Chat result includes the persisted Team Plan ID.

## Verification

1. Replace the application source with this release while preserving the existing `.env`, `data`, `workspaces`, and `.local-agent-run` directories.
2. Run `START_LOCAL_AGENT.command`. If an older backend from this same checkout is running, the launcher should report a version mismatch and restart it.
3. Open `http://127.0.0.1:8000/api/status`. Confirm:
   - `version` is `2.10.8.6`
   - `team_formation_dispatch` is `service_v1`
4. Open the intended Project Chat and send `安排一下team`.
5. The response must contain `Project Team Plan Generated` and a real `Team Plan ID`.
6. Confirm the Team page shows the persisted draft Team Plan. Team Members must remain unchanged until the plan is approved and formal team formation is explicitly executed.
7. Check `.local-agent-run/logs/` for:
   - `project_team_formation_intent`
   - `project_team_formation_started`
   - `project_team_formation_completed` or `project_team_formation_failed`

## Test results in the build environment

- Team Formation + Project Workspace + Chat streaming + Project Detail + Ollama runtime focused tests: 24 passed.
- Full backend suite: 203 passed, 5 failed, 4 subtests passed. The 5 failures are the existing Conversation Continuity mock-contract failures (unexpected `event_callback` argument and `_FakeResponse.content` missing).
- Python compile checks passed.
- `bash -n START_LOCAL_AGENT.command` passed.

## Scope

No database migration. Team Plan remains a draft planning artifact; no Team Members are created and no tasks are dispatched by this action.
