# Conversation History and Memory (V2.7.2)

## Storage model

- `sys_chats` stores one row per Chat (title, category, optional Project binding and metadata).
- `sys_chat_messages` stores each message as an ordered row. Messages are isolated by `chat_id` and cascade-delete with their Chat.
- Assistant tool calls are stored in `tool_calls_json`; tool responses are stored as `role='tool'` with `tool_call_id` and `name`.
- `sys_chat_summaries` stores a rolling summary and the last message sequence covered by that summary.
- `sys_memory_items` is the durable store for explicitly curated global or Project-scoped memories. The local API exposes `GET/POST /api/memories` and `DELETE /api/memories/{id}` (archive); retrieval is relevance-filtered and no memory is copied into unrelated Chats by default.

The original `AgentWorkspace/.agent_state/chats.json` is imported once during startup. After a successful import it is renamed to `chats.json.legacy.bak`; the original bytes are retained as a recovery backup. New Chat history is stored in SQLite.

## Request assembly

For each user turn the Backend:

1. Persists the incoming user message before model execution.
2. Loads the current Chat's ordered message history from SQLite.
3. Loads the Chat's rolling summary, if one exists.
4. Optionally retrieves relevant summaries or saved memory items from other Chats. Project-scoped memories are filtered to the current Project; unrelated history is not automatically included.
5. Builds the model request from the six-layer Main Agent System Prompt, the rolling summary, the selected historical messages, and the current request.
6. Preserves assistant `tool_calls` and corresponding `tool` responses in history for later turns.
7. Persists the final assistant response and a context report.

The previous fixed `messages[-16:]` truncation has been removed. All unsummarised history is sent when it fits the configured budget. If it does not fit and safe compaction cannot be completed, the request fails explicitly rather than silently dropping older messages.

## Rolling summary

When a Chat reaches the configured message-count or context-budget threshold, the local LLM is asked to update a factual rolling summary. The summary preserves purpose, decisions, constraints, identifiers, tool outcomes, current state and open items. It covers older messages while a recent tail remains verbatim. Original messages are never deleted by compaction.

## Cross-Chat retrieval

New Chats can retrieve relevant prior Chat summaries, short Chat excerpts and active saved memory items using keyword-based relevance matching. A generic continuation request can retrieve the most recent available prior summary/excerpts. If multiple previous Chats are plausible, the Main Agent is instructed to ask for clarification. This initial implementation uses local SQLite retrieval and does not require an embedding service or vector database.

## Configuration

| Variable | Default | Purpose |
|---|---:|---|
| `LOCAL_AGENT_CONTEXT_BUDGET_TOKENS` | `16384` | Approximate total context budget |
| `LOCAL_AGENT_CONTEXT_RESPONSE_RESERVE_TOKENS` | `2048` | Reserved capacity for model output |
| `LOCAL_AGENT_SUMMARY_TRIGGER_MESSAGES` | `10` | New messages before a rolling summary update |
| `LOCAL_AGENT_SUMMARY_KEEP_RECENT_MESSAGES` | `8` | Recent messages retained verbatim during compaction |

Token counting is a conservative, dependency-free estimate, not the tokenizer for every Ollama model. Adjust the budget to the selected model's actual context window.

## Scope and limitations

- Full history is durable; memory retrieval is selective.
- Cross-Chat retrieval currently uses keyword relevance, not vector embeddings. It is designed to avoid unrelated Chat injection; semantic retrieval can be added later if needed.
- `sys_memory_items` supports global and Project-scoped saved memory, but this release does not automatically convert every conversation into permanent user memory. Rolling Chat summaries are generated automatically; durable memory items should be curated deliberately.
- The Frontend hides internal tool-call and tool-result messages from the visible transcript, while retaining them in the database and replaying them to the model.
