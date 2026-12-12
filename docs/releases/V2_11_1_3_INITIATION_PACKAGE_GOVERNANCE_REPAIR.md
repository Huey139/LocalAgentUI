# V2.11.1.3 — Initiation Package Governance Repair

## Fixed

- Added backend-verifiable Readiness Evidence references to persisted Resource Registry and successful execution-evidence records.
- Required all three Readiness dimensions to be assessed; `ready` now requires all dimensions to be ready, while partial readiness requires explicit resolution plans.
- Strengthened Business, Data and Technical Scope completeness checks.
- Added original-request preservation and requirement-to-deliverable traceability to the Initiation Package.
- Split package persistence from validation: save creates a Draft; a dedicated backend validation operation marks it ready for approval.
- Added a chat-card validation action and surfaced backend validation errors in the package card.
- Formal Project Approval now requires a matching pending approval request for the exact Initiation Package ID and version. The legacy Proposal-only approval path is blocked.
- Added dynamic date validation: reject past dates unless the project is explicitly historical; validate date ordering.
- Added read-only Pre-Initiation dataset registry discovery. Ordinary Specialist Dispatch remains blocked during Pre-Initiation.
- Corrected the Proposal draft card label so a draft is not presented as Product Owner approval review.

## Tests

- Full backend regression suite: 166 tests passed.
- Focused initiation, proposal lifecycle, project routing, conversation continuity and prompt tests passed.
- Frontend build was not run because `frontend/node_modules` is not included in the source package.

## Known limitation

Pre-Initiation resource discovery returns registry metadata only. It does not inspect raw dataset rows or certify full data coverage. A separate bounded readiness-specialist lane remains deferred; this release does not expose ordinary Specialist Dispatch before approval.
