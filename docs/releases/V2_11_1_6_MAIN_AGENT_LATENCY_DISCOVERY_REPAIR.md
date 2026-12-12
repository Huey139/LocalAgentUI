# V2.11.1.6 — Main Agent Latency and Discovery Resource Repair

## Scope
This patch addresses the long waits observed in the 2026-12-07 Main Agent logs. It does not change the configured model unloading policy.

## Changes
- Conversation Compaction now uses one bounded 60-second request instead of two 240-second attempts.
- A failed Compaction places the Chat in a configurable cooldown (`LOCAL_AGENT_COMPACTION_FAILURE_COOLDOWN_SECONDS`, default 600 seconds). Both normal and forced Compaction respect the cooldown. The original message history remains untouched.
- After two failures of the same tool in a turn, further retries are blocked; one recovery attempt remains available after an authoritative lookup.
- Discovery candidate listing requested as `file` includes CSV resources registered under the `dataset` type.
- Discovery selection accepts an exact registered filename/source path for compatibility, resolves it to the real `resource_id`, and still requires explicit user selection language.
- Tool descriptions direct Main Agent to list candidates first and use the exact returned resource ID.

## Validation
- New regression coverage: bounded Compaction timeout/cooldown, preserving chat history, CSV dataset candidate visibility, and filename resolution.
- Existing model unload-on-turn-completion behavior is retained.
