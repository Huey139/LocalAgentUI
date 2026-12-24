# Release Notes

The root [CHANGELOG](../../CHANGELOG.md) is the authoritative list of changes for every version. This folder keeps the longer design and implementation notes that were written alongside some versions, merged into one file per major version (oldest note first in each file).

| File | Versions | Topics |
|---|---|---|
| [2.15.md](2.15.md) | 2.15.0.1 | Built-in Specialist team and sample project |
| [2.14.md](2.14.md) | 2.14.0 – 2.14.4 | Autonomous project execution, unified execution workspace, isolated Task contexts, Task-level QA governance |
| [2.13.md](2.13.md) | 2.13.1.2 – 2.13.3 | Approval rules, test-data reset, execution authorisation |
| [2.12.md](2.12.md) | 2.12.0 – 2.12.1 | Main Agent workflow and context architecture, workspace analysis routing |
| [2.11.md](2.11.md) | 2.11.0 – 2.11.4 | Project management architecture, initiation workflow and lifecycle governance, intent routing, prompt optimisation, thinking policy |
| [2.10.md](2.10.md) | 2.10.0 – 2.10.8.7 | Execution runs, workflow runs, structured logging, Ollama `num_ctx` enforcement, project workspace and team formation validation |
| [2.9.md](2.9.md) | 2.9.0 – 2.9.1 | Project workspace and embedded Project chat |
| [2.8.md](2.8.md) | 2.8.0 – 2.8.7 | Context memory foundation, Work Modes and orchestration |
| [2.7.md](2.7.md) | 2.7.4 | Explicit SQL execution and proposal follow-up |
| [2.4.md](2.4.md) | 2.4 – 2.4.1 | Chat action framework, proposal confirmation card |
| [2.2.md](2.2.md) | 2.2 | Core capabilities, agent management, model routing, tool registry, team planning, database schema v2 |
| [2.1.md](2.1.md) | 2.1 | UI and prompt upgrade |

From 2.16 on, design notes are written directly into the CHANGELOG entry ("Why" / "Changed" sections) instead of separate files.

[archive/](archive/) holds older material that is no longer current: the full unmerged changelog for 2.6 – 2.22 (`CHANGELOG_DETAILED_2.6-2.22.md`), early upgrade notes, and in [archive/superseded/](archive/superseded/README.md) the design documents that the current [architecture documents](../architecture/README.md) replaced.

These notes describe the design at the time they were written. Check the current source code before relying on them.
