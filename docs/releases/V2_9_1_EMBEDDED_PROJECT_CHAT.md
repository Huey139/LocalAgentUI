# V2.9.1 — Embedded Project Chat and Complete Project Tabs

## Scope delivered

- Replaced the Project Workspace chat preview with a two-pane embedded Chat experience.
- Project Chat selection loads the persisted conversation transcript and remains inside the Project detail view.
- Added a composer that continues the existing Chat through the established message endpoint and request-idempotency mechanism.
- Restores the last-opened Project Chat when opening a Project and persists subsequent selection using the existing workspace-state record.
- Retains project-scoped New, Rename, Pin and Delete operations.
- Preserves Proposal confirmation actions and generated artifact download links in the embedded transcript.
- Completed the five Project tabs by relocating the existing Overview, Tasks, Team and Project Prompt sections into their corresponding tab panels.
- Removed the duplicate Open Project Chat control and redundant Chats heading/description.

## Compatibility and boundaries

- No database migration or schema change.
- No existing Chat or Message records are rewritten or deleted by this release.
- Existing Chat API, Chat Runtime, Main Agent routing, Specialist dispatch, Tool permissions and project governance endpoints are reused.
- No changes to the Project Prompt storage or activation workflow.

## Verification

- Backend Python source compilation: passed.
- Full backend regression suite: 133 passed, 4 parameterized subtests passed.
- Frontend JSX transpilation with the TypeScript JSX parser: passed with zero diagnostics.
- Frontend production build: not run because npm dependency installation timed out in the packaging environment.
