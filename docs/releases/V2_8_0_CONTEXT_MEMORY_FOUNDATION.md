# LocalAgentUI V2.8.0 — Context & Memory Foundation

## Scope implemented in this build

- Added schema migration V007 for per-request token usage, chat compaction history, chat-scoped memory storage, memory version records, and consolidation job tracking.
- Added manual current-chat compaction at `POST /api/chats/{chat_id}/compact`.
- Manual compaction updates the rolling chat summary and preserves all original chat messages.
- The Context panel can be expanded from the Chat header and includes a manual compaction action, summary version, and before/after estimated token counts.
- Request context reports include estimated input tokens. If the Ollama OpenAI-compatible response contains a `usage` object, actual prompt/completion token counts are captured and persisted; otherwise the estimate is explicitly marked as estimated.
- Cross-chat retrieval is skipped for ordinary requests and is triggered by explicit historical-memory references, continuation requests, or explicit project-context references.
- Prompt architecture remains P0–P6 plus P0.5. Multi-question decomposition remains deferred.

## Important limitations

This is the first V2.8.0 foundation build, not the completion of every item in the V2.8 architecture plan.

- Model-specific tokenizer integration is not included; estimates remain approximate when Ollama does not return usage statistics.
- Automatic discovery/configuration of the effective Ollama `num_ctx` and a user-editable runtime/application token budget UI are not yet implemented.
- Memory storage tables for Chat scope, versions, and consolidation jobs are introduced, but full Chat Memory retrieval and threshold-triggered consolidation execution are not yet implemented.
- Context recovery remains based on the existing summary/overflow path; a full staged recovery controller is not yet implemented.
- The frontend production build could not be validated in this packaging environment because the uploaded `node_modules` tree lacks the Linux Rolldown optional native binding. Reinstall dependencies on the target macOS machine before building.
- No live Ollama end-to-end test was run.

## Database safety

- Schema V007 is incremental and does not reset or replace user data.
- Original chat messages are not deleted by manual compaction.
- Back up the local SQLite database before first startup with this version.
