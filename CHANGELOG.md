## 2.10.8.2 - Deduplicate Persisted Streaming Assistant Messages

### Fixed
- Final Main Agent responses now update the durable partial Assistant message created by SSE checkpoints instead of appending a second Assistant message.
- Refresh the latest persisted stream checkpoint before finalization so the final write reuses its existing message ID and sequence, avoiding duplicate SQLite rows caused by independently loaded Chat snapshots.
- Mark the finalized message as non-streaming and preserve its original creation timestamp and message identity.
- Keep partial-output persistence for disconnect recovery; historical duplicate messages are not modified or deleted.

### Validation
- Added regression tests for replacing an existing stream checkpoint, finalizing when no checkpoint exists, and ensuring one request cannot overwrite another request's checkpoint.

### Notes
- This release changes only new Main Agent streaming message persistence. Existing Chat history is preserved.

## 2.10.8.1 - Enforce Runtime Context on Native Ollama Chat

### Fixed
- Replaced Ollama OpenAI-compatible `/v1/chat/completions` inference calls with the native `/api/chat` endpoint for Main Agent, rolling summaries, Team Planner, and Specialist Agent execution.
- Pass each model's persisted Runtime Profile as native `options.num_ctx` on every inference request; the OpenAI-compatible endpoint does not expose per-request context sizing.
- Normalize native Ollama streaming, tool-call and usage responses into the existing internal Chat response contract.
- Verify `/api/ps` after inference and reject the result when the live model is missing or its `context_length` differs from the configured target.
- Preserve native tool-call arguments as structured objects when replaying prior Assistant tool calls.

### Validation
- Added focused tests for native request payloads, context parameter precedence, tool-history conversion, streaming/tool-call normalization, usage mapping, and fail-closed behavior when the live context is 4096 but the configured target is 16384.

### Notes
- Runtime context is now set per request through Ollama's native `/api/chat` endpoint. The OpenAI-compatible `/v1/chat/completions` endpoint does not support setting context length per request; see the Ollama API documentation.
- This package has not been tested against the user's local Ollama runtime; local validation is still required.

## 2.10.8.0 - Centralized Structured JSON Logging

### Added
- Added a centralized Python Logging Manager with JSON Lines output and consistent UTC timestamps, logger/module/event fields, and execution context identifiers.
- Added configurable Application, Error, Model Runtime, and HTTP Access log channels with independent file routing.
- Added FULL, NORMAL, ERROR_ONLY, and DISABLED logging modes, optional LOG_LEVEL override, and launcher-level controls in START_LOCAL_AGENT.command.
- Added correlation/request context propagation for HTTP requests and Chat turns, including Chat, Project, Task, Agent, and execution identifiers where available.
- Added structured Main Agent Chat lifecycle and Specialist dispatch events; routed existing MODEL_RUNTIME events to the dedicated runtime logger.
- Added credential-pattern redaction, size-based log rotation, bounded backup retention, and critical-only stderr fallback when file logging is disabled.
- Added an ASGI request middleware that returns X-Request-ID and X-Correlation-ID response headers and records completed HTTP requests as JSONL.

### Changed
- Backend startup now uses `python -m backend.run` so logging is configured before importing the FastAPI application.
- Uvicorn access logging is replaced by correlation-aware structured access events; Uvicorn error logs use the centralized application handlers.
- Backend launcher stderr diagnostics are stored separately from structured JSONL application logs.

### Validation
- Added tests for JSONL schema/routing, logging modes, level override, runtime-channel control, redaction, rotation, context propagation, and HTTP access context.

### Notes
- LOG_LEVEL is optional; when blank, LOG_MODE determines the threshold (FULL=DEBUG, NORMAL=INFO, ERROR_ONLY=ERROR).
- DISABLED disables file logging but retains CRITICAL stderr diagnostics.
- File handlers use synchronous rotating writes in this release to keep lifecycle and shutdown behavior simple; asynchronous queue-based logging remains a future performance option pending profiling.

## 2.10.7.1 - Task-Scoped Model Unloading and Main Agent Resume

- Added explicit Ollama model unload after a normal Main Agent Chat turn completes.
- Release the Main Agent model while it awaits a synchronous Specialist dispatch; the next reasoning iteration reloads it through the saved Runtime Profile.
- Release the Specialist model after its dispatch completes.
- Unload operations are serialized with model reload operations and verified through Ollama `/api/ps`.
- Agent task execution remains in the active Main Agent turn while its model is unloaded; this is an in-request pause/resume, not a durable background workflow scheduler.

# Changelog

## 2.10.7.0 - Unified Per-Model Ollama Runtime Loading

### Fixed
- Strengthened Ollama model reload: explicitly sends an empty prompt with the selected model's persisted `options.num_ctx` and `keep_alive`.
- Waits for the prior runner to disappear from `/api/ps` before preloading, then polls runtime status and verifies the actual context.
- Retries a context mismatch once with a clean unload/reload; refuses model execution if the requested context is still not active.
- Added structured `[MODEL_RUNTIME]` logs for target context, preload options, unload, and actual-context verification.
- Routed Specialist Agent execution and Team Planner calls through the same per-model runtime verification used by Main Agent.
- Routed rolling conversation-summary model calls through the selected model's Runtime Profile.

### Changed
- Runtime configuration is now enforced at every identified Ollama chat-completion entry point rather than only the primary Main Agent chat path.
- Bumped application version to 2.10.7.0.



## 2.10.6.0 - Per-Model Runtime Configuration UI

### Added
- Installed Models entries are now interactive and open a model-specific Model & Context dialog.
- Runtime profiles are loaded and saved by the selected Ollama model name; newly discovered models receive their own default profile on first configuration access.
- The dialog exposes Target Runtime Context, Application Token Budget, Output Token Reserve, warning/recovery thresholds, Keep Alive, and read-only runtime status.
- Runtime status now compares the saved target context with Ollama `/api/ps` and explicitly reports `context_mismatch` when the loaded model uses a different context.

### Changed
- Removed the fixed Main Agent-only Model & Context panel from Settings. Agent-to-model assignment remains in Agent Management.
- Installed model discovery remains dynamic; refreshing the model list does not hard-code model names or change Agent assignments.

### Notes
- Keep Alive remains the Ollama idle-unload policy. This release does not introduce a separate cross-Agent runtime reference counter or immediate unload-on-last-task lifecycle manager.
- Runtime profiles for models no longer installed are retained in the local configuration file; they are not silently deleted.

## 2.10.5.1 - Runtime Configuration Lifecycle Fix

### Fixed
- Model cold-start and reload now re-read the latest persisted per-model runtime configuration after acquiring the reload lock.
- Ollama startup is verified against `/api/ps`; inference is blocked if the model did not load or the actual context window does not match the configured `num_ctx`.
- Prevented silent continuation with an incorrectly configured runtime after a failed or mismatched preload.
- Preserved Ollama Keep Alive behaviour; idle model shutdown remains managed by Ollama, and the next request reloads the latest saved configuration.


## 2.10.5.0 - Reliable Chat Turn Recovery and Lightweight Global Chat

### Fixed
- Added a durable Chat turn-status endpoint backed by `sys_chat_turn_requests`, allowing the frontend to recover the final persisted Chat state after an SSE connection closes before the `done` event arrives.
- Global Chat and Project Chat now poll the turn-status endpoint after an unexpected SSE EOF instead of immediately marking an accepted turn as failed.
- Distinguished transport interruption from backend turn completion; a disconnected browser no longer implies that the underlying turn failed.
- Reduced Global Chat prompt assembly by excluding Project settings, Project catalogs, and the full Specialist Agent catalog when the Chat is not bound to a formal Project.
- Kept Project-specific prompt resources available in Project Chat.

### Notes
- SSE remains the live transport. SQLite-backed turn status is the recovery source of truth; this release does not yet implement full per-event replay or WebSocket transport.
- HTTP errors such as context-budget 413 remain explicit backend errors and are not retried as network interruptions.

### Validation
- Backend regression tests cover streamed output framing and terminal completion events.
- Frontend production build requires installing the declared npm dependencies in the user's local environment.


## 2.10.4.0 - MainAgent Routing, Attachment Context and SSE Reliability

### Fixed
- Corrected Server-Sent Events framing to emit real newline-delimited SSE records; the previous escaped separators could cause the browser stream parser to wait until the connection closed and report an incomplete response.
- Unified Global Chat and Project Chat on the same SSE consumer and flush the UTF-8 decoder tail before checking for the terminal event.
- Preserve the terminal SSE event when the backend task completes around a keep-alive timeout.
- Reuse a prior Chat attachment when a later user message explicitly refers to that file, provided the stored attachment still exists and remains an eligible text/CSV resource.
- Prevent generic attached-file questions from activating Project Root / Workspace filesystem operations.
- Stop activating Workspace output tools merely because an attached filename contains a CSV/XLSX extension.
- Return null for an existing Project that has no Team Plan; when opening such a Project, the UI asks the Team Planning endpoint to generate a draft rather than treating the expected state as an API error.

### Behaviour
- Temporary file inspection and basic data analysis remain Chat-scoped and do not create a Proposal or Project.
- Explicit Project/source-code directory operations continue to use the Project/Workspace tool path.
- Team Plan generation creates a draft; existing approval rules remain in force.

### Tests
- Added regression coverage for SSE event framing, attachment reuse across turns, non-file follow-up isolation, temporary-vs-project file routing, and the no-Team-Plan lifecycle state.

## 2.10.2.3 - Attachment Send and Download Fix

- Clear staged Global Chat attachments immediately when a message is submitted, rather than waiting for Main Agent inference to finish.
- Restore staged attachments if message submission fails.
- Render submitted attachment references as clickable download links in the corresponding user message.
- Added a safe download endpoint restricted to files under `chat_attachments`.

## 2.10.2.2 - Chat Context and Attachment UX

- Removed the Project context selector from the Chat top bar. Chat context is managed through the Chat list's move-to-Project / move-to-Global actions.
- Moved Global Chat attachment chips into the composer; pressing Enter or Send with attachments and no typed text submits an attachment message with the default request “请分析附件”.
- Added attachment upload and context-file selection to the Project Chat composer, using the dedicated Chat attachment endpoint and passing eligible attachment paths as `context_files` when sending a message.
- Kept Project Chat attachment selections isolated per selected Chat and cleared them when switching to another Project Chat.\n- Rendered submitted Global Chat attachment names inside the corresponding user message bubble; staged attachments are cleared from the composer after successful submission.
- Kept Workspace uploads and existing Project resource-binding flows unchanged.

## 2.10.2.1 - Chat Attachment Upload Repair

- Added a dedicated `POST /api/chats/{chat_id}/attachments` endpoint for Chat attachments, separate from Workspace uploads.
- Chat attachments are stored in `AgentWorkspace/chat_attachments`, registered in the Global Resource Registry, and returned as workspace-relative context references.
- The Chat composer now uses its own file input and upload handler; eligible text/CSV/JSON/YAML/TOML files are added to the current Chat context after successful upload (according to the backend text-context allowlist).
- Upload errors are reported per file. Network failures now identify the LocalAgent API endpoint and suggest checking the backend service.
- Workspace upload behavior remains unchanged.

[2.10.2] - 2026-12-03

### Added
- Added a Global Resource Registry for reusable files and datasets, independent of Project ownership.
- Added resource version records, Project Resource Requirements, Project Resource Bindings, Task Resource Bindings, and resource access grants (database migration v014).
- Registered uploaded files as global resources and inspected CSV/JSON headers and row counts; unsupported formats remain visible but are not marked data-ready.
- Added APIs to list global resources, define Project data requirements, bind resources to Projects and Tasks, and inspect Project Data Readiness.
- Added P4 Data Requirements & Usage Policy guidance, including dynamic rolling-window rules such as the latest 24 months without hardcoded dates.
- Passed Task-bound resource metadata, schema, selection filters, and access readiness into Specialist execution context.
- Added upload feedback distinguishing receipt, inspection, unsupported formats, and registration failures.

### Notes
- The initial registry inspection supports CSV and JSON tabular data. XLSX and other formats are registered as unsupported for structured data inspection until a corresponding reader is implemented.
- Project-level data policy is documented in P4; task-specific resolved filters must be provided through Task Resource Binding. Automatic inference of date columns and fully automatic execution-time date-window resolution remain follow-up work.

## [2.10.1.1] - 2026-12-02

### Fixed
- Prevented oversized rolling conversation summaries from consuming the entire Main Agent input budget.
- Bounded saved summaries dynamically and reserved context capacity for the current request and recent conversation history.
- Improved context overflow diagnostics to distinguish an oversized System Prompt from an oversized saved summary.

## [2.10.1] - 2026-12-02

### Added
- Added persistent Project Workflow Runs, ordered workflow steps, and append-only workflow events.
- Added idempotent start-or-resume workflow API and workflow status/pause endpoints.
- Added Main Agent tool `start_or_resume_project_execution` for explicit start/continue instructions in a Project-bound Chat.
- Linked workflow runs to the existing governed Project Execution Run and Specialist review lifecycle.

### Changed
- Repeated start/continue requests reuse the active workflow instead of creating a duplicate workflow run.
- Main Agent instructions now require the real workflow tool result as evidence; emitting tool JSON alone is not execution.

### Notes
- Specialist execution still follows the existing synchronous dispatch path in this release; durable background workers, heartbeats, checkpointed long-running tool execution, and multi-worker concurrency remain future work.

# Changelog

## [2.10.0] - 2026-12-02

- Added durable project execution runs and Specialist execution result/review records (database migration v012).
- Added Main Agent orchestration APIs for execution overview, project execution start, dependency-aware ready-task discovery, and deterministic Specialist assignment based on declared capabilities and tools.
- Added serial project-task dispatch through the existing Agent Dispatcher and Specialist Runtime, with execution attempts, result persistence, error capture, and Agent status restoration.
- Added result review actions to accept, request revision, or reject Specialist output; accepted tasks unlock dependent tasks and contribute to project progress.
- Added one-step execution advancement and startup recovery for interrupted attempts, including retry-limit handling and Specialist availability restoration.
- Added project execution activity-log events. A formal Project Approval followed by the explicit Start command records the one-time Product Owner execution authorisation; an active Project Prompt (P4) remains a mandatory server-side gate.
- Changed Start Project Execution into an orchestration action: it now automatically assigns eligible Specialists and dispatches the first dependency-ready task, rather than only creating an execution-run record. The UI no longer requires a separate Auto-assign or Run Next Task click to begin.
- Kept the execution model local-first, single-model, and serial; no background worker or multi-agent concurrency is introduced in this release.

## [2.9.5.10] - 2026-12-01

- Replaced the always-visible Project Prompt document editor with a compact version history list.
- Added a version detail dialog that loads a selected immutable version for viewing and editing; saving creates a new pending candidate rather than overwriting history.
- Added explicit guidance that Agents use the Active P4 version; pending candidates do not replace it until Product Owner activation.
- Preserved the initial pending baseline behavior when no P4 version has yet been activated, with draft status disclosed to Agents.


## [2.9.5.9] - 2026-12-01

- Moved the Project name into the application breadcrumb: Local Agent / Projects / Project Name; made Projects navigate back to the project directory and moved the project lifecycle status into the top bar.
- Removed the oversized Project Details title block to reclaim vertical space.
- Hid Project Context Overview from Tasks and Team tabs while retaining it on Overview, Project Prompt, and Knowledge; Workspace continues to show only the selected Chat's request context.
- Added a read-only Task Plan version detail endpoint and clickable version history UI showing each saved task/dependency snapshot.
- Historical plan snapshots are explicitly read-only and do not modify the current task list.


## [2.9.5.8] - 2026-12-01

- Refined Project Details layout with a compact tab header that connects directly to each tab's content, removing the unused vertical gap on non-Chat tabs.
- Limited request-specific Chat Context controls to the Project Workspace (Chat List) tab.
- Added a Project-level Context Overview to non-Chat tabs, separating P4 Project Prompt and P5 Project Knowledge estimates and status from per-Chat request budgets.
- Improved responsive spacing, section hierarchy, typography, and Project Prompt editor/action-footer layout.


## [2.9.5.6] - 2026-12-01

- Hardened Task Plan persistence for local models that omit optional task fields: task_key is accepted as the task name and missing completion criteria receive a safe default before any database write.
- Made full Task Plan writes incremental and idempotent: existing same-name project tasks are reused, only new tasks are inserted, and existing dependencies are not duplicated.
- Propagated handler-level `success: false` through the ToolManager result envelope so failed persistence is reported as a failed tool call rather than a successful invocation.
- Clarified Main Agent routing: a single-task addition must use `create_project_task`; full task-plan submission must inspect and reuse existing tasks.

# Changelog

## [2.9.5.5] - 2026-12-01

- Unified Chat Project binding persistence with the Project business-context record and revalidated the binding from SQLite before registering project-scoped Agent tools.
- Chat header Project selection now refreshes the Project directory, verifies the server-persisted Project ID, and reloads the active Chat from the server.
- Clearing a Chat Project binding also clears its Project business-context association.


## [2.9.5.4] - 2026-12-01

- Added a Project context selector to the global Chat header so users can explicitly bind or unbind the current Chat to a formal Project; binding is persisted through the existing Chat update API.
- Added safe auto-binding for references such as “this project” only when exactly one formal Project exists; ambiguous references remain unbound rather than guessing.
- Changed single-task creation to derive the Project ID from the trusted current Chat binding, so incremental additions (such as a Testing Phase) preserve existing tasks and cannot use model-invented Project IDs.
- Kept full task-plan creation for initial or replacement decompositions and instructed task content to follow the language of the user's request.


## [2.9.5.2] - 2026-12-01

- Added a Project-bound batch Task Plan creation tool that persists multiple tasks, parent-child relationships, dependencies, a versioned plan snapshot, and approval/change-log records atomically.
- Routed existing-Project task decomposition and confirmation requests to Task Planning instead of Proposal creation; the backend derives the Project ID from the trusted current Chat binding and rejects unbound Chats rather than accepting placeholders such as `P4`.
- Bound Project Task listing to the current Chat's Project, preventing the model from inventing a Project ID while inspecting existing tasks.
- Added dependency-cycle validation and regression tests for batch task creation, persistence, approval state, and routing.


## [2.9.5.1] - 2026-12-01

- Enforced server-side Chat history access scopes for recent-chat listing, message search, and exact transcript retrieval: Global Chats can access only other Global Chats; Project Chats can access only other Chats in the same Project.
- Applied Project/Global scope filters in cross-Chat retrieval queries before result limits, preventing unrelated records from crowding retrieval results.
- Separated retrieved cross-Chat material from base System Context in context accounting and exposed Current Chat Context and Retrieved Context as separate rows in both Context panels.
- Added an automatic forced-compaction and reassembly retry after context assembly exceeds budget; original messages remain persisted and no silent truncation is performed.


## [2.9.5] - 2026-12-01

- Introduced Task-First project planning with dependency analysis, task-plan version snapshots, approval records, and Rolling Planning change history.
- Added formal Project Team and Team Member persistence, with task assignments able to reference project team members while retaining legacy Agent assignment compatibility.
- Added project task-plan analysis/version APIs and Team/member management APIs; Team formation now requires an approved Task Plan.
- Extended task metadata with deliverables, required capabilities, and required tools; added task hierarchy cycle validation.
- Updated Main Agent governance instructions to enforce Task Planning → Dependency Analysis → Resource Analysis → Team Formation → Assignment.
- Improved Chat category navigation: category selection toggles expansion, category actions use a separate menu, and the global create menu no longer lists every Project.
- Added Project Knowledge as a project-scoped, durable knowledge store, with typed records, source-Chat attribution, Main Agent proposals, retrieval, and archive lifecycle; kept it separate from P4 instructions and per-Chat memory.
- Added Project Prompt candidate review support, unified-diff preview, version history, and rollback-as-new-candidate; manual edits and Agent proposals share the same approval-before-activation lifecycle.
- Enforced strict Project Chat retrieval isolation: Project Chats retrieve only same-project Chat summaries/excerpts and project-scoped memory/knowledge, never global or other-project Chat history.
- Improved Project Prompt workspace navigation and sticky action controls; corrected newline serialization for saved prompt versions.

## [2.9.4.3] - 2026-12-01

### Changed
- Added Project Chat context usage and context-management controls, including token estimates, context breakdown, and conversation compaction.
- Synchronized Project Chat creation and list-level changes with the global Chat workspace without requiring a browser refresh.
- Reworked the Project detail layout to use the available viewport, reduce unused top spacing, and keep the conversation composer visible at the bottom of the workspace.
- Removed the duplicate New Chat action from the Project Workspace heading; New Chat remains available in the Project Chat List.

## [2.9.4.2] - 2026-12-01

### Changed
- Simplified the Project Workspace Chat List to show only Chats associated with the current Project, without repeating category or Project directory levels.
- Moved `New Chat` to the Project Chat List header; new conversations are created directly with the current `project_id` and opened automatically.
- Removed the duplicate `New Chat` action from the empty conversation pane.

## [2.9.4.1] - 2026-12-01

### Changed
- Standardized Project Chat navigation controls and compacted the Project Workspace layout so the conversation composer remains visible within the initial viewport.
- Added consistent dismissal behavior for create and overflow menus.
- Set `Temp` as the default category for Chats unlinked from a formal Project.

## [2.9.4] - 2026-12-01

### Added
- Added a fixed, non-editable `Project` system category for Chats associated with formal Projects.
- Added Chat-to-Project assignment, reassignment and unlink actions from the Chat & Inquiry overflow menu.
- Added Project Chat creation shortcuts from the Chat & Inquiry create menu.
- Ensured Project-associated Chats appear under the corresponding Project in Chat & Inquiry and in that Project's Workspace Chat List.
- Added explicit New Chat and New Category actions to the Chat & Inquiry create menu.
- Standardized typography across category, Project and Chat rows.

### Changed
- Kept Work and user-defined categories separate from the fixed Project category; user-defined categories remain renameable and deletable.
- Made `project_id` the source of truth for Project association; linked Chats are grouped under Project regardless of their former category.

## [2.9.3.1] - 2026-12-01

### Added
- Added three-level Chat navigation: conversation category → associated Project → individual Chat.
- Added collapsible category and Project branches while retaining non-Project conversations under their conversation category.
- Made the full Project Chat row selectable and moved Pin, Rename and Delete into a compact overflow menu.
- Made full Chat rows selectable in Chat & Inquiry and consolidated row actions into an overflow menu.

## [2.9.3] - 2026-12-01

### Fixed
- Fixed an extra closing parenthesis in the embedded Project Chat message-list JSX conditional that prevented Vite from parsing `frontend/src/App.jsx` and loading the application.

### Verification
- JSX parser / Vite production build: pending environment validation.
- Backend source and regression tests: unchanged from V2.9.2; corrective change is limited to JSX syntax and release metadata.

## [2.9.2] - 2026-12-01

### Fixed
- Restored and explicitly styled the Chat & Inquiry category hierarchy, keeping category selection separate from the recent conversation list.
- Reduced Project Details header typography, vertical spacing and workspace-panel padding so the five Project tabs and workspace content move higher on the page.
- Reworked Project Chat selection to load only the selected conversation from a project-scoped endpoint instead of fetching every Chat and transcript on each click.
- Added request sequencing and immediate selected/loading feedback so rapid Chat switches cannot display stale transcripts or appear unresponsive.
- Persisted the last-opened Project Chat asynchronously after the selected transcript is rendered.

### Added
- Added `GET /v1/projects/{project_id}/chats/{chat_id}` to retrieve one Project-owned Chat and its ordered messages without scanning unrelated conversations.

### Compatibility
- No database schema changes or migrations.
- Existing Chat records, categories, messages, project associations and local configuration are retained.
- Main Agent routing, Specialist dispatch, Tool permissions and Chat Runtime are unchanged.

### Verification
- Python source compilation: passed (79 files).
- Project Workspace and Chat Management regression tests: 7 passed.
- Frontend production build: not run because frontend dependencies are not installed in this environment.

## [2.9.1] - 2026-12-01

### Added
- Added an embedded Project Chat window inside the Project Workspace. Selecting a Chat loads its persisted transcript without navigating to the standalone Chat & Inquiry page.
- Added in-workspace message composition and continued Main Agent conversations through the existing `/chats/{chat_id}/messages` endpoint, retaining request idempotency.
- Restored the last-opened Project Chat when opening a Project and persisted subsequent Chat selection through the existing project workspace-state endpoint.
- Kept independent Chat histories and the existing New, Rename, Pin and Delete lifecycle actions available in the Project Chat List.
- Added responsive two-pane Project Chat layout, with a stacked layout on narrow screens.

### Changed
- Completed the five Project tabs: Workspace, Overview, Tasks, Team and Project Prompt. Existing Project Overview, Task, Team Plan and Prompt content now renders in its corresponding tab rather than below the Workspace panel.
- Removed the duplicate `Open Project Chat` action and redundant `Chats` heading/description from Project details.
- Preserved proposal confirmation actions and generated-artifact links in the embedded conversation view.
- Updated frontend package version and README documentation to 2.9.1.

### Compatibility
- No database schema changes or migrations.
- Reuses the existing Chat, Message, Project workspace-state and Chat action APIs; existing records and local configuration are retained.
- No changes to Main Agent routing, Specialist dispatch, Tool permissions or Chat Runtime.

### Verification
- Python backend source compilation: passed.
- Frontend JSX transpilation/syntax diagnostics: 0.
- Frontend production build: not run; npm dependency installation timed out in this environment. JSX transpilation/syntax validation completed separately with zero diagnostics.
- Backend regression suite: 133 passed, 4 parameterized subtests passed.

## [2.9.0] - 2026-12-01

### Added
- Introduced the Project-centric Workspace foundation in the Projects area.
- Added project Chat listing with per-Chat message counts and last-opened Chat restoration.
- Added a persisted project workspace-state record for last-opened Chat and a new additive SQLite migration (V009).
- Added Project Dashboard task, completed-task, team, and Chat count metrics.
- Added Project Workspace navigation tabs as the foundation for subsequent V2.9 increments.
- Added project-scoped Chat pin, rename, and delete actions; pinned Chats sort first.

### Changed
- Opening a Project now restores its last-opened Chat, falling back to the most recently updated Project Chat.
- Creating a new Project Chat remains explicit; opening a Project no longer creates a duplicate empty Chat when one already exists.

### Notes
- Overview, Tasks, Team, and Project Prompt remain backed by the existing Project detail sections; their full tab relocation is not part of this increment.
- Rich in-workspace message rendering and full tab relocation remain planned for later V2.9 increments.
- Existing databases are upgraded additively. No existing Chat or Message history is deleted.


## 2.8.8 - 2026-12-01

### Documentation
- Aligned the README files and architecture documentation with the V2.8.8 implementation.
- Documented the actual P0 → P0.5 → P1 → P2 → P3 → P4 → P5 → optional P6 prompt assembly order.
- Clarified implemented versus schema-only Memory capabilities, conditional keyword-based cross-Chat retrieval, rolling-summary/compaction behaviour and per-model token-budget settings.
- Explicitly documented that a standalone Context Recovery Controller and durable restart-safe Specialist queue are not implemented.

### Fixed
- Fixed Chinese project-initiation phrases such as “做一个项目” and “先做下项目分析工作” failing to activate Proposal planning tools.
- Prevented generic business-project analysis wording from exposing project repository file tools; those tools now require a concrete file, directory, code or application reference.
- Disabled Specialist dispatch-tool exposure during Proposal/initiation planning so Main Agent must prepare the Proposal before any Specialist execution can begin.
- Kept explicit repository/file inspection and direct Project-table creation routes separate from Proposal planning.

### Tests
- Added regression tests for Chinese project-initiation phrasing, project analysis requests, repository/file routing and direct Project-table writes.
- Full backend suite: 132 passed, 4 parameterized subtests passed.

## 2.8.7 - 2026-12-01

### Added
- Introduced per-turn Work Mode classification: Chat, Project and Temporary Task. Modes can change inside one Chat; an existing Project binding alone does not force Project governance.
- Added bounded P5 context fields for the selected Work Mode, current host-local timestamp/time zone and Task identifier.
- Serialized Specialist model execution globally across AgentDispatcher instances with a concurrency limit of one; returned dispatch metadata identifies queued calls and the enforced limit.
- Added Main Agent governance instructions distinguishing temporary work from formal Project lifecycle work and separating queueing, execution, review and completion.
- Added V2.8.7 architecture documentation for Work Modes, Project lifecycle, sequential execution and context/memory boundaries.

### Tests
- Added routing tests for ordinary chat, Chinese project initiation, temporary database/file tasks, Project-bound ordinary questions and project management.
- Added a concurrency regression test proving two Dispatcher instances cannot execute Specialist calls simultaneously.

### Notes
- The sequential execution lock is process-local. A durable, restart-safe task queue with persisted execution states remains a subsequent implementation step.
- This release does not yet claim full automatic memory consolidation or a durable end-to-end Project execution queue.

## 2.8.6 - 2026-11-30

### Fixed
- Fixed Ollama OpenAI-compatible chat requests failing with HTTP 400 when prior assistant tool calls contained `function.arguments` as an object instead of a JSON string.
- Added request-boundary serialization for tool-call arguments while retaining structured arguments in internal execution and persisted chat history.
- Preserved already-serialized argument strings and correctly encoded empty, Unicode, quoted, newline and backslash-containing values.
- Applied serialization to the complete outbound message history, covering restored conversations, compaction/reconstruction and tool-result continuation without mutating stored messages.

### Tests
- Added regression coverage for structured and string arguments, empty arguments, Unicode and escaping, multiple tool calls, history immutability and tool-result continuation.

## 2.8.5.1 - 2026-11-30

### Fixed
- Fixed Context Monitor initial estimated usage showing zero when the last context report model identifier did not exactly match the currently selected Main Agent model.
- Unified the headline estimate, usage percentage, progress bar and remaining-token calculation around the same request estimate.
- When a matching report is unavailable, derive the initial estimate from the displayed System, Project and Dynamic Context category totals; retain draft input as an additional estimate.
- Kept actual input/output token statistics separate from estimated usage.

## 2.8.5 - 2026-11-30

- Added persistent per-model Ollama runtime configuration in the local agent state directory.
- Added Target Runtime Context (`num_ctx`), Application Budget, Output Reserve, warning/recovery thresholds, and keep-alive settings per model.
- Added model reload/apply flow with `/api/ps` runtime verification and explicit pending/failure states.
- Main Agent model selection now drives the runtime configuration used by chat requests and Context Monitor.
- Context Monitor initializes from persisted Main Agent model configuration without waiting for an Ollama request.
- Reordered Settings sections: Installed Models appears before Model & Context.
- Corrected input-budget accounting so Application Budget is the input allowance and Output Reserve is additional headroom.

## [2.8.4] - 2026-11-30

### Changed
- Reduced fixed prompt overhead across P0, P1 and Main Agent P2 while retaining safety, governance, project lifecycle, delegation and conversation-continuity requirements.
- Compressed P5 session metadata into a compact single-line representation; kept P6 current user instructions verbatim.
- Reduced P0.5 runtime context to invocation-relevant facts, omitting database table listings and the non-callable capability catalog from every model request. Full runtime snapshot remains available internally.
- Preserved P4 project instructions without truncation because they contain project-specific authoritative requirements.

### Tests
- Added prompt-size and runtime-context compaction regression assertions.
- Backend test suite: 108 passed.

## [2.8.3] - 2026-11-30

- Add durable Chat turn request IDs and idempotent replay for completed requests.
- Serialize message execution per Chat within the backend process to prevent overlapping turns from interleaving.
- Persist request lifecycle status and response snapshots in schema V8 without modifying existing Chat messages.
- Generate a unique request ID in the frontend for each new user submission; identical text with a new ID remains a new turn.
- Strengthen Main Agent instructions to prioritize the active User Turn, resolve conversational references against ordered history, and avoid repeating a prior answer when asked what the user previously asked.
- Add regression coverage for duplicate requests, in-progress retries, and concurrent same-Chat submissions.

## [2.8.2] - 2026-11-30

- Make manual chat compaction repeatable and idempotent; report already-minimized and no-savings outcomes without server errors.
- Keep the prior summary when a candidate compaction does not reduce estimated tokens.
- Standardize the Context panel and compaction feedback in English, including the action label “Compact to Minimum”.

## [2.8.1] - 2026-11-30

- Distinguish Ollama model context metadata from the currently loaded runtime context window using `/api/ps`.
- Enforce the detected runtime context window as the request budget ceiling when available.
- Add a three-group Context breakdown: System, Project, and Dynamic.

# Changelog

## [2.8.0] - 2026-11-30

### Added
- Expanded Context panel with manual current-chat compaction and before/after token estimates.
- Schema V7 tables for per-request token usage, chat compaction history, memory versions, and consolidation job tracking.
- Persisted per-request token statistics when the compatible Ollama endpoint returns usage fields; otherwise records an explicitly marked estimate.

### Changed
- Added a manual chat compaction endpoint that updates the rolling summary while preserving original chat messages.
- Exposed estimated input token count and configured context budget in the Context panel.

### Notes
- Runtime context-window discovery/configuration and fully on-demand scoped memory retrieval remain incomplete and require further implementation/validation.

## 2.7.4 — Explicit SQL Execution & Proposal Follow-up Routing

- Execute a single explicitly supplied read-only SQL statement deterministically through `sqlite_query` before model synthesis; include the actual result rows in current-turn evidence and record the query in execution evidence.
- Preserve the SQLite authorizer as the enforcement boundary; explicit SQL parsing accepts read-oriented statement forms only and executes one complete statement.
- Detect structured user replies to a preceding Assistant request for Proposal details and expose `prepare_project_proposal` on that follow-up turn.
- Add prompt guidance so Main Agent treats supplied project name, scope, deliverables and timeline as fulfilment of its prior request, saves a Proposal discussion draft, and does not falsely claim that proposal tools are unavailable.
- Add regression tests for explicit SQL execution, query extraction, and conversational Proposal-detail follow-ups.

### Documentation and repository packaging

- Updated the English and Chinese README files to describe the V2.7.4 product capabilities, architecture, technology stack, setup and data-handling boundaries; version-by-version changes remain in this changelog.
- Added a dedicated V2.7.4 release note and a release-notes index under `docs/releases/`.
- Included the repository's Apache-2.0 licence in the source package.
- Retained installation, configuration, troubleshooting, architecture, contribution, security, code-of-conduct and roadmap documentation.
- Kept local runtime state, installed dependency directories, databases, logs and user workspace data out of the distributable source archive.

## 2.7.3 — Unified Execution & Temporary Specialist Delegation

- Made Main Agent's execution model independent of Project Governance: requests can be answered directly, executed with registered Tools, or delegated as temporary Specialist work.
- Exposed read-only SQLite query plus `list_recent_chats`, `search_chat_history` and `get_chat_history` tools to Main Agent by default; database modification remains request-scoped and is not enabled for ordinary queries.
- Kept Specialist delegation available alongside database, Project, Proposal and other tool modes instead of suppressing delegation when a tool-oriented intent is detected.
- Separated temporary delegation from formal Project Task dispatch. Temporary work does not require a Project, Proposal, Active Project Prompt or Project execution authorisation and cannot carry a formal task ID.
- Retained governance checks for Project-scoped dispatch: it must reference an existing task in a linked Project and the Project must be execution-authorised.
- Persisted temporary and Project-scoped Specialist dispatch evidence in `sys_execution_evidence` and returned the execution scope with the dispatch result.
- Fixed Specialist Runtime's effective-tool permission reference so the runtime environment can be assembled correctly during actual Agent execution.
- Added regression coverage for Chat history tools, direct-vs-delegated routing, temporary delegation scope and Specialist runtime setup.

## 2.7.2 — Conversation Context Continuity & Memory

- Replaced embedded `chats.json` message storage with normalized SQLite tables: `sys_chats` and `sys_chat_messages`; legacy Chat data is imported once and retained as `chats.json.legacy.bak`.
- Added `sys_chat_summaries` for rolling per-Chat summaries and `sys_memory_items` for global or Project-scoped saved memory, with local API endpoints to create, list and archive curated memory items.
- Removed the fixed 16-message history limit. All unsummarised messages are replayed when they fit the configured context budget; overflow is reported rather than silently truncating history.
- Preserved Assistant `tool_calls`, `tool_call_id`, tool names and tool results in durable history so later turns can replay complete tool interactions.
- Added rolling summary generation through the configured local Ollama model. Original messages remain intact; summaries cover older messages while a recent tail remains verbatim.
- Added relevance-filtered cross-Chat retrieval from prior summaries, short Chat excerpts and active saved memory items. Unrelated Chats are not automatically injected.
- Added context reporting in the Chat response and UI context panel, including history count, summary use, cross-Chat retrieval and estimated token budget.
- Persisted incoming user messages before model execution and retained failed requests with failure metadata instead of deleting the message.
- Added migration v006 and regression tests for per-Chat isolation, legacy migration, long history, tool-call replay, context overflow, summary compaction and cross-Chat retrieval.
- Aligned the macOS launch script and setup documentation with the selected global Python interpreter (`PYTHON_BIN`); Backend dependency installation and startup now use the same interpreter without creating `.venv`.

## 2.7.1 — Main Agent Project Creation Routing

- Added an explicit Main Agent `create_project` management Tool that writes directly to `sys_projects` when the Product Owner requests direct formal Project creation.
- Added read-only `list_project_proposals` Tool support, distinct from the formal Project catalogue.
- Expanded English and Chinese project-management intent detection, including direct Project-table write requests.
- Separated Project creation routing from Proposal drafting and Temporary Workspace creation; project creation alone no longer exposes or triggers Temporary Workspace tools.
- Bound a successfully created Project to the current Chat and persisted execution evidence.
- Kept direct Project creation separate from execution authorisation: no tasks, Agent assignments or execution permissions are created.
- Made Project Prompt initialisation a reported secondary result so a committed Project row is not misreported as a failed database write.
- Added focused routing and database-write regression tests.

## 2.7.0 — Agent Database File Import

- Added a Main Agent tool to import uploaded CSV and JSON files into the application's SQLite database.
- Added migration `v005` and the `sys_data_imports` registry for imported dataset metadata.
- Imported data is written to isolated `user_data_*` tables; system tables are never direct import targets.
- Added guarded `create`, `append`, and `replace` modes. Append requires a matching schema; replace is limited to importer-managed tables.
- Added workspace path validation, file-size/row limits, transactional writes, type inference and identifier preservation.
- Added focused tests for CSV/JSON imports, append/replace, path traversal, table namespacing and leading-zero identifiers.
- Project association, XLSX parsing, preview/mapping UI and data versioning remain out of scope for this release.

## 2.6.1 — Agent Capability & Tool Permission Separation

- Separated Agent Capability assignments from direct Tool assignments in Agent Management.
- Added a capability-to-tool grant catalog for implemented Specialist capabilities.
- Added effective permission resolution: inherited capability tools plus direct tools, minus explicit denials.
- Applied resolved permissions to Specialist Runtime tool registration.
- Added explicit Deny support for registered API tools and system tools.
- Kept legacy free-text capability labels as descriptive-only notes; they do not grant execution permissions.
- Updated the Capabilities page to show assignability, risk level and granted tools.
- Added regression tests for permission inheritance, direct grants, deny precedence and runtime enforcement.

## 2.6.0 — Unified Context, Workspace & Artifact Management

- Added persisted per-Chat Business Context and APIs to bind Proposal/Project/task context.
- Main Agent receives persisted Business Context from SQLite as runtime context.
- Added Temporary, Project and Global Workspace records and managed directory creation.
- Added Artifact Registry with file checks, SHA-256 checksums, workspace path-containment validation and status transitions.
- Added execution evidence records for context binding and artifact registration.
- Added SQLite schema migration v004; previous migrations remain immutable.

See `docs/releases/` for historical implementation notes. Historical notes may describe intermediate states and are not a substitute for checking current source code.

## V2.8.0 — Context Settings & Monitor Refinement

- Keep the Settings navigation control visible while Agents, Tools, and Capabilities content scrolls.
- Add Settings → Model & Context with persistent application token budget, output reserve, warning/recovery thresholds, and Ollama model context metadata lookup via `/api/show`.
- Apply saved application budget and output reserve to subsequent chat requests.
- Replace the context detail count-only emphasis with a progress bar showing the last request estimate plus a live estimate for unsent composer text.
- Rename the manual context action to the compact, typography-matched “压缩” button.
- Keep original chat messages; after compaction, subsequent requests use the updated summary and recalculate their own context estimate.
- Clarify that model metadata context length is not necessarily the active Ollama runtime `num_ctx` window; when Ollama does not expose a limit, the UI does not invent one.
