# Project Lifecycle Governance — V2.11.1.3

## Purpose

V2.11.1.3 hardens Pre-Initiation governance. A Proposal remains a discussion object until a complete Initiation Package has been saved as a Draft, validated by the backend, submitted for one Product Owner decision and formally approved. Formal approval still does not authorise execution.

## Package preparation and validation

1. Preserve the user's original request in `requirements_traceability.source_request_summary`.
2. Map every confirmed requirement to one or more exact deliverable names in `requirements_traceability.requirements[].covered_by`.
3. Provide non-empty Business, Data and Technical Scope content. Data Scope must identify sources/resources and required fields or data requirements.
4. Assess all three Readiness dimensions: `business`, `data` and `technical`.
5. A Readiness item marked `ready` must include `evidence_refs`; descriptive text is not verifiable evidence. A non-ready item must include a `resolution_plan`; partially ready items may proceed only when they are explicitly non-blocking and `blocking_items` is empty.
6. Evidence references, when supplied, must resolve to persisted records:
   - `resource`: a Resource Registry record with `access_status=available` and `inspection_status=inspected`; Data Readiness marked `ready` additionally requires a dataset with a non-empty schema and at least one row.
   - `execution_evidence`: a successful `sys_execution_evidence` record with a non-empty result payload.
7. Overall `ready` requires all three dimensions to be `ready` and a verified dataset reference. Overall `partially_ready` requires at least one non-ready dimension, and each non-ready item must state a `resolution_plan`. Blocked items or any `blocking_items` prevent submission.

## Draft / Ready / Submission / Approval

- `save_project_initiation_package` persists a Draft. Incomplete or invalid drafts are retained with backend validation errors; saving does not imply readiness.
- `validate_project_initiation_package` performs backend validation. Only a successful result changes the package to `ready_for_approval`.
- `submit_project_initiation_package` revalidates the package and creates one approval request tied to the exact package ID and version.
- Formal approval verifies the pending approval request and its package ID/version before creating the Project and immutable Baseline.
- Proposal-only legacy formal approval is disabled. Existing Proposal drafts without an Initiation Package must complete the new package workflow before formal approval.
- A submitted package remains locked. A requested revision creates a new package version.

## Dates

Use relative durations or leave dates unset unless the user explicitly supplied fixed dates. Past dates are rejected unless `timeline.historical_project=true`. `timeline.end_date` cannot precede `timeline.start_date`.

## Pre-Initiation read-only support

`list_preinit_data_resources` exposes registered dataset metadata for planning. It does not inspect raw rows, certify data quality or establish full date coverage. Ordinary Specialist Dispatch remains disabled during Pre-Initiation; this release does not introduce a separate readiness-specialist execution lane. Any deeper data checks must remain explicitly bounded and must not be reported as project execution.

## Lifecycle invariants retained

- One Product Owner decision covers the complete Initiation Package.
- Formal Project Approval creates the Project and approved Baseline.
- Execution Authorisation remains a separate gate.
- Task readiness validation remains required before project task dispatch.
- Material baseline changes require a Change Request and Product Owner confirmation.

## Compatibility and migrations

No database migration is required; the implementation uses the existing Proposal, Initiation Package, Resource Registry and execution-evidence tables. The intentional compatibility change is that a Proposal without a submitted Initiation Package can no longer be formally approved through the legacy endpoint.
