# LocalAgentUI V2.11.1.5 — Context Budget & CSV Reliability

## Fixed
- Excluded the active user turn from rolling-compaction history estimates because it is supplied separately as the current request. This prevents double-counting the active turn and its attachment snapshot.
- Added one bounded retry for compaction read timeouts.
- Added an explicitly disclosed last-resort context fallback that retains the current request and recent messages. Older messages remain intact in SQLite and are reported as omitted from that model call; no stored history is deleted.
- Replaced raw CSV context injection with a structured profile containing row/column counts, column-level missingness, bounded numeric/date observations and up to eight sample rows. Full source data remains available for on-demand data inspection.
- Separated P5 Session/Task Context from P4 Project Context in the Context breakdown. A no-project P4 placeholder is not counted as an active Project Prompt.

## Validation
- Regression tests cover CSV profile injection and P4/P5 classification.
- Full backend test and fresh database bootstrap results are recorded in the release handoff.
- Frontend build status is recorded in the release handoff.

## Notes
- Token counts remain estimates, not tokenizer-exact counts. Tool schema tokens and attachment profile tokens are reported as explicit categories where currently measurable; fields not independently measurable are returned as zero rather than fabricated.
- Compaction never deletes original Chat messages.

## Executed checks
- Backend unittest suite: 194 tests passed.
- `python -m compileall -q backend`: passed.
- Fresh database bootstrap: passed (`schema v17`, 60 tables).
- ZIP integrity: passed.
- Frontend production build: not run because `frontend/node_modules` is absent in this environment.
