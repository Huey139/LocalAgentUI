# V2.11.1.4 — Conversation Intelligence & Project Discovery Governance

## Architecture decisions

- Intent Router: Hybrid. A lightweight deterministic first-stage classifier produces a route candidate; Main Agent performs semantic interpretation and resolves ambiguity. Backend policy remains authoritative.
- Discovery model: Independent persistent `sys_project_discoveries` business object.
- Conversation workflow state is stored separately from Project Lifecycle state.
- Global resources are candidates only. Explicit user selection is required before a Discovery resource is profiled.
- Proposal creation is gated by a Discovery in `ready_for_initiation`.
- Formal Approval and Execution Authorisation remain separate.

## Conversation intents

1. `general_conversation`
2. `existing_project_inquiry`
3. `existing_project_operation`
4. `new_project_discovery`
5. `project_initiation`
6. `project_change_governance`

A broad request such as “I want to do a Sales analysis project” begins Discovery. It must not create a Proposal or Initiation Package in that turn.

## Discovery states

- `open`
- `requirement_discovery`
- `data_source_identification`
- `data_assessment`
- `feasibility_review`
- `awaiting_confirmation`
- `ready_for_initiation`
- `converted_to_proposal`
- `on_hold`
- `abandoned`

Discovery is not required to advance in a rigid linear order. Users may discuss requirements and data sources in any order. State changes are persisted by backend services.

## Data-source policy

Resource lifecycle:

`Registered → Discovered → Selected → Assessed → Accepted for Project`

The current implementation:
- Lists registered resources as candidates only.
- Requires the current user message to name and explicitly select a resource before marking it selected.
- Profiles selected CSV resources using actual file contents.
- Stores assessment evidence separately from model-authored Discovery draft fields.
- Prevents model draft updates from directly writing assessment evidence or setting a resource as selected.

CSV profiling reports full row count, inspected sample size, sampled missing-cell counts, numeric columns and detected date ranges. If the sample limit is reached, the date-range scope is explicitly marked as sampled rows.

Excel and database profiling are not implemented in this release and must not be represented as assessed.

## Initiation readiness gate

A Discovery can be marked `ready_for_initiation` only when backend validation confirms:
- Business objective is present.
- Requirements are non-empty and each has requirement text.
- Expected outputs are non-empty and each has a name or description.
- Data-source decision is recorded with an allowed state.
- Every selected resource has persisted assessment evidence.
- Feasibility has a status and rationale.
- Acceptance criteria are non-empty and each has criterion text.
- The user has explicitly confirmed the `discovery_baseline`.

A Discovery that has no data may still be considered for Initiation if the absence or acquisition plan is explicitly recorded and the feasibility rationale explains the dependency.

## Proposal linkage

`sys_project_proposals.discovery_id` links a Proposal to its originating Discovery. Proposal creation through the Main Agent and public Proposal API requires a Discovery validated as `ready_for_initiation`. The Discovery is then marked `converted_to_proposal`.

## Conversation workflow and recovery

`sys_conversation_workflows` stores the latest route and workflow state for a Chat. A user can interrupt Discovery with a standalone general question; the Discovery record remains available for continuation. Historical Discovery records can be searched and explicitly attached to another Chat.

`sys_workflow_checkpoints` stores checkpoint metadata when the tool-call budget is exhausted. The user receives a useful progress response instead of being asked to repeat the original request.

## New API routes

- `GET /api/chats/{chat_id}/discoveries`
- `GET /api/chats/{chat_id}/workflow`
- `GET /api/discoveries/{discovery_id}`
- `PATCH /api/discoveries/{discovery_id}`
- `POST /api/discoveries/{discovery_id}/validate-initiation`
- `POST /api/discoveries/{discovery_id}/mark-ready`

## Migration

Schema migration v017 adds:
- `sys_project_discoveries`
- `sys_conversation_workflows`
- `sys_workflow_checkpoints`
- `sys_project_proposals.discovery_id`

## Known implementation boundaries

- Detailed profiling currently supports CSV only.
- Database metadata/data profiling and Excel profiling remain future work.
- Cross-Chat resume requires the user to explicitly identify the Discovery by title or ID.
- Router confidence is heuristic and advisory; backend workflow state controls business-object creation.
