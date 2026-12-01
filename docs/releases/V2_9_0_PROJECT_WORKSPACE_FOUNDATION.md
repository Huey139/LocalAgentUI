# V2.9.0 — Project Workspace Foundation

## Scope delivered

- Project list now exposes task count, completed task count, distinct assigned team members, and associated Chat count.
- A Project Workspace section is available from each Project detail view.
- Project Chat list shows each Chat's title, message count, and last update time.
- Opening a Project restores its last-opened Chat. If no last-opened Chat is recorded, the most recently updated Project Chat is used. If the Project has no Chat, the explicit New Chat action creates one.
- Project workspace navigation state is stored separately in `sys_project_workspace_state`; Chat and Message records remain in their existing tables.
- Project Chats can be pinned, renamed, and deleted from the Project Workspace list. Pinned Chats sort ahead of unpinned Chats. Deleting a Chat clears any matching last-opened pointer.
- Migration V009 adds the state table and project Chat lookup index without deleting or rewriting existing records.

## Existing behaviour retained

- A Chat may be associated with one Project through `sys_chats.project_id`, or remain an ordinary Chat with a NULL project_id.
- Each Chat keeps its own message history.
- Existing Project Prompt, Tasks, Team Plan, approval and execution-governance APIs remain unchanged.
- Project deletion follows the existing database relationships. Workspace-state rows are removed with their owning Project; Chat foreign-key behaviour remains unchanged.

## Not included in 2.9.0

- In-workspace embedded message composer and transcript rendering; selecting a Chat opens the existing Chat view.
- Full relocation of Overview, Tasks, Team, and Project Prompt into independent tab panels. The tabs are navigation scaffolding; current detail sections remain below.
- Rich project progress aggregation beyond task counts.

## Verification

- Backend test suite: 133 passed, 4 subtests passed.
- Upgrade test against a copy of the supplied V2.8.8 database: schema 8 → 9; Project count 1 → 1; Chat count 3 → 3; SQLite integrity check `ok`. The supplied source database was not modified.
- Frontend `App.jsx` JSX syntax/transpilation check passed using the installed TypeScript compiler.
- Frontend production build could not be completed in the Linux packaging environment because the uploaded macOS `node_modules` tree lacks the Linux Rolldown native binding. Run `npm install` in `frontend/` on the target macOS machine, then `npm run build`.

## Follow-on V2.9 increments

- **2.9.1:** Embedded Project Chat window, selection restoration, and independent Chat lifecycle UX.
- **2.9.2:** Complete Chat management polish, including safer deletion/restore affordances and keyboard/navigation improvements.
- **2.9.3:** Project progress and Task/Team metrics, including milestone-aware progress.
- **2.9.4:** Project Memory and Context retrieval integrated consistently across Project Chats.
- **2.9.5:** Full regression, migration upgrade testing, accessibility, responsive UI, and release hardening.

These are roadmap items, not claims of completed functionality in 2.9.0.
