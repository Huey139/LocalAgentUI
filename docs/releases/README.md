- V2.10.8.2 — Streaming Message Persistence Fix (`V2.10.8.2.md`)
# Release Notes

This directory contains selected release-specific implementation notes. For the chronological user-visible change history, see the root [CHANGELOG](../../CHANGELOG.md).

## Current release

- **V2.10.8.1** — native Ollama chat requests now enforce the saved `num_ctx` during inference and verify the live runner after completion. See [V2.10.8.1 release note](V2.10.8.1.md).
- **V2.10.8.0** — centralized Structured JSON Logging, context propagation, log routing and rotation. See [V2.10.8.0 release note](V2.10.8.0.md).
- **V2.9.1** — embedded Project Chat and completed five Project tabs. See [V2.9.1 release note](V2_9_1_EMBEDDED_PROJECT_CHAT.md).
- **V2.9.0** — Project Workspace foundation. See [V2.9.0 release note](V2_9_0_PROJECT_WORKSPACE_FOUNDATION.md).
- **V2.8.8** — project-initiation routing improvements. See the root [Changelog](../../CHANGELOG.md) for the exact fixes and tests.

## Selected release notes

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
