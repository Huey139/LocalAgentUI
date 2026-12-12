# V2.11.1.4 — Conversation Intelligence & Project Discovery Governance

## Summary

V2.11.1.4 introduces a Hybrid Conversation Intent Router and an independent persisted Project Discovery workflow. Broad new-project requests are routed to Discovery rather than directly exposing Proposal and Initiation Package tools.

## Implemented

- Six conversation intent categories and route confidence/reason metadata.
- Separate Discovery records and per-Chat workflow state.
- Backend-created Discovery records for recognised new-project intent.
- Discovery draft updates, explicit user confirmation records and readiness validation.
- Candidate-only access to global resources; explicit user selection is required.
- CSV profiling for selected resources, including business-date range detection and sampled quality indicators.
- Proposal-to-Discovery linkage and backend readiness checks.
- Public Proposal API gate requiring a ready Discovery.
- Existing Project inquiry intent activates read-only Project management capabilities.
- Explicit cross-Chat Discovery search and resume.
- Duplicate tool-call protection, per-turn tool invocation budget and checkpoint-based fallback response.

## Database

Migration v017 adds:
- `sys_project_discoveries`
- `sys_conversation_workflows`
- `sys_workflow_checkpoints`
- `sys_project_proposals.discovery_id`

## Verification

- Backend regression suite: 191 tests passed.
- Fresh database bootstrap: schema v17, 60 tables, integrity validation passed.
- Python compilation: passed.
- Frontend production build: not run; frontend dependencies (`node_modules`) were not present in the source environment.

## Known limitations

- Detailed data profiling currently supports CSV only; Excel and database profiling are not included.
- Intent routing remains advisory and heuristic; persisted backend workflow state is authoritative.
- Tool-call checkpoints are persisted, but full automatic replay of arbitrary interrupted tool sequences is not implemented.
