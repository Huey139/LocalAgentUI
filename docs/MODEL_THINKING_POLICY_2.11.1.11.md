# Model Thinking Policy — V2.11.1.11

## Purpose

Prevent hidden Qwen Thinking output from consuming the Main Agent generation budget before a required Tool Call or user-facing Content is produced.

## Main Agent policy

- `auto` (default): tool-selection iterations use `think=false`; complex synthesis may use Thinking after a Tool result is present, or for a complex direct response when no Tool schema is available.
- `on`: force Thinking on for every Main Agent inference iteration.
- `off`: force Thinking off for every Main Agent inference iteration.

Set `LOCAL_AGENT_MAIN_THINK_MODE` to `auto`, `on`, or `off`. Invalid values fall through to the non-thinking-safe auto branch.

## Empty response recovery

If a response contains neither Content nor Tool Calls while Thinking was enabled, the Main Agent retries once with Thinking disabled and the same message history. It does not append an empty assistant message or synthetic user message. If the retry also has no usable output, the turn ends with an explicit failure message and logs the finish reason and character counts.

## Data handling

Thinking text is not emitted to the frontend, persisted as conversation content, or retained in payload logs. Runtime diagnostics retain only its character count. Content and structured Tool Calls remain available to the normal orchestration pipeline.

## Conversation summaries

Rolling summaries run with Thinking disabled and `num_predict=1024` to keep compaction bounded. If compaction times out, the existing fallback preserves original messages in SQLite and proceeds with the recent-history policy.

## Compatibility

The native Ollama `/api/chat` request uses top-level `think`, not `options.think`. The six-layer Prompt architecture, Runtime Context configuration, lifecycle governance and approval rules are unchanged.
