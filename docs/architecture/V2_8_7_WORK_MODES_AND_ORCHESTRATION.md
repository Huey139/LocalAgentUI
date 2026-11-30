# V2.8.7 — Work Modes and Main Agent Orchestration

## Work modes

LocalAgentUI supports three per-turn work modes in a single Chat:

1. **Chat** — ordinary conversation, explanation, brainstorming and confirmation. No Project binding is required.
2. **Temporary Task** — a bounded, one-off lookup or operation such as SQL, file inspection, calculation or web search. It may use a registered Tool or temporary Specialist delegation but must not create formal Project records by default.
3. **Project** — project initiation, Proposal and planning, formal governance, task management and authorised Project execution.

The mode is selected for each turn. An existing Project binding is context, not a command to route every turn through Project governance.

## Project lifecycle

Project work follows: Initiation and requirements → Proposal and Team Plan → Product Owner approval → formal Project setup → milestones/tasks/dependencies/assignments → authorised execution → review and acceptance. Planning and proposed staffing do not themselves authorise execution.

## Sequential Specialist execution

The Specialist dispatcher enforces a process-wide concurrency limit of one. Calls from different Chats share the same lock. A call waiting for the lock is queued; execution begins only after the preceding Specialist call returns. Main Agent must review each result before dispatching dependent work.

This release's dispatcher lock is an in-process serialization boundary. A durable, restart-safe queue with persisted READY/RUNNING/REVIEW/COMPLETED/FAILED states is a separate follow-up implementation; the current lock does not claim persistence across process restarts.

## Context and memory boundaries

- Context is the information needed for the current invocation.
- Conversation history and rolling summaries preserve continuity; compaction must not delete source messages.
- Durable memory is selectively retrieved information intended for future turns.
- The current local timestamp, work mode and explicit Chat/Project/Task identifiers are supplied as bounded runtime context. A Project ID is never inferred from recency or unrelated Chats.

## Execution truthfulness

Intent classification is not permission. Dispatch is not execution. Execution is not review. A task is complete only after the runtime returns an actual result and Main Agent verifies it against the task's acceptance criteria. Failed or empty results must be reported as such.
