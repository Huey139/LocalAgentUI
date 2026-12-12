# V2.11.1.8 — Execution Routing & Timeout Diagnostics

Date: 2026-12-08

## Problem addressed
The Sales Analysis project request was routed inconsistently: the conversation workflow classifier selected `general_conversation`, while the capability router independently enabled project management tools. The Main Agent then remained active for an extended period and eventually failed with an HTTPX streaming read timeout. Existing logs did not identify the last completed execution stage or individual tool duration.

## Changes
1. Added “建立项目” and related wording to new-project Discovery recognition.
2. Synchronous tool handlers now execute in worker threads instead of blocking the event loop.
3. Added per-tool timeout (`LOCAL_AGENT_TOOL_TIMEOUT_SECONDS`, default 120 seconds) and structured start/completion/timeout logs.
4. Added model-inference stage timing and estimated input-token diagnostics.
5. Added Ollama stream progress logs (chunk count, generated characters, elapsed time, usage).
6. Added bounded Main Agent generation (`LOCAL_AGENT_MAIN_MAX_OUTPUT_TOKENS`, default 2048) to prevent an unbounded single response from monopolising a turn.

## Configuration
- `LOCAL_AGENT_TOOL_TIMEOUT_SECONDS=120`
- `LOCAL_AGENT_MAIN_MAX_OUTPUT_TOKENS=2048`

Both values can be overridden in the local environment. Tool timeout applies to the awaited tool operation. For synchronous tools, cancellation of the awaiting coroutine cannot forcibly terminate a worker thread already executing; tools with external side effects should therefore be idempotent or expose their own cancellation mechanism.

## Preserved behaviour
- No change to configured Ollama `num_ctx`.
- No change to model unload-after-turn policy.
- No deletion of original chat history or persisted tool results.

## Validation
Focused tests cover new-project wording, asynchronous tool handling, event-loop responsiveness, Ollama streaming, and chat streaming. Full backend test results are recorded in the release handoff.
