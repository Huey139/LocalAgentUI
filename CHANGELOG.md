## V2.16.0.0 — Conversational Project Delivery Loop & UI Polish

### Added
- Quick Project creation from Chat: the Main Agent calls a `propose_project` tool, the user confirms on a card, and the backend creates the Project, activates the initial P4 baseline automatically and starts execution.
- Project outcome notices in the Project Chat: completed / waiting-review / blocked / failed messages list deliverables (file names and sizes), Task results, a result summary and the project folder path.
- Notice actions: "Open deliverables folder" and "Open project Workspace" buttons (`POST /api/v1/projects/{id}/open-folder`), and a "Resume" button on pause notices (`POST /api/v1/projects/{id}/resume-from-chat`) that posts a "resumed" notice.
- Live execution state: `project_execution_state()` is injected into every Main Agent turn as LIVE PROJECT EXECUTION STATE, and `get_project_orchestration_context` returns an `execution_state` block, so the Main Agent no longer guesses whether a Project is running.
- `GET /api/chats/{id}/revision`; the frontend polls it every 8 s so notices posted by the background worker appear without a manual refresh.
- Version number shown at the bottom of the left sidebar (from `/api/status`).

### Changed
- Intent handling is bilingual (Chinese/English) and relies on model intent plus tool calls instead of hard-coded phrases.
- Left navigation order: Chat & Inquiry first, then Projects; the app opens on Chat.
- The Chat page reopens the last-used conversation (remembered locally; falls back to the most recently active chat).
- The default category for new chats is `Chat` instead of `工作`. Existing `工作` chats are migrated to `Chat` once at startup; `Chat` is protected from deletion.
- Empty custom chat categories are hidden in the sidebar (Project and Chat are always shown).
- Project Team tab shows only Assigned Specialists; the Available Specialists table was removed (manage all Specialists on the Agents page).
- Projects list "Team" count and the Overview resource card now include Specialists assigned through Tasks.
- Completed Projects show "Completed" consistently in the header and badges, with a "delivered" lifecycle badge; the P4 warning is no longer shown on completed or cancelled Projects.
- Removed the leftover prototype note from the Workspace page.

### Fixed
- QA: lenient parsing of QA decisions (code fences, slightly malformed JSON), retry of pending QA in the worker, a single nudge when the model returns an empty reply, and path aliases so `artifacts/...` and `workspaces/<pid>/artifacts/...` resolve correctly.
- Deliverable enforcement, `python_run` support and Task Plan validation for Specialist tasks.
- P4 auto-activation when execution starts.
- Outcome notices go to the most recently used Project Chat.

### Validation
- Backend regression suite: 467 passed, 8 subtests passed.
- Frontend production build (Vite): passed.
- End-to-end on macOS with Ollama: Project "销售报表分析" completed and delivered `sales_report.xlsx` into Chat.

## V2.15.0.2 — Execution Worker Truthfulness & Project Team Runtime Visibility

### Fixed
- An existing `active` Execution Run is no longer treated as proof that a live worker exists. A stale active run with no in-process worker is retired with an audit event before a fresh run is created; historical Run and Task evidence is preserved.
- The persistent worker now records worker liveness in `metadata_json` and updates a heartbeat while it is running.
- A worker that cannot find a dependency-ready, assigned task now pauses the Execution Run and Project instead of leaving the Project falsely marked as Executing.
- Task-level QA is dispatched to a separate QA Agent Job with read-only inspection tools. The QA decision, findings, evidence and QA Job status are persisted; a valid pass lets the worker continue, a fail triggers bounded rework, and missing/invalid QA evidence pauses the Run.
- A waiting-review workflow can resume after all QA gates have been resolved; it no longer remains permanently stuck in `waiting_review`.
- Missing Task Plans, blocked tasks, worker exceptions and worker iteration-limit exits now persist explicit paused/failed states and reasons.
- Project-bound Chats always receive bounded read-only Project management tools, including short status follow-ups, reducing Main Agent `ToolNotFound` errors. Mutation tools remain separately gated.
- Project Team now displays enabled runtime Specialists and their real capabilities/tools independently from persisted Task Assignments. Cancelled historical Tasks are excluded from the active assignment roster.
- Legacy Task Plan capability labels (for example `data_generation`, `excel_creation`, `excel_write`, `data_validation`) are normalised to canonical registered capabilities during assignment. Unknown capabilities and unavailable tools remain explicit gaps; they are not silently granted.
- Specialist tool-call rounds are configurable (default 12, bounded 4–24) to support multi-step file workflows without unbounded loops.
- Built-in Specialists inherit the configured `OLLAMA_MODEL` instead of silently loading a hard-coded 4B model for Excel/QA. Explicit per-Agent model selections remain respected; this reduces unexpected extra model loads and Metal memory pressure on Macs.
- Successful Specialist Tasks now invoke a separate QA Agent Job with read-only inspection tools. Structured QA decisions and evidence are persisted; only a valid QA `pass` completes a QA-required Task. QA failure schedules bounded rework; missing evidence, malformed QA output or model errors pause the Run for resolution. A QA Agent task is not sent back to the same QA role for self-review.

### Validation
- Added regression tests for stale Run recovery, no-assignment worker pause, Project on-hold state, bound-Project read-tool availability, Team runtime roster visibility and Specialist tool-round bounds.
- Backend regression suite: 391 passed, 8 subtests passed.
- Python compile checks: passed.
- Isolated FastAPI startup and OpenAPI route registration: passed (122 routes).
- Deterministic local tool-chain acceptance: passed (20-row CSV, XLSX workbook, independent read-only workbook inspection and category-total verification).
- Frontend production build could not be rerun because Vite dependencies are not present in this isolated environment and the npm cache has no offline copy. Existing `frontend/dist` is retained; the updated JSX source still requires a local production build check.
- Real macOS Ollama/Metal execution remains environment-dependent and must be verified on the user's Mac before claiming production E2E success.

## V2.15.0.0 — Main Agent Context & Project Execution Reliability

### Fixed
- Bound-Project intent routing now recognises concise execution commands including “启动项目 Execution”, “执行本项目” and equivalent English forms before broad new-project Discovery patterns.
- Project-wide execution requests are classified as existing-project operations so the management mutation toolset, including `start_or_resume_project_execution`, is exposed for the bound Project.
- Read-only SQLite tools are no longer exposed by default on ordinary Project/Chat turns. They are registered only when the current request is explicitly a database query, preventing SQL fallback from becoming an accidental substitute for missing Project APIs.
- Tool results are compacted only when re-entering model context. Full original tool results remain persisted in the Chat transcript; large schema/query responses no longer get replayed verbatim into every subsequent inference.
- Historical tool messages are compacted before context assembly, and the model request boundary performs a final compaction pass with a context-window safety check. Requests that still exceed the configured window are rejected before sending to Ollama rather than issuing an over-context inference request.

### Added
- Added a reusable, loss-aware tool-result compactor with metadata preservation, bounded arrays/strings and explicit truncation metadata.
- Added regression coverage for bound-project execution routing and tool-result compaction.

### Validation
- Backend: 376 passed, 8 subtests passed.
- Python compile checks: passed.
- Isolated FastAPI startup and OpenAPI route registration: passed (122 routes).
- Deterministic local tool-chain acceptance: passed (20-row CSV, XLSX workbook, independent read-only workbook inspection and category-total verification).
- Frontend production build: not rerun; the uploaded source package's existing `frontend/dist` assets are retained. `node_modules` is intentionally excluded from the release ZIP.

## V2.14.4.1 — Project Execution Tool Routing & Full Replan Repair

### Fixed
- Kept Project Management mutation tools available for explicit existing-project orchestration/replanning requests even when intent routing classifies the turn as `project_change_governance`; this prevents backend tools from being omitted from the current Main Agent tool registry and subsequently reported as `ToolNotFound`.
- Added an explicit `replace_existing` option to full Task Plan creation. When requested, existing Tasks are retired as `cancelled`, active assignments are closed, and replacement Tasks receive new IDs. Existing Task, Execution Job, QA and dependency records are retained for audit/history.
- Full-replan Task Plan snapshots contain the replacement Tasks rather than mixing retired Tasks into the new plan snapshot. Previous plan versions are marked `superseded`.

### Validation
- Backend: 367 passed, 4 subtests passed.
- Python compileall: passed.
- Frontend production build: not completed because Vite is not installed in the environment.

### Known limitations
- Automatic QA Agent dispatch after each Task execution remains outside this patch; QA review records and completion gates remain available through the existing QA workflow.

## V2.14.4.0 — Task-level QA & Completion Governance

### Added
- Added persisted Task QA metadata (`qa_required`, `qa_status`) and QA review records linked to Project, Task, Execution and Execution Job.
- Added QA review APIs for Task-level checks and project-level Integration, System, Regression and Delivery reviews. QA reviewers must be enabled QA Agents.
- Added a QA & Tests tab to Task Detail and a Project QA summary section to Execution.
- New Tasks require Task-level QA by default. Tasks that existed before this migration are grandfathered as `not_required` to avoid silently blocking active projects.

### Changed
- Task completion is gated by required QA passing and by successful latest Execution and Execution Job states.
- Main Agent's automatic result check no longer treats non-empty Specialist text as sufficient completion when Task-level QA is required; it leaves the Task under review with QA pending.
- Project-level Delivery QA cannot pass while any non-cancelled Task remains incomplete or any required Task-level QA remains unpassed.
- QA findings and evidence are persisted once and exposed for both Task detail and project-level monitoring.

### Fixed
- Prevented a Task from being marked Completed when its latest Execution Job or Execution record is interrupted, failed, cancelled or otherwise not successful.
- Prevented direct Task status updates and result acceptance from bypassing required QA.

### Validation
- Backend test suite: 365 passed, 4 subtests passed.
- Python compileall: passed.
- Frontend production build: not run; Vite is not installed in the build environment.

### Known limitation
- QA review persistence, validation gates and UI visibility are implemented. Automatic Main Agent dispatch of the QA Agent after each successful Specialist Task is not yet wired into the execution worker; QA reviews must currently be initiated through the QA review workflow/API. This is intentionally not represented as an automatically completed test.

## V2.14.3.1 — JSX Syntax Fix

### Fixed
- Fixed an invalid semicolon after the Task Plan `projectTasks.map()` JSX callback in `frontend/src/App.jsx`, which prevented Vite/OXC from parsing the application entry point.

### Validation
- Confirmed the reported malformed JSX closure is corrected in the packaged source.
- Frontend production build still needs to be run in the user's local environment.

## V2.14.3.0 — Project Status & Execution Workspace UI Refactor

### Added
- Added a persistent Project Status header shared across all Project Workspace tabs; removed the redundant Workspace title/subtitle row.
- Added unified lifecycle-derived English project status labels in Project detail and Projects list, with read-only automatic status refresh.
- Reworked Execution into Overview, Runtime Monitor and a single current Task Plan presentation.
- Moved Task Plan history behind an explicit Plan Change History control; historical snapshots remain read-only.
- Added Task detail tabs for Steps, Execution Jobs and Results, with execution attempts drawn from persisted recent execution records.

### Changed
- Removed the routine Execution Authorised indicator from the Execution summary UI.
- Replaced the old version-list-first Task Plan layout and vertically stacked recent execution feed with a hierarchical Task Plan and task detail flow.
- Automatic status polling updates in-memory UI state only and does not create activity log entries.

### Notes
- Runtime Monitor reports only fields currently exposed by persisted execution overview/team APIs. Model loaded state, detailed heartbeat telemetry and per-task structured step records are not fabricated when unavailable.
- Project list and detail status use the same lifecycle-derived display mapping; backend project list now includes lifecycle and active execution-run metadata.

### Validation
- Pending frontend production build and backend test suite.

## V2.14.2.2 — Main Agent Orchestration Recovery & Execution Start Fixes

### Fixed
- Fixed `UnboundLocalError: context_stamp` when starting or resuming a Project that already has a persisted Project Orchestration Context. The timestamp is now initialized before the existing/new-context branch.
- Increased the Main Agent reasoning-loop safety budget from 6 to a configurable default of 16 iterations (bounded to 8–32), independently of the tool invocation budget (configurable default 24, bounded to 12–64).
- Checkpoint data now records model iterations and tool invocations separately. Exhausting the model reasoning-loop budget is no longer reported as a tool-call limit.
- Added an explicit `reassign_all` option to the project start/resume tool. When requested, eligible `not_started` and `rework_required` tasks receive refreshed primary assignments after capability/tool validation; completed and in-progress tasks are not reassigned.
- Added a Main Agent directive for explicit project-wide replan/reassignment requests: inspect authoritative orchestration context, tasks and available Agents; do not bypass dependency validation or mark work complete without evidence.

### Preserved / Scope
- The existing Task Plan writer remains additive and reuses tasks by name; this patch does not silently delete or overwrite existing task records. A true full replacement of an existing Task Plan remains a separately governed operation.
- Project execution remains asynchronous and serial; Specialist dispatch continues through persisted execution jobs.

### Validation
- Backend full test suite: 361 passed, 4 subtests passed.
- Python compileall: passed.
- macOS + Ollama end-to-end execution and frontend production build: not run in this environment.

## V2.14.2.1 — Ollama Post-Inference Runtime Verification Hotfix

- Fixed a false Main Agent failure when Ollama unloads a model immediately after a successful `/api/chat` request. A post-inference status of `loaded=false` / `actual_runtime_context=null` is now treated as an unavailable observation, not a confirmed context mismatch. The request's explicit `options.num_ctx` remains authoritative for that completed inference.
- Retained fail-fast behavior when Ollama reports a loaded runner with a known context window that differs from the configured profile.
- Applied the same verification semantics to Main Agent, Specialist Agent, Team Planner and conversation-summary inference so model eviction cannot break otherwise successful operations in those paths.
- Added regression tests for immediate model unload and unknown post-inference context, while retaining the confirmed-mismatch rejection test.

### Validation
- Backend full test suite: 360 passed, 4 subtests passed.
- Python compileall: passed.
- macOS + Ollama end-to-end execution and frontend production build not run in this environment.

## V2.14.2.0 — Main Agent Orchestration & Isolated Task Execution Contexts

- Added a persisted Project Orchestration Context owned by Main Agent, plus a read-only `get_project_orchestration_context` Tool so Main Agent can inspect bounded authoritative Project state without replaying full Chat history.
- Added durable per-attempt Task Execution Jobs, independent Context IDs, task-only message transcripts, input/output artifact references and execution checkpoints.
- Specialist Task sessions use their own execution-job identity and do not load or replay the user's Project Chat transcript. Each Task receives only its own instructions, task-specific resources, shared read-only Project Prompt and explicitly declared dependency artifacts.
- Added structured artifact handoff from completed prerequisite Tasks to dependent Tasks; Task outputs are recorded against their own execution jobs.
- Kept current execution serial while making Task Jobs and Contexts independent for a future parallel scheduler.
- Strengthened Main Agent instructions: it alone interprets project intent, formulates structured tool operations, reviews backend results, determines subsequent actions and composes user-facing responses. Backend tools remain bounded executors, not alternate decision or conversation agents. Project-wide replan/reassign/start commands now use the persisted Project Orchestration Context plus a bounded recent-history window rather than replaying the full Project Chat transcript.
- Added migration v022 for orchestration contexts, isolated Task contexts, execution jobs, per-job messages and checkpoints.

### Validation
- Backend full test suite: 358 passed, 4 subtests passed.
- Python compileall: passed.
- macOS + Ollama end-to-end execution and full frontend production build not run.

# Changelog

## V2.14.1.0 — Unified Project Execution Workspace & Async Dispatch

- Consolidated Task Plan, complete task register, dependency analysis, assignments and execution history into one Project Execution page; removed the duplicate Tasks navigation page.
- Replaced manual Refresh Analysis dependency with a unified Refresh action and six-second live synchronization while Execution or Team is open. Refresh reads persisted state; it does not create tasks.
- Project Team now displays the persisted primary Specialist assignments and their task allocation, even when no separate formal Team record exists. Formal Team membership remains separately labelled.
- Moved Specialist dispatch out of the Main Agent tool request into a background serial worker. Execution start now returns queued state promptly, preventing the 120-second tool timeout and the subsequent duplicate-call dead end. Persisted active runs are re-queued automatically after application restart.
- Made repeated start/resume and task-list tool calls safe for idempotent recovery. Fixed the list_project_tasks tool contract to return an object rather than a raw list.
- When a local model supplies parent_task_key but omits an explicit dependency array, the backend materialises those parent links as finish-to-start dependencies; explicit dependency arrays remain authoritative. Added migration v021 to backfill legacy projects that have parent_task_id hierarchy but no dependency graph.
- Improved Project execution status reporting so queued dispatch is not misreported as a failed start.

### Validation
- Backend full test suite: 352 passed, 4 subtests passed.
- Python compileall: passed.
- Frontend JSX/TypeScript transpilation syntax check: 0 diagnostics.
- Vite production build not run because frontend dependency installation did not complete in this environment.
- macOS + Ollama end-to-end execution not run.

## V2.14.0.0 — Conversational Autonomous Project Execution

- When the Product Owner explicitly starts a Project with no formal Tasks, Main Agent now creates the initial actionable Task Plan from the approved objective and scope without asking for a second confirmation.
- Initial Task Plan version 1 is automatically approved under the already-recorded Execution authorization; later rolling-plan revisions remain governed separately.
- The execution-start tool contract now directs Main Agent to create a missing initial Task Plan before starting/resuming the workflow, avoiding the empty-task dead end.
- `not_assessed` data readiness is treated as an assessment state rather than a universal blocker. Synthetic/demo data tasks may proceed; tasks requiring genuinely missing external resources remain specifically blocked while independent tasks continue.
- Main Agent instructions and execution orchestration now handle routine dependency analysis, team formation, Specialist assignment and internal task-result checks automatically; successful non-empty results with recorded completion criteria are auto-accepted by Main Agent, and the workflow tool continues serially through dependency-ready tasks without a user review prompt. Product Owner authority remains for material scope changes, permissions, irreversible/external actions and final acceptance.

## V2.13.3.0 — Conversational Project Execution Authorization

### Changed
- Treat the user's explicit "start execution" instruction as the Product Owner Execution Authorization; do not ask for a second confirmation.
- Automatically activate the initial P4 candidate on first execution start when no P4 version has ever been active. Later P4 revisions remain governed and are not silently activated.
- Automatically approve Task Plan versions created after Execution Authorization has been recorded.
- Automatically approve a generated Team Plan only when Execution is authorized and all Agent/model/Tool/permission checks pass with zero unresolved capability gaps.
- Updated Main Agent instructions to complete routine project planning and staffing through dialogue without redundant manual approval prompts; material scope changes and readiness gaps remain escalated.

### Validation
- Backend regression tests cover initial P4 activation and authorization-aware Task Plan approval.
- Full backend test suite and Python compilation are run for this release.

## V2.13.2.5 — Proposal-Optional Project Initiation Repair

### Fixed
- Prioritised new-project Discovery routing over broad project-inquiry keywords. Requests that mention a project plan or task plan no longer get misclassified as questions about an existing Project.
- Removed Proposal and Proposal-ID as mandatory prerequisites for formal Project creation. Discovery-baseline confirmation no longer auto-creates a Proposal. Proposal-only approval remains an optional path; an Initiation Package is optional unless the user explicitly submits one for package approval.
- Added a Proposal-free Project authorization path backed by persisted Chat workflow state. A short “确认” / “YES” is actionable only while a specific Project-creation authorization is pending in that Chat.
- Created the Project, lifecycle record, Discovery link, Chat binding, business context and authorization evidence in one database transaction. Creation is idempotent and leaves Execution unauthorized.
- Invalidated a pending Project-creation decision when the user sends a non-affirmative follow-up, preventing stale approval from being reused after plan changes.
- Updated Main Agent instructions and Proposal tool descriptions so ordinary Project initiation does not create a Proposal or demand a Proposal ID.

### Preserved
- Product Owner authorization is still mandatory before formal Project creation.
- Project creation does not authorize Execution, create executable Tasks, or assign Specialists. Execution remains a separate Product Owner decision.
- SQLite write access remains unavailable to Agents; Project writes go through backend services.
- Proposal-specific workflows and Initiation Package validation remain available when explicitly requested.

### Validation
- Full backend suite: 339 passed, 4 subtests passed.
- Python compilation: passed.
- Schema migration v020 adds an optional Project link to Discovery; existing Proposal and Project records are preserved.

## V2.13.2.4 — Project Initiation Routing and Chat Action Contract Fixes

- Fixed the chat-card validation action so its API response includes the validated Initiation Package instead of returning only a generic success flag.
- Recognised the explicit Product Owner command “创建正式 Project / 创建正式项目” as a formal project-initiation approval instruction.
- Routed explicit formal Project creation wording into the Initiation workflow instead of allowing it to fall through to ordinary conversation classification.
- Added regression coverage for the validation response contract and formal Project confirmation wording.

### Validation
- Full backend suite: 332 passed, 4 subtests passed.
- This is a focused V2.13.2.4 hotfix. It does not claim completion of the broader V2.14.0.0 governance architecture workstreams.

## V2.13.2.3 — Permanent Predefined Agent Cleanup

- Changed predefined Specialist deletion from a reversible tombstone to permanent removal of the role Markdown and runtime override.
- Added startup migration that permanently purges predefined Agents marked as removed by older releases, with a one-time backup of the runtime JSON.
- Removed the Removed Predefined Agents restore section and its frontend state/actions.
- Removed the predefined-Agent restore API endpoint; Main Agent remains protected.
- Kept historical database Agent identity rows intact so existing project/task records remain readable.
- Added regression tests for permanent deletion and legacy tombstone cleanup.

## V2.13.2.2 — Agent Configuration Consolidation

- Centralised Agent workspace and runtime configuration paths so Agent Management, team planning, project dispatch and Agent runtime resolve the same state directory.
- Added case-insensitive unique-name validation for Specialist Agents and reserved the `Main Agent` name.
- Added deterministic cleanup of legacy duplicate custom Agent names; predefined profiles take priority and the original runtime JSON is backed up before cleanup.
- Applied the configured `OLLAMA_MODEL` as the default model for predefined Specialists without a dedicated model default.
- Added the missing Excel Specialist database identity to the built-in seed set; existing databases receive it additively on startup.
- Consolidated duplicate built-in database identities by role, redirecting declared foreign-key references to the oldest identity and making the built-in seeder idempotent by role.
- Documented Agent configuration ownership, role IDs, database identity mapping and safe cleanup rules.

### Validation
- Backend tests: 327 passed, 1 deselected, 4 subtests passed. The deselected test `test_chat_action_card_can_submit_and_approve_package_once` fails identically against the unmodified uploaded baseline.
- Frontend build could not be verified in this Linux environment because the archived `node_modules` lacks the platform-specific Rolldown native binding.


## V2.13.2.1 — Specialist Agent Editor UI Refinement

- Reworked the Specialist Agent modal into a structured, scrollable editor with a persistent header and action footer.
- Replaced loose capability checkbox rows with responsive capability cards, risk labels, and inherited-tool summaries.
- Grouped direct tool grants and explicit deny rules into separate responsive grids.
- Added a consolidated effective-permissions summary for inherited, direct, denied, and effective tools.
- Improved field alignment, modal spacing, and mobile layout.

# Changelog
## [2.14.4.2] - 2026-12-11

### Fixed
- Prioritize explicit operations on the Project already bound to the current Chat over broad new-project / Discovery wording.
- Prevent automatic Discovery creation in a Chat that is already bound to a formal Project.
- Ensure full Task Plan replanning requests route to Project Management / Execution tools instead of the Discovery toolset.
- Capture a bounded Ollama HTTP error response body in runtime logs without logging the user prompt, so upstream HTTP 500 failures can be diagnosed from the next run.

### Diagnostics
- Preserve the existing Ollama HTTP failure behavior; the routing defect is fixed independently. HTTP 500 root cause still requires the Ollama server-side error body/logs.


## [2.13.2.0] - 2026-12-10

### Added
- Specialist Agent Management: custom and predefined Specialist Agents can be removed from the active team; predefined role templates are preserved and can be restored from the UI.
- Agent editor now opens in a modal dialog instead of expanding inline on the management page.
- Role Instructions (P2) remain editable in the modal and are saved with the Agent configuration.
- Added a visible Removed Predefined Agents section with one-click restore.

### Changed
- Agent deletion now uses a tombstone list for predefined roles in `specialist_agents.json`; role Markdown files are never deleted.
- Agent management API exposes removed predefined roles and supports restoring them.

### Tests
- Added Agent Registry tests for removing/restoring predefined agents and creating/deleting custom agents.

## [2.13.1] - 2026-12-10

### Fixed
- Fixed startup dependency reconciliation for existing Python virtual environments. The launcher now detects changes to `backend/requirements.txt`, installs missing/updated dependencies, and verifies the Excel runtime dependency (`openpyxl`) before starting the backend.
- Prevented stale `.venv` environments from silently skipping dependencies added by a newer release.

### Validation
- `bash -n START_LOCAL_AGENT.command`: passed.
- Startup dependency hash/marker logic: statically verified.
- Runtime installation against the user's macOS environment was not available in this build environment.

---

## [2.13.0] - 2026-12-10

### Added
- Added a project-scoped Excel workbook executor for Specialist Agents with the `excel_processing` capability. Workbooks are written only beneath `AgentWorkspace/workspaces/{project_id}/artifacts/`.
- Added workbook inspection for QA, returning worksheet names, dimensions, formula counts and bounded sample rows.
- Added an `excel_specialist` role prompt and an assignable `quality_assurance` capability for read-only workbook inspection.

### Fixed
- Specialist responses containing tool-call-shaped JSON in ordinary `message.content` are now rejected as failed execution. Only native `tool_calls` can trigger tools; an unexecuted JSON request can no longer be recorded as successful Specialist work.
- Added validation for Excel filenames, project scope, worksheet counts, row dimensions and path traversal.

### Preserved
- Six-layer Prompt architecture (P1-P6), eight-stage Project Lifecycle, Proposal approval, Project execution authorization and rolling planning.
- Formal Project Task execution continues to use persistent Task IDs, execution rows, result records and review gates. The new workbook tools are available only in project-scoped Specialist runtime.

### Validation
- Added six regression tests covering workbook creation/inspection, project-path restrictions, default Excel/QA Specialist configuration, runtime tool exposure and rejection of non-native tool-call JSON.
- Full backend suite: 314 passed, 1 failed, 4 subtests passed. The single failure is the existing `test_chat_action_card_can_submit_and_approve_package_once` (`KeyError: 'package'`), which also failed on the unmodified V2.12.1 baseline (309 passed, 1 failed, 4 subtests passed).
- `python -m compileall -q backend`: passed.
- Live Ollama multi-Agent project execution and frontend build were not run in this environment.
- Discovery's model-led requirement-analysis progression and Chat Attachment-to-Specialist resource transfer remain known follow-up items; this release does not claim those paths are fully repaired.

---

## [2.12.1] - 2026-12-10

### Fixed
- Added explicit `workspace_analysis` routing for workspace-scoped CSV analysis and forecasting requests; these requests are classified as temporary analytical work, not ordinary chat or formal Project initiation.
- Added deterministic recursive discovery of the newest CSV under the authorised `workspaces/` subtree, with symlink/hidden-path exclusions and bounded CSV schema/sample inspection.
- Added backend resource-discovery preflight so Main Agent receives the selected file path, modification time, column names and sample rows before model inference, avoiding model-led directory probing.
- Disabled the default SQLite query tool for workspace CSV analysis turns to prevent the model from treating the LocalAgentUI system database as the business dataset.
- Added explicit execution instructions to use workspace file evidence, avoid guessed SQLite tables, and keep Proposal/Project governance separate from one-off analysis.

### Preserved
- Six-layer Prompt architecture (P1-P6), eight-stage Project Lifecycle, rolling planning, approval gates and execution authorization boundaries.
- Existing tool invocation limits; this repair reduces unnecessary model-led discovery rather than simply increasing the call budget.

### Validation
- Workspace routing, CSV discovery/inspection and workspace tool registration regression tests added.
- Targeted routing/workspace regression tests: 32 passed; `python -m compileall -q backend`: passed.
- Full backend suite: 309 passed, one pre-existing failure confirmed on the unmodified V2.12.0 baseline (`test_chat_action_card_can_submit_and_approve_package_once`). Full suite excluding that known failing module: 297 passed, 4 subtests passed.
- Live Ollama end-to-end execution and frontend build were not run in this environment.

---

# Changelog

## [2.12.0] - 2026-12-09

### Added
- Added a persistent Discovery workflow controller with an ordered nine-stage initiation workflow, stage checkpoints, events, idempotent transitions, and recovery state.
- Added Discovery workflow inspection and deterministic next-action endpoints at `/api/discoveries/{discovery_id}/workflow` and `/api/discoveries/{discovery_id}/next-action`.
- Added semantic decision states (`CONFIRMED`, `DELEGATED_TO_ANALYSIS_TEAM`, `PENDING_USER_INPUT`, `NOT_APPLICABLE`, `CONFLICTED`, `PROPOSED`, `SUPERSEDED`) while retaining legacy storage compatibility.
- Added bounded structured Discovery context assembly for the Main Agent.

### Changed
- New Discovery records now create their persistent workflow run automatically.
- Discovery progress is synchronized from persisted evidence before model inference and after relevant Discovery tool operations.
- Active Discovery turns explicitly expose governed Discovery tools through tool-query routing.
- Main Agent context now includes compact workflow and semantic decision state rather than serializing the entire Discovery and registry without a bound.

### Governance
- Discovery readiness, Proposal approval, formal Project creation, and execution authorization remain separate gates.
- Workflow synchronization never marks Discovery ready or creates/approves a Project by inference alone.
- P1-P6 prompt layers and the eight-stage Project Lifecycle are retained.

### Validation
- Backend unit and integration test suite: 223 tests passed.
- `python -m compileall -q backend`: passed.
- Fresh-database migration to schema v19 and SQLite `integrity_check`: passed.
- Live Ollama end-to-end scenario was not run in this build environment; it requires the user's local model runtime.
- Frontend build not run because `frontend/node_modules` is not present in the supplied source package.

---

## [2.11.5] - 2026-12-09

### Fixed
- Chat deletion now removes chat-scoped business context, conversation workflow state, and workflow checkpoints in the same database transaction as the Chat record.
- Chat-owned rows with cascading foreign keys (messages, summaries, chat memory, compaction history, and turn idempotency records) are removed with the Chat.
- Durable workspace, execution evidence, Discovery, decision registry, usage, and project knowledge records are preserved and detached from the deleted Chat where applicable.
- Project workspace navigation state is cleared before the Chat is deleted.

## [2.11.4] - 2026-12-09

### Fixed
- Added a persistent Business Decision Registry linked to each Discovery, independent of chat-history summaries and context compaction.
- Persisted decision values, status, authority, user evidence and source Chat; confirmed decisions cannot be silently overwritten by later model drafts.
- Distinguished confirmed decisions from delegated decisions. Delegated requirements and acceptance criteria are assigned to the analysis team and are not treated as missing user input.
- Injected the active or converted Discovery and its Decision Registry into Main Agent runtime context, so truncated chat history does not erase project decisions.
- Normalised legacy/string Discovery requirements, expected outputs and acceptance criteria into the backend's structured schema. Added a compatibility mapping for `data_source_decision` without allowing it to select a resource.
- Added explicit routing for owner phrases such as “确认立项” and “按照这个先立项”. When the Discovery is complete and has assessment evidence, the backend creates and links a Proposal draft with a generated ID.
- Kept Proposal creation separate from formal Project approval and execution authorisation.
- Removed Qwen-style embedded `<think>` content from final model Content when the model emits reasoning markers despite `think=false`; structured Tool Calls remain intact.

### Preserved
- Six-layer Prompt architecture (P1-P6), eight-stage Project Lifecycle, existing permission boundaries, Product Owner approval gates and formal Project authorisation.
- User confirmation creates only a Proposal draft; it does not create a formal Project, tasks, assignments or execution authorisation.

### Validation
- Added regression tests for decision persistence, confirmed-decision protection, delegated authority, Discovery field normalisation, initiation routing, Proposal linkage and embedded Thinking filtering.

## [2.11.3] - 2026-12-09

### Fixed
- Main Agent `num_predict` is now derived from the selected model's persisted Output Token Reserve instead of an independent 2,048-token default.
- Per-call generation is bounded by the configured runtime context window, estimated prompt size, and a 512-token safety margin.
- Model policy logs now report the effective `num_predict`, configured output reserve, estimated input tokens, and runtime context for diagnosis.

# Changelog

## [2.11.2] - 2026-12-09

### Added
- Backend-driven Discovery progression after a user-selected data source has a persisted assessment.
- Deterministic draft population for business objective, analysis requirements, expected outputs, acceptance criteria, and conditional feasibility.
- Reuse of explicit resource-selection confirmation as Discovery baseline evidence, without treating it as project approval.
- Structured Discovery progression diagnostics with updated fields and remaining validation gates.
- Regression tests for automatic progression and the no-assessment guard.

### Changed
- Discovery no longer depends on an additional Main Agent tool-selection round trip to persist standard draft fields after data assessment.
- The workflow remains in feasibility review; this automation does not mark Discovery ready, create a Proposal, or authorize a Project.

### Safety and governance
- Assessment evidence and resource selection remain backend-owned operations.
- User approval and formal project authorization gates remain unchanged.
- Feasibility is recorded as conditional until model validation and data suitability are actually demonstrated.

## 2.11.1.13 - Discovery Execution Routing and Thinking Budget

### Fixed
- Route every active/new Project Discovery turn through `tool_query` by exposing Discovery workflow capabilities to the intent router. Previously, the conversation router could correctly identify `new_project_discovery` while the execution router classified the same turn as `direct_response`, leaving Discovery tools registered but the Main Agent instructed to answer conversationally.
- Keep automatic Thinking disabled while callable tools remain available, including after earlier tool results. Automatic Thinking is reserved for complex synthesis turns after tool dispatch is exhausted. Explicit `LOCAL_AGENT_MAIN_THINK_MODE=on|off` overrides remain authoritative.

### Preserved
- Six-layer Prompt architecture, Discovery lifecycle and readiness gates, explicit user confirmation requirements, Proposal/Project approval boundaries, and existing tool contracts.

### Validation
- Added regression coverage for active Discovery routing and automatic Thinking policy.
- Targeted tests: 25 passed.

## 2.11.1.12 - Main Agent Output Classification and Response Gating

### Fixed
- Buffer Main Agent model Content until the orchestration turn is validated; intermediate planning prose and content attached to tool turns are no longer streamed or persisted as user-facing partial responses.
- Classify model-turn protocol outcomes as Action (structured Tool Calls), Response (complete Content), Incomplete (generation-limit termination), or Empty.
- Treat `done_reason=length` with Content or without Content but no Tool Call as incomplete. Retry once with Thinking disabled and a concise action-or-response recovery instruction; if still incomplete, return a clear failure instead of presenting truncated internal narration as a successful answer.
- Stream only the finalized user-facing answer after orchestration and post-processing complete.
- Strengthen Main Agent prompt guidance to distinguish internal planning, actual Tool Calls, verified execution results, clarification, approval requests, and user-facing status updates.

### Preserved
- Six-layer Prompt architecture, existing tool contracts, Project lifecycle, Product Owner approval boundaries, Specialist dispatch governance, and existing database schema.

### Validation
- Added protocol-classification regression tests and ran targeted plus full backend test suites.

## 2.11.1.11 - Thinking Policy and Empty-Response Recovery

### Fixed

- Added explicit task-aware Thinking control for Main Agent Ollama requests. Tool-selection turns default to `think=false`; complex synthesis may enable Thinking after tool evidence is available.
- Added `LOCAL_AGENT_MAIN_THINK_MODE=auto|on|off` override, defaulting to `auto`.
- Preserved Ollama `done_reason` and Thinking character counts as diagnostics without exposing or persisting Thinking text.
- Redacted Thinking text from inbound Ollama payload logs; only Content and structured Tool Calls enter the application response contract.
- Replaced the empty-response retry that appended a blank assistant message and synthetic user message with one same-context retry using Thinking disabled.
- Configured rolling conversation summaries to run with Thinking disabled and a bounded 1,024-token output budget.

### Validation

- Added regression tests for top-level native `think` payload handling, `done_reason` propagation, Thinking redaction, and streamed response normalization.

### Notes

- This patch does not change the six-layer Prompt architecture, Project lifecycle, approval boundaries, or persisted Runtime Context settings.
- The default per-iteration `num_predict` ceiling remains configurable and unchanged; this patch addresses hidden Thinking consuming the budget before Content or Tool Calls are produced.

# Changelog

## [2.11.1.10] - 2026-12-08

### Changed
- Reduced Main Agent role prompt repetition while preserving Product Owner authority, lifecycle gates, project-record semantics, routing, capability governance, and truthful reporting.
- Tightened System Core wording to reduce overlap with the Main Agent role prompt without weakening runtime permission boundaries.
- No changes to database schema, project lifecycle behavior, tool contracts, or runtime token-budget logic.

## [2.11.1.9] - 2026-12-08

### Added
- Added structured transport payload tracing in `payload.jsonl`: validated frontend Chat request/response JSON, outbound SSE events, exact native Ollama request JSON, raw Ollama response chunks, normalized model responses, and Main Agent tool call/result payloads.
- Added payload-size limits and credential-pattern redaction. Payload capture is opt-in in logging configuration and enabled by the diagnostic launcher.
- Added request/chat/execution correlation fields to captured transport events.

### Notes
- Payload logs can contain private prompts, conversation history, tool schemas, and tool results. Disable payload capture after diagnostics and protect the log directory.

## [2.11.1.8] - 2026-12-08

### Fixed
- Recognise Chinese “建立项目” wording as a new-project Discovery request, preventing the conversation router from incorrectly classifying this common project-initiation phrasing as general chat.
- Run synchronous tool handlers in worker threads so long-running file/database operations do not block the FastAPI event loop.
- Add a configurable per-tool execution timeout (`LOCAL_AGENT_TOOL_TIMEOUT_SECONDS`, default 120 seconds) with explicit start/completion/timeout diagnostics.
- Add execution-stage and Ollama streaming progress diagnostics, including chunk counts, elapsed time, and returned usage metrics.
- Bound each Main Agent generation to 2,048 output tokens by default (`LOCAL_AGENT_MAIN_MAX_OUTPUT_TOKENS`), configurable for hardware and task requirements.

### Preserved
- Ollama runtime Context remains controlled by the existing model configuration; no forced change to 16K/32K.
- Model unload-after-turn behaviour is unchanged.
- Original chat messages and tool results remain persisted.

# Changelog

## [2.11.1.7] - 2026-12-07

### Fixed
- Preserve all user and assistant conversation messages while compacting oversized historical tool-result bodies only in model replay; complete originals remain unchanged in SQLite.
- Calculate conversation-history budget against the actual replay representation, avoiding false context overflow caused by counting full durable tool payloads that are abbreviated before inference.
- Preserve assistant tool-call records and matching tool-result IDs so tool-call chains remain structurally valid.
- Add request context diagnostics for compacted tool-result count and original/replayed tool-result token estimates.

### Tests
- Added regression coverage for a short, three-user-turn conversation with oversized CSV/tool outputs.
- Added coverage confirming small tool results and tool-call linkage remain unchanged.


## [2.11.1.6] - 2026-12-07

### Fixed
- Bound conversation compaction to a single 60-second inference attempt; after failure, apply a per-Chat cooldown and preserve original history for the existing safe fallback.
- Prevent a second forced compaction attempt in the same failure window, avoiding repeated multi-minute stalls.
- Block further retries of the same tool after two failures in a single Main Agent turn, while allowing one recovery attempt with authoritative lookup results.
- Make Discovery candidate lookup for `file` include registered CSV datasets, and allow exact uploaded filenames to resolve to their authoritative resource IDs.
- Clarify that Discovery must list candidates first and use the returned resource ID rather than inventing IDs from filenames.

### Changed
- Kept the model unload policy unchanged; model unloading is not used as the primary latency fix.

### Validation
- Added regression tests for single-attempt Compaction timeout/cooldown, CSV candidate visibility, and filename-to-resource-ID resolution.
- Original Chat messages remain stored; no user database is modified by this release.


## [2.11.1.5] - 2026-12-07

### Fixed
- Avoid double-counting the active user message and its attachment snapshot in rolling-compaction estimates.
- Retry one compaction read timeout and provide a disclosed recent-history fallback while preserving all original messages in SQLite.
- Replace raw CSV prompt injection with bounded structured profiling and sample rows.
- Separate P5 Session/Task Context from P4 Project Context in Context breakdown; no-project placeholder P4 reports zero active Project Context.

### Validation
- Added regression tests for CSV profiling and P4/P5 context classification.
- Token counts remain estimates; unmeasured tool-schema and attachment categories are not fabricated.

## [2.11.1.4] - 2026-12-07

### Added
- Hybrid Conversation Intent Router with six business-intent categories.
- Independent, persisted Project Discovery records and Chat workflow state.
- Discovery lifecycle, requirements, expected outputs, data-source decisions, assessments, feasibility, acceptance criteria and confirmation records.
- Explicit cross-Chat Discovery search and resume.
- Discovery REST endpoints and backend Initiation readiness gate.
- CSV profiling for selected Discovery resources, including measured row counts, sampled missingness, numeric columns and detected business-date ranges.
- Per-turn duplicate tool-call protection, invocation budget and workflow checkpoint fallback.

### Changed
- Broad new-project requests now enter Discovery instead of immediately exposing Proposal and Initiation Package tools.
- Existing Project inquiry intent activates read-only Project management capabilities.
- Global Resource Registry entries are treated as candidates only; explicit user selection is required before Discovery assessment.
- Proposal creation through the public API requires a Discovery that passed the backend readiness gate.
- Main Agent receives the current conversation route and Discovery-specific governance instructions.

### Preserved
- V2.11.1.3 Initiation Package validation, Formal Approval and Execution Authorisation separation.

### Notes
- Detailed Discovery profiling currently supports CSV resources. Database and Excel profiling remain outside this implementation.
- Intent routing is advisory; persisted backend workflow state and validation remain authoritative.

## [2.11.1.3] - 2026-12-07

### Fixed
- Readiness now requires backend-verifiable evidence references to persisted Resource Registry or successful execution-evidence records; descriptive text alone is rejected.
- Require all three Readiness dimensions and strengthen Business, Data and Technical Scope validation.
- Preserve the original user request and map confirmed requirements to exact deliverables in the Initiation Package.
- Separate Draft persistence from backend validation and Ready status; add a dedicated validation tool/API and Chat card action.
- Require Formal Project Approval to match a pending approval request for the exact Initiation Package ID and version; disable Proposal-only legacy approval.
- Validate project dates dynamically and reject past dates unless explicitly marked as historical.
- Add read-only Pre-Initiation dataset registry discovery and clarify that ordinary Specialist Dispatch remains disabled before approval.
- Correct Proposal draft review labels and surface backend validation errors in the Initiation Package card.

### Validation
- Full backend regression suite: 166 tests passed.
- Frontend build not run because `frontend/node_modules` is not included in the source package.
- No database migration required.

## 2.11.1.1 - Chat-first Project Initiation Testing

- Added a chat-first Project Initiation workflow: Main Agent can create a Proposal, save the complete Initiation Package and submit it in the same conversation turn using the returned Proposal ID.
- Added a persisted-data review card in Chat showing Business/Data/Technical Scope, Readiness, Plan, Team/Resources, Deliverables and Risks.
- Added chat-card actions to submit the package, request changes with a user comment, and approve the complete package once.
- Added package snapshot fingerprint validation to prevent stale chat cards from submitting or approving changed content.
- Fixed Proposal retrieval to decode the Initiation Package using its dedicated service decoder.
- Added a Project Initiation quick prompt to the Chat welcome screen.
- Preserved the explicit separation between Project Initiation approval and Execution Authorization.

## 2.11.1 - Project Initiation Package & Single Approval

### Added
- Added V016 database migration for versioned Project Initiation Packages, immutable Project Baselines and baseline item snapshots.
- Added Project Initiation Package service and API operations to save, retrieve and submit a complete package for one Product Owner decision.
- Package validation requires Business, Data and Technical Scope, Readiness, Project Plan, Resource Analysis, Team Plan, Deliverables, Risks and Acceptance Criteria.
- Readiness must be `ready` or `partially_ready` with no blocking items before submission; UNKNOWN and BLOCKED cannot be submitted.
- A single proposal approval now materialises all three Scope versions as approved, stores the approved Task Plan, marks the Team Plan owner-approved, and creates an immutable Project Baseline.
- Added `GET /api/v1/projects/{project_id}/baseline` to retrieve the active approved baseline.
- Updated Main Agent role instructions for Plan First / Approve Once / Execute with Governance.

### Changed
- Scope components can no longer be independently submitted or approved through the Project Scope API. They are approved as part of the Initiation Package.
- A package pending Product Owner approval cannot be edited. A requested revision creates a new package version and preserves the prior submitted version.

### Compatibility
- V001–V015 remain unchanged. Legacy formal Proposal approval remains available when no Initiation Package exists.
- Project execution authorisation remains a separate governance gate after formal Project approval.

### Validation
- Added V2.11.1 tests for package completeness, readiness gating, single approval, Scope materialisation, baseline creation, Team Plan approval, pending-package locking and change-request versioning.
- Python compilation passed. The complete backend suite reports 220 passed; three pre-existing Chat integration tests were excluded because their fake HTTP client does not implement the Ollama runtime verification interface. The focused initiation, Scope, Proposal lifecycle and Prompt tests pass.
- Frontend build was not run because frontend dependencies (Vite/node_modules) are not present in the source package; no frontend source files were changed in this increment.

## 2.11.0 - Project Management Architecture Foundation (V015)

### Added
- Added database migration V015 for versioned Business, Data and Technical Project Scopes.
- Added scope lifecycle states: draft, pending approval, approved, changes requested and superseded.
- Added immutable approved Scope snapshots, protected approved history from deletion, and enforced valid status transitions at database level.
- Added Data Scope provenance to project data requirements, including required/optional priority and validation metadata.
- Added Project Scope service operations and versioned Project Scope API endpoints for create, list, retrieve, submit, approve and request changes.

### Compatibility
- Existing V001–V014 migrations remain unchanged; V015 is additive.
- Existing data requirement creation remains compatible when no Scope version is supplied.
- Existing resource registry and binding behavior remains available.

### Validation
- Added V015 migration and Scope lifecycle tests.
- Focused Project Scope, Resource Registry, Persistent Workflow and Project Orchestrator tests passed (21 tests).

### Implementation Status
- This is the first implementation increment of the agreed Project Management architecture. Readiness Assessment, Planning Provenance, Change Governance, Lifecycle Phase and Task Readiness remain scheduled for subsequent increments.

## 2.10.8.7 - Fix Team Formation Chat Finalization

### Fixed
- Initialized the Chat turn's model cleanup target independently of the generic LLM routing branch.
- Project Team Formation now records the configured Main Agent model before invoking the Team Planner, allowing the shared finalizer to unload the correct runtime after planner execution.
- Guarded final runtime cleanup so non-model action routes cannot raise `UnboundLocalError` when no model was selected.
- Kept token-usage persistence safe for specialized routes that do not populate model context statistics.

### Root Cause
- V2.10.8.6 correctly intercepted the Team Formation intent and started the Team Planning service.
- The planner path bypassed the generic LLM branch where `selected_model` was previously assigned.
- Chat finalization nevertheless referenced `selected_model` unconditionally, causing the request to fail after the planner work.

### Validation
- Added a regression test asserting model initialization for the Team Formation route and guarded cleanup.
- Re-ran focused Chat, Team Formation, Project Workspace, Project Detail and Ollama Runtime tests.
- Python compilation and launcher shell syntax checks passed.

## 2.10.8.6 - Ensure Team Formation Chat Requests Reach the Updated Backend

### Fixed
- The launcher now compares the running backend's `/api/status` version with the on-disk `VERSION` before reusing port 8000.
- When the listener belongs to this project but is running stale code, the launcher gracefully restarts only that verified project backend; unrelated processes are never terminated.
- Added explicit structured events for Team Formation intent interception, service start, successful persistence, and failure.
- Team Formation Chat responses now include the persisted Team Plan ID so the user can distinguish a real backend operation from a natural-language suggestion.
- Expanded routing tests for Chinese and whitespace variants of the request "安排一下 team".

### Validation
- Added/updated tests for Team Formation intent recognition and persisted-plan response formatting.
- The launcher remains conservative: it only restarts a process whose working directory and command identify this LocalAgentUI project.

### Notes
- This release addresses the likely stale-backend condition observed when source files were updated while an older `backend.run` process remained active.
- Team Plan generation remains a draft operation. It does not create formal Team Members or dispatch tasks.

## 2.10.8.5 — Route Chat Team Requests Through Project Team Planning

### Added
- Recognise explicit Project Chat requests such as “安排一下 team” as a Team Formation planning action instead of returning an unverified natural-language staffing suggestion.
- Route the request through the existing Project Team Planning service, which reads the latest approved Task Plan, checks registered Specialist Agents, capabilities, models, Tools and permissions, and persists a versioned draft Team Plan.
- Record execution evidence for successful and rejected Chat-triggered Team Plan requests.
- Refresh the Team Workspace state after a successful Chat-triggered planning request so the saved plan appears without reopening the Project.

### Governance
- Chat confirms only the Team Plan generation that the backend persisted. It explicitly states that formal Team Membership has not yet been created and no tasks were dispatched.
- Product Owner review/approval and the existing formal team creation flow remain separate steps.
- Requests without a bound Project are not allowed to guess a target Project.

### Fixed
- Team Workspace empty-state text now distinguishes “Resource Analysis not started” from “Team Plan generated but formal Team not yet established.”

### Validation
- Added tests for Chinese/English Team Formation intent recognition, negative intent, and accurate persisted-plan versus formal-team response wording.

## 2.10.8.4 - Project Detail Loading and Team Formation State Fixes

### Fixed
- Project Detail initialization no longer invokes the Team Planner model when a Team Plan does not yet exist. Opening a project uses read-only data requests; Resource Analysis starts only when the user explicitly selects **Generate Team Plan**.
- Project Detail secondary records are loaded concurrently, the previously selected project Chat is loaded independently, and missing Project Prompt initialization is now an explicit user action rather than a page-load write.
- The Team page now distinguishes task assignment from formal team membership and clearly reports when the project has not yet established a formal team.
- Team Plan generation is disabled until the latest Task Plan version is approved.

### Validation
- Added a regression test ensuring Project Detail loading does not call the Team Planner inference endpoint and that model-backed analysis remains behind the explicit user action.
- Added a regression test for the Team page's formal-team and Task Plan readiness messaging.

### Notes
- No database migration or existing project data changes are required.
- Project Detail loading must not trigger Ollama inference; explicit analysis actions continue to use the configured Main Agent runtime.

## 2.10.8.3 - Project Workspace Overview Foundation

### Added
- Added a project-scoped Overview API that aggregates project identity, lifecycle state, task status counts, team membership, project conversations, execution runs, pending approvals, latest task plan, baseline milestones and recent activity from persisted records.
- Expanded the Project Workspace Overview with task status, resource, planning, attention and recent activity panels backed by the new API.

### Changed
- Kept the existing Project Workspace, Chat, Tasks, Team, Execution, Project Prompt and Knowledge interactions; this is an incremental integration, not a page rewrite.
- No database migration was required.

### Validation
- Added a backend regression test for the aggregate Overview response and its persisted task, lifecycle, execution and activity data.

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

## [2.11.1.2] - 2026-12-06
### Fixed
- Preserve new-project initiation intent across clarification turns, even when the user's follow-up omits the word "project".
- Prevent substantive Specialist dispatch during Pre-Initiation; reject forged or stale dispatch attempts at runtime with a governance-stage explanation.
- Clarify the mandatory project lifecycle stages, readiness gates, single package approval, separate execution authorisation, task readiness validation, progress reporting and change control in the Main Agent role prompt.
- Add routing regression tests for multi-turn project initiation continuity.

## [2.13.1.2] - 2026-12-10

### Fixed
- Context-aware standalone affirmative approval: short replies such as “yes” are treated as formal approval only when the immediately preceding Assistant message explicitly requested Proposal/Initiation approval.
- Main Agent mutation claims now require actual backend tool/service success or verified persisted evidence; prose SQL and placeholder IDs are explicitly non-evidence.

### Added
- Safe test-data reset command that creates a consistent SQLite backup and clears business/test records while preserving Agent and Tool configuration.

## [2.15.0.1] - 2026-12-11

### Fixed
- Added built-in capability and task-type defaults for the standard Specialist team so clean installations expose the tools required by each role without manual permission setup.
- Split Excel workbook creation and inspection registration so read-only QA Agents cannot create or overwrite workbooks.
- Expanded Data Analyst, Excel Specialist and QA Agent role instructions with explicit tool-use, evidence and completion-report requirements.

### Added
- Added a 20-row sample sales dataset, acceptance criteria and expected category summary.
- Added deterministic registered-tool-chain and project-worker end-to-end regression tests. These validate backend orchestration and local file tools without claiming live Ollama inference.
