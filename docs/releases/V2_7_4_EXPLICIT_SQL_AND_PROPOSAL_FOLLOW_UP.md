# V2.7.4 — Explicit SQL Execution & Proposal Follow-up Routing

## Release purpose

This patch release fixes two Main Agent routing and evidence problems: explicitly supplied read-only SQL must execute against SQLite and return real rows, and user replies that provide Proposal details must be recognised as fulfilment of the Assistant's preceding request.

## Delivered

### 1. Deterministic explicit read-only SQL execution

- Recognises a single explicitly supplied read-oriented SQL statement.
- Routes execution through the registered `sqlite_query` handler before Main Agent synthesis.
- Passes the actual query result rows and row count into current-turn database evidence.
- Records the SQL execution in execution evidence.
- Retains the SQLite authorizer as the enforcement boundary; parsing and statement validation do not replace database-level read-only enforcement.
- Does not enable arbitrary SQL writes through this path.

### 2. Proposal follow-up routing

- Detects when the previous Assistant turn explicitly requested missing Proposal information.
- Recognises structured details in the user's next turn, such as project name, scope, deliverables and timeline.
- Makes `prepare_project_proposal` available for that follow-up request.
- Saves a Proposal discussion draft rather than silently creating or formally approving a Project.
- Adds prompt guidance to prevent the Main Agent from incorrectly claiming that the Proposal tool is unavailable.

### 3. Regression coverage

- Added tests for explicit SQL execution and query extraction.
- Added tests for conversational Proposal-detail follow-ups and tool availability.

## Verification

- Backend unit test suite: **98 tests passed**.
- An isolated temporary SQLite integration smoke test verified that the explicit SQL path executes a read-only query and returns actual result rows.
- The tests do not constitute a live Ollama end-to-end test.
- No frontend UI changes are included in this release.

## Scope and limitations

- SQL execution remains read-only and is limited to the supported single-statement path.
- Proposal follow-up handling prepares or revises a discussion draft; it does not bypass the separate formal approval and Project lifecycle.
- This release does not introduce the proposed Memory Lifecycle Management or expanded Token Monitor/Context Budget settings. Those are planned for a later release.

## Upgrade notes

Use the existing project startup procedure. Do not replace or delete the user's local SQLite database as part of a source-code update. Back up local data before performing any independent database maintenance.
