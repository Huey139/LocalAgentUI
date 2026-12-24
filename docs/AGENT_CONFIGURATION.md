# Agent configuration

Agents are set up on the **Agents** page. This page explains where those settings live and the rules that keep them consistent. What each Agent does and how capabilities turn into tools is in [Agents and tools](architecture/AGENTS_AND_TOOLS.md).

## The team

| ID | Role |
|---|---|
| `main_agent` | talks to you, answers directly, delegates or starts a project; not a Specialist |
| `data_analyst` | analysis, regression, forecasting, charts |
| `developer` | code and scripts |
| `excel_specialist` | workbooks |
| `file_manager` | reading, converting, organising and exporting files |
| `research_agent` | web research |
| `sql_agent` | database questions |
| `qa_agent` | reviews finished projects |

Each built-in role's instructions are in `backend/prompts/roles/<id>.md`; the file name is the ID. You can edit a role's instructions on the Prompts page (the edit is stored as an override, the Markdown file stays as shipped), add your own Agents, and switch Agents off. Display names are unique, ignoring case and spacing; "Main Agent" is reserved.

## Model

Each Agent has its own model, chosen from the models Ollama has installed. An Agent with no model chosen uses `OLLAMA_MODEL` (default `qwen3:1.7b`). The model must already be in `ollama list`; the Agents page marks one that is missing. For planning and multi-step Tasks a 4B model such as `qwen3.5:4b` does clearly better than 1.7B; image description needs a model that accepts images.

## Capabilities

An Agent's capabilities decide which tool groups it may use (data analysis, Excel, files, file export, archives, images, web search, database and so on). A capability grants nothing while its tools are switched off or need setup on the Tools page. New capabilities that a version adds to a built-in Agent are granted once, on the first start of that version; if you remove one afterwards it stays removed.

## Where settings are stored

Everything is under `$AGENT_WORKSPACE/.agent_state/` (default `~/AgentWorkspace/.agent_state/`), resolved by `backend/agent_config_paths.py` and nowhere else:

| File | Holds |
|---|---|
| `specialist_agents.json` | Specialists: name, model, enabled, capabilities, custom Agents |
| `main_agent_config.json` | the Main Agent's model |
| `tools.json`, `tool_settings.json` | your API tools; built-in tool group settings |
| `secrets.json` | keys from Keys & connections (owner-only file permissions) |
| `package_requests.json` | Python library requests waiting for approval |
| `ui_settings.json` | interface language and other display settings |
| `ollama_runtime.json`, `context_settings.json` | per-model context window and budgets |

The database table `sys_agents` holds stable identities that projects, Task assignments and logs refer to; it is not a second place to configure Agents.

## Removing an Agent

Remove Agents on the Agents page, not by editing files: that removes the registry entry and, for a built-in role, its Markdown and override together. Do not delete `sys_agents` rows by hand; past projects and logs refer to them.
