# V2.11.1.7 — User-Priority Context and Tool-History Budgeting

## Problem
Short chats could exceed the history budget after tool calls because large tool outputs were replayed in full on subsequent Main Agent requests. The previous estimator budgeted the durable, unbounded tool payload even though the application only needs a bounded historical representation for the next reasoning step.

## Changes
- User messages and assistant narrative messages remain intact in model history.
- Assistant tool-call structures, call IDs, tool names, and matching tool-result IDs remain intact.
- Historical `role=tool` result bodies above the configurable limit are abbreviated for model replay using a prefix/suffix excerpt and an explicit notice.
- Full tool outputs remain unchanged in SQLite. This is a request-context optimization, not destructive history editing.
- The context estimator now measures the replay messages that will actually be sent, rather than the unbounded stored tool-result payloads.
- Added report fields: `tool_results_compacted`, `original_tool_result_tokens`, `replayed_tool_result_tokens`, and `user_messages_preserved`.
- Default per-result replay limit: 900 estimated tokens; configurable through `LOCAL_AGENT_TOOL_RESULT_HISTORY_TOKENS` (minimum 128).
- Existing model unload behaviour and runtime Context settings are unchanged.

## Priority policy
1. Current user request and user-authored conversation messages are preserved.
2. Assistant explanations and decisions are preserved.
3. Tool-call structure is preserved to maintain protocol correctness.
4. Historical tool-result bodies are the first content compacted because the full source remains stored and can be retrieved again through tools.

## Validation
- Focused conversation continuity suite: 28 tests passed.
- Includes a synthetic short conversation with two large tool outputs and verifies user messages remain complete while tool results are compacted.
