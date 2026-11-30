# LocalAgentUI V2.8.0 — Context & Memory Foundation

> **Historical release note.** This file records the V2.8.0 implementation scope at that point in time. For the consolidated V2.8.8 behaviour and current implementation status, see [Conversation History, Context and Memory](../CONVERSATION_MEMORY.md), [Prompt Architecture](../architecture/PROMPT_ARCHITECTURE.md) and the [Architecture Overview](../architecture/README.md).

## Scope implemented in V2.8.0

- Added schema migration V007 for per-request token usage, chat compaction history, chat-scoped memory storage, memory version records, and consolidation job tracking.
- Added manual current-chat compaction at `POST /api/chats/{chat_id}/compact`.
- Manual compaction updates the rolling chat summary and preserves all original chat messages.
- The Context panel can be expanded from the Chat header and includes a manual compaction action, summary version, and before/after estimated token counts.
- Request context reports include estimated input tokens. If the Ollama OpenAI-compatible response contains a `usage` object, actual prompt/completion token counts are captured and persisted; otherwise the estimate is explicitly marked as estimated.
- Cross-chat retrieval is conditional on explicit historical-memory references, continuation requests, or explicit project-context references.
- Prompt architecture uses P0–P6 plus the additional P0.5 runtime environment block. Multi-question decomposition remains deferred.

## Limitations recorded for the V2.8.0 build

The V2.8.0 foundation introduced database structures and the first runtime paths; it did not complete every planned Context and Memory capability.

- Model-specific tokenizer integration was not included; estimates remained approximate when Ollama did not return usage statistics.
- Chat-scoped Memory storage, Memory version records and consolidation-job tables were introduced, but full Chat Memory retrieval and threshold-triggered consolidation execution were not implemented in that build.
- Context recovery used the existing summary/overflow path; a full staged recovery controller was not implemented.
- No live Ollama end-to-end test was recorded in that release note.

## Database safety

- Schema V007 is incremental and does not reset or replace user data.
- Original chat messages are not deleted by manual compaction.
- Back up the local SQLite database before first startup with the version being installed.
