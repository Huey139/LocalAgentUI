- V2.10.8.5 — Chat-Driven Project Team Planning (`V2.10.8.5.md`)
- V2.10.8.4 — Project Detail Loading and Team Formation State Fixes (`V2.10.8.4.md`)
- V2.10.8.2 — Streaming Message Persistence Fix (`V2.10.8.2.md`)
# Release Notes

This directory contains selected release-specific implementation notes. For the chronological user-visible change history, see the root [CHANGELOG](../../CHANGELOG.md).

## Current release

- **V2.16.0.0** — Conversational Project Delivery Loop & UI Polish: confirm-card Project creation, outcome notices with deliverables and folder/resume actions, live execution state for the Main Agent, QA robustness fixes and navigation/Chat UI polish. See the root [CHANGELOG](../../CHANGELOG.md).

- **V2.14.2.0** — Main Agent Orchestration & Isolated Task Execution Contexts: separates the Main Agent project context from durable per-Task Specialist jobs, transcripts, artifacts and checkpoints. See [V2.14.2.0 release note](V2.14.2.0.md).

- **V2.14.1.0** — Unified Project Execution Workspace & Async Dispatch: merges Task and Execution into one operational page, exposes persisted Specialist assignments, and moves long-running dispatch into a background worker. See [V2.14.1.0 release note](V2.14.1.0.md).

- **V2.14.0.0** — Conversational Autonomous Project Execution: an explicit start command triggers initial Task Plan creation, automatic approval of only the initial baseline, readiness-aware planning and routine assignment/dispatch without redundant approval prompts. See [V2.14.0.0 release note](V2.14.0.0.md).

- **V2.13.2.5** — Proposal-optional Project Initiation: removes Proposal-ID and Initiation-Package prerequisites from ordinary Project creation while preserving explicit Product Owner authorization and separate Execution authorization. See the root [CHANGELOG](../../CHANGELOG.md).

- **V2.11.0** — Project Management architecture foundation: V015 Project Scope Versioning, approval lifecycle, immutable approved snapshots and Data Scope provenance. See [V2.11.0 release note](V2.11.0.md).

- **V2.10.8.5** — Chat-driven Project Team Planning now invokes the persisted Team Planning service instead of returning an unverified text-only staffing suggestion. See [V2.10.8.5 release note](V2.10.8.5.md).

- **V2.10.8.1** — native Ollama chat requests now enforce the saved `num_ctx` during inference and verify the live runner after completion. See [V2.10.8.1 release note](V2.10.8.1.md).
- **V2.10.8.0** — centralized Structured JSON Logging, context propagation, log routing and rotation. See [V2.10.8.0 release note](V2.10.8.0.md).
- **V2.9.1** — embedded Project Chat and completed five Project tabs. See [V2.9.1 release note](V2_9_1_EMBEDDED_PROJECT_CHAT.md).
- **V2.9.0** — Project Workspace foundation. See [V2.9.0 release note](V2_9_0_PROJECT_WORKSPACE_FOUNDATION.md).
- **V2.8.8** — project-initiation routing improvements. See the root [Changelog](../../CHANGELOG.md) for the exact fixes and tests.

## Selected release notes
- [V2.14.2.0 — Main Agent Orchestration & Isolated Task Execution Contexts](V2.14.2.0.md)

- [V2.14.1.0 — Unified Project Execution Workspace & Async Dispatch](V2.14.1.0.md)
- [V2.14.0.0 — Conversational Autonomous Project Execution](V2.14.0.0.md)

- [V2.11.0 — Project Management Architecture Foundation](V2.11.0.md)

- [V2.10.8.5 — Chat-Driven Project Team Planning](V2.10.8.5.md)

- [V2.10.8.1 — Enforce Runtime Context on Native Ollama Chat](V2.10.8.1.md)
- [V2.10.8.0 — Centralized Structured JSON Logging](V2.10.8.0.md)
- [V2.9.1 — Embedded Project Chat and Complete Project Tabs](V2_9_1_EMBEDDED_PROJECT_CHAT.md)
- [V2.9.0 — Project Workspace Foundation](V2_9_0_PROJECT_WORKSPACE_FOUNDATION.md)

- [V2.8.7 — Work Modes and Main Agent Orchestration](../architecture/V2_8_7_WORK_MODES_AND_ORCHESTRATION.md)
- [V2.8.0 — Context & Memory Foundation](V2_8_0_CONTEXT_MEMORY_FOUNDATION.md)
- [V2.7.4 — Explicit SQL Execution & Proposal Follow-up Routing](V2_7_4_EXPLICIT_SQL_AND_PROPOSAL_FOLLOW_UP.md)

Earlier architecture and feature notes are retained in this directory. Some historical notes describe intermediate implementation states; use them as release snapshots, not as a description of the complete current implementation.

## Documentation responsibilities

- Root `README.md` and `README_CN.md` introduce the product, current capabilities, architecture, requirements and setup.
- `docs/architecture/` describes logical architecture and current code responsibilities.
- `docs/CONVERSATION_MEMORY.md` describes Chat history, summaries, Memory and context assembly.
- `CHANGELOG.md` records version-by-version user-visible changes.
- Files in this directory provide selected release scope, verification details and known limitations.

The V2.8.8 Prompt, Context and Memory documentation is aligned in:
- [Prompt Architecture](../architecture/PROMPT_ARCHITECTURE.md)
- [Conversation History, Context and Memory](../CONVERSATION_MEMORY.md)
- [Architecture Overview](../architecture/README.md)
