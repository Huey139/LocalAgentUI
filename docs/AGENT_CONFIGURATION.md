# Agent Configuration — V2.13.2.4

## Single source of runtime configuration

All Agent-facing modules resolve the workspace through `backend/agent_config_paths.py`.
The authoritative runtime files are stored under:

```text
$AGENT_WORKSPACE/.agent_state/
├── specialist_agents.json   # Specialist identity settings, model, enablement, permissions
├── main_agent_config.json   # Main Agent model selection
└── tools.json               # User-managed tool registry
```

When `AGENT_WORKSPACE` is not set, the workspace defaults to `~/AgentWorkspace`.

The following modules now use the same path helpers:

- Agent Management API (`backend/main.py`)
- Team planning (`backend/team_orchestration_api.py`)
- Project task dispatcher (`backend/orchestration/project_orchestrator.py`)
- Agent Registry default constructor (`backend/agents/agent_registry.py`)
- Agent runtime and project prompt storage

Do not create a second `specialist_agents.json` in the source tree. Do not configure a separate registry path in an individual module.

## Role prompt ownership

`backend/prompts/roles/*.md` is the canonical source for predefined role instructions. `main_agent.md` is reserved for Main Agent and is not exposed as a Specialist. The runtime JSON stores owner-managed overrides and model/permission settings; it should not duplicate the role files unless an intentional override is required.

Current predefined Specialist IDs:

- `data_analyst`
- `developer`
- `excel_specialist`
- `file_manager`
- `qa_agent`
- `research_agent`
- `sql_agent`

Each ID must match its role Markdown filename. Agent display names are unique (case-insensitive, whitespace-normalized). `Main Agent` is reserved. On loading an older runtime file, duplicate custom entries are pruned deterministically: predefined Agents take priority, and the first custom entry wins among custom duplicates. The original JSON is backed up as `specialist_agents.json.pre-dedupe.bak` before cleanup.

## Database identity mapping

`sys_agents` is not a second runtime prompt registry. It stores stable database identities used by project teams, assignments, task execution history, and activity logs. The `role` field maps to the Specialist ID above. Do not delete these built-in identity rows while project-management tables reference them.

The Excel Specialist identity is now included in the default seed set. Existing databases receive it additively on the next normal database initialization. If older databases contain duplicate built-in rows for the same role, startup consolidates them onto the oldest identity and redirects declared foreign-key references before deleting redundant rows. The built-in seeder now checks by role before inserting, preventing its own repeated initialization from creating another identity. Existing project/task records are preserved.

## Model defaults

Predefined Agents without an explicit model override use `OLLAMA_MODEL` (default: `qwen3:1.7b`). The Excel Specialist and QA Agent retain their existing `qwen3.5:4b` defaults. Confirm the selected model exists in the local Ollama installation before dispatching work; a model value in configuration does not install the model.

## Safe cleanup rules

- Remove a custom Agent through Agent Management so its runtime registry entry is removed cleanly.
- Remove a predefined Agent through Agent Management to permanently delete its role Markdown and runtime override. Existing tombstones from older releases are purged automatically on registry startup.
- Do not manually delete `sys_agents` rows that are referenced by team membership, task assignments, executions, artifacts, or logs.
- Before removing a role Markdown file, search all role IDs, tests, capabilities, tool registrations, and historical records for references.
