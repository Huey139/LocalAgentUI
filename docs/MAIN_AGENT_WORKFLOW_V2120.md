# Main Agent Workflow & Context Architecture — V2.12.0

## Scope

V2.12.0 strengthens the pre-authorization project initiation path. It does not replace the eight-stage Project Lifecycle, authorize a Project, approve a Proposal, or introduce autonomous Specialist execution.

## Implemented components

1. `backend/services/project_initiation_controller.py`
   - Persistent nine-stage Discovery workflow.
   - Idempotent stage completion and checkpoint payloads.
   - Workflow run status, current stage, attempts, errors and event history.
   - Evidence-based synchronization from the persisted Discovery record.
2. Database migration `v019_discovery_workflow_controller.py`
   - `sys_discovery_workflow_runs`
   - `sys_discovery_workflow_stages`
   - `sys_discovery_workflow_events`
   - `semantic_status` on the existing decision registry, preserving legacy `decision_status` compatibility.
   - Structured `planning_json` and `team_recommendation_json` fields on Discovery so planning completion is evidence-based.
3. Decision registry semantic states
   - `CONFIRMED`
   - `DELEGATED_TO_ANALYSIS_TEAM`
   - `PENDING_USER_INPUT`
   - `NOT_APPLICABLE`
   - `CONFLICTED`
   - `PROPOSED`
   - `SUPERSEDED`
4. Context management
   - Structured and bounded Discovery context for P5.
   - Minimal recovery prompt retaining P0/P1/P2/P3/P4/P5/P6 layers and the current request while omitting chat history from that inference only.
5. Routing and integration
   - New Discovery records automatically receive a workflow run.
   - Workflow evidence is synchronized before inference and after relevant Discovery tool operations.
   - Active Discovery turns explicitly use governed tool-query routing when tools are registered.
   - Read-only workflow inspection endpoint: `GET /api/discoveries/{discovery_id}/workflow`.

## Discovery stage sequence

1. `request_understanding`
2. `business_context_analysis`
3. `resource_discovery`
4. `resource_assessment`
5. `requirement_analysis`
6. `feasibility_assessment`
7. `planning_team_recommendation`
8. `discovery_validation`
9. `proposal_preparation`

A stage is synchronized as completed only when the corresponding evidence exists in the persisted Discovery record. This synchronization does not infer user consent, mark Discovery ready, or create/approve a Proposal or Project.

## Governance invariants

- Discovery is not a Proposal or a formal Project.
- Proposal preparation is not Proposal approval.
- Formal Project creation remains behind the existing approval endpoint.
- Project execution authorization remains a separate gate.
- Existing P1–P6 prompt layering and the eight-stage Project Lifecycle are retained.

## API

`GET /api/discoveries/{discovery_id}/workflow` returns the persisted workflow run, ordered stage records and stage input/output checkpoints. `GET /api/discoveries/{discovery_id}/next-action` returns the deterministic next stage/action contract and governance restrictions.

## Validation

- Backend suite: 223 tests passed.
- Python compile check: passed.
- Fresh SQLite bootstrap to schema v19 and integrity check: passed.
- Live Ollama end-to-end test is not included in this build environment; validate against the local Ollama runtime after installation.
- Frontend build was not run because `frontend/node_modules` is absent.

Run backend tests from the repository root:

```bash
python -m unittest discover -s backend -t . -p 'test_*.py'
python -m compileall -q backend
```
