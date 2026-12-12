# Built-in Agent Team and Sample Project (V2.15.0.1)

## Built-in Specialist defaults

A clean installation now receives the following capability defaults from `AgentRegistry`; no manual tool permission setup is required for these predefined Agents:

| Agent | Default capabilities | Runtime boundary |
|---|---|---|
| Data Analyst | `data_analysis`, `data_cleaning`, `data_export` | Workspace read/write and CSV inspection |
| Excel Specialist | `excel_processing` | Project-scoped workbook creation and inspection |
| QA Agent | `quality_assurance` | Read-only workspace access and workbook inspection; no workbook creation or workspace write |
| File Manager | `workspace_file_management` | Workspace file operations; delete remains unavailable in Specialist runtime |
| Developer | `workspace_file_management`, `data_analysis` | Workspace file operations and read-only data analysis |
| SQL Agent | `data_analysis` | Read-only SQL access |
| Research Agent | No live web-search capability by default | Research role instructions only; web search remains unavailable until a real Specialist web-search provider is implemented |

Main Agent remains the project/team coordinator and does not receive Specialist file-write permissions through this capability map.

Owner-managed `specialist_agents.json` overrides remain supported. Explicit `denied_tools` always override inherited capability grants.

## Included sample project

`examples/sample_excel_project/` contains a synthetic 20-row sales dataset and acceptance criteria. The expected category totals are included for independent comparison.

## Deterministic end-to-end verification

Run from the repository root:

```bash
python -m pytest backend/tests/test_builtin_agent_team_defaults_v2151.py backend/tests/test_sample_project_execution_e2e_v2151.py -q
python scripts/run_sample_project_e2e.py
```

The project-worker test exercises the real database-backed execution start, background worker, task assignment, task/job/execution state transitions, registered workspace/Excel tools, file creation, and independent workbook inspection. Its Specialist dispatcher is a deterministic test substitute; it does **not** invoke Ollama or prove a particular local model's native tool-call behaviour.

The standalone script tests the real registered file and Excel tool handlers in an isolated temporary workspace. It writes a CSV, builds an XLSX, and inspects the workbook. It does not touch the bundled application database or the user's home directory.

## Live model verification boundary

A live Ollama endpoint and the user's configured model are environment-specific. They must be available on the target Mac to verify model loading, native tool-call selection, model context configuration, GPU/CPU execution and keep-alive behaviour. The container verification for this package does not have an Ollama server available; no claim of live Ollama inference is made.
