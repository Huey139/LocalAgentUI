# LocalAgentUI

**A Local AI Workforce Management & Orchestration System**

LocalAgentUI is an experimental, local-first application for organising AI agents as a managed workforce. A Main Agent coordinates work, delegates suitable tasks to Specialist Agents, and uses registered tools under explicit permission and approval rules. The graphical interface brings agent configuration, project workflows, prompt management, execution evidence and local data into one place.

> **Project status: experimental / active development.** LocalAgentUI is primarily developed and tested on macOS. It is a personal software project, not a production-ready enterprise platform. Features, APIs and database schemas may change between releases.

> **Documentation baseline: V2.9.5.** The capability and implementation descriptions in this README are aligned with the V2.9.5 source package.

## What the application does

### Three per-turn work modes

A single Chat can move between three modes as the user's intent changes:

- **Chat** — ordinary conversation, explanation, brainstorming and confirmation. A Project is not required.
- **Temporary Task** — a bounded lookup or operation such as SQL, file inspection, calculation or web search. It may use a registered Tool or temporary Specialist delegation without creating formal Project records by default.
- **Project** — Proposal and project initiation, planning, formal governance, task management and authorised Project-scoped execution.

An existing Project binding supplies context; it does not force every turn into Project workflow. Intent classification is not execution authorisation.

### Main Agent and Specialist orchestration

- The Main Agent coordinates work and may answer directly, use permitted tools, or delegate suitable work to a Specialist Agent.
- Temporary Specialist delegation is separate from formal Project Task execution.
- Project-scoped dispatch remains subject to Project linkage, task validation and execution authorisation.
- Specialist execution is globally limited to one concurrent dispatch within the running backend process. This is an in-process lock, not a durable restart-safe task queue.
- Agent identities, model assignments, capabilities and Tool permissions are managed separately; effective permissions are enforced by the backend.

### Proposals, Projects and workspaces

- Supports Proposal discussion, revision, team planning and formal Project lifecycle workflows.
- Supports direct Project creation when explicitly requested, separately from Proposal drafting and temporary work.
- Connects Chats with business context such as Proposals and Projects.
- Provides Temporary, Project and Global workspaces, an Artifact Registry and execution evidence.

### Project Workspace and embedded Chat

- Project details provide five dedicated tabs: Workspace, Overview, Tasks, Team and Project Prompt.
- Workspace uses a two-pane layout with a project-scoped Chat List and an embedded conversation window; selecting a Chat does not navigate away from the Project.
- Project Chats retain independent histories and support New, Rename, Pin, Delete, history restoration and continued Main Agent conversations.
- The Project Workspace reuses the existing Chat endpoints and persistence model. V2.9.5 adds migration v010 for Task Plan versions, Rolling Planning change logs, formal Teams and Team Members; existing Task and Agent assignment records are retained.

### Task-First Project Management (V2.9.5)

- Task decomposition and dependency analysis precede Resource Analysis, Team Formation and Task Assignment.
- Supports Task Plan snapshots, approval state, Rolling Planning change logs and impact tracking for downstream tasks.
- Adds formal Project Team and Team Member records; Task Assignments can reference a Team Member while retaining legacy Agent assignment compatibility.
- Team formation requires an approved Task Plan and an owner-approved Team Plan. It does not authorize execution.
- Task Plan analysis/version and Team/member APIs are available; the Tasks and Team tabs expose plan review and persisted team membership.

### Prompt, context and memory

- Uses P0–P6 prompt layers, with an additional P0.5 verified runtime snapshot inserted between P0 and P1.
- Stores Chat messages and tool-call traces in SQLite and maintains rolling per-Chat summaries.
- Supports conditional keyword-based retrieval of prior Chat summaries/excerpts and curated Global or current-Project Memory.
- Does not currently provide vector-based semantic retrieval, automatic Chat Memory extraction, a runtime Memory consolidation worker, or a standalone Context Recovery Controller.
- Preserves original Chat messages during summary/compaction; unsummarised history is not silently discarded when the request budget is exceeded.

### Data and tool execution

- Supports explicit read-only SQL requests against the local SQLite database, with backend enforcement and actual query results supplied as execution evidence.
- Supports importing CSV and JSON files into isolated `user_data_*` tables, with guarded create, append and replace modes.
- Provides Chat history lookup tools and optional SerpApi-backed web search.
- Uses Ollama through its OpenAI-compatible chat-completions interface for local model execution.

## Architecture at a glance

1. **Frontend** — React and Vite interface for Chat, Agent Management, Projects, workspaces and Settings.
2. **Backend API and governance** — FastAPI endpoints, lifecycle rules, approval checks, permission enforcement and evidence recording.
3. **Orchestration** — Main Agent routing, planning and Specialist dispatch.
4. **Execution** — Specialist runtimes, registered tools and the Ollama model interface.
5. **Context and persistence** — prompt assembly, runtime/session context, SQLite conversation/business records and filesystem workspaces/artifacts.

See [Architecture Overview](docs/architecture/README.md), [Prompt Architecture](docs/architecture/PROMPT_ARCHITECTURE.md) and [Conversation History, Context and Memory](docs/CONVERSATION_MEMORY.md).

## Technology stack

- Frontend: React, Vite and JavaScript.
- Backend: Python and FastAPI.
- Persistence: SQLite with versioned, additive migrations.
- Local model runtime: Ollama using an OpenAI-compatible API.
- Agent orchestration: Main Agent, configured Specialist Agents, capability/tool registry and backend permission checks.

## Requirements

- macOS is the primary development and test platform.
- Python **3.10 or newer**.
- Node.js **20.19+ or 22.13+ (or 23.5+)** and npm.
- Ollama and at least one compatible local model for LLM features.
- Git is recommended.

SQLite is provided by Python's standard library.

## Quick start (macOS)

1. Install Python, Node.js and Ollama. See the [Installation Guide](docs/INSTALLATION.md).
2. Pull a local model, for example:

   ```bash
   ollama pull qwen3:1.7b
   ```

3. Clone the repository and enter the project directory:

   ```bash
   git clone https://github.com/Huey139/LocalAgentUI.git
   cd LocalAgentUI
   ```

4. Create a local configuration file if you need to override defaults:

   ```bash
   cp .env.example .env
   ```

5. Start the application:

   ```bash
   chmod +x START_LOCAL_AGENT.command
   ./START_LOCAL_AGENT.command
   ```

   The startup script uses the global Python interpreter selected by `PYTHON_BIN` (default: `python3`). It installs backend dependencies when needed and installs frontend dependencies when `frontend/node_modules` is absent. It does not create a project-specific `.venv`.

6. Open `http://127.0.0.1:5173`. The backend API is available at `http://127.0.0.1:8000`, with interactive API documentation at `http://127.0.0.1:8000/docs`.

Stop the application with:

```bash
./STOP_LOCAL_AGENT.command
```

## Configuration and documentation

- [Installation](docs/INSTALLATION.md)
- [Configuration](docs/CONFIGURATION.md)
- [Troubleshooting](docs/TROUBLESHOOTING.md)
- [Architecture Overview](docs/architecture/README.md)
- [Prompt Architecture](docs/architecture/PROMPT_ARCHITECTURE.md)
- [Conversation History, Context and Memory](docs/CONVERSATION_MEMORY.md)
- [Unified Execution and Delegation](docs/UNIFIED_EXECUTION_DELEGATION.md)
- [Release Notes](docs/releases/README.md)
- [Version Changelog](CHANGELOG.md)

## Data, privacy and security

By default, the SQLite database is stored at `data/local_agent.db`. Chat history, summaries and curated Memory items are persisted locally; Agent configuration is stored under `~/AgentWorkspace/.agent_state`. Managed workspaces and shared outputs are stored under the project directory. These locations may contain personal or project data and must not be committed to a public repository.

Local model requests are sent to the configured Ollama endpoint. If optional web search is configured, search queries are sent to SerpApi. Review provider terms before using sensitive information. See [Security Policy](SECURITY.md) and keep `.env`, API keys, local databases, logs and user workspaces out of version control.

## Repository structure

```text
backend/       FastAPI application, Agent runtime, governance, tools and database
frontend/      React/Vite user interface
docs/          Installation, configuration, architecture and release notes
workspaces/    Runtime-managed workspaces (user data; ignored by Git)
global/        Shared runtime outputs (ignored by Git)
data/          Local SQLite database (ignored by Git)
```

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup, checks and contribution guidance. LocalAgentUI is evolving; verify feature availability against the current source and release notes.

## License

This project is licensed under the [Apache License 2.0](LICENSE).


## V2.10.0 — Autonomous Project Execution

V2.10.0 adds a serial project execution workflow connecting dependency-aware task readiness, Specialist assignment, dispatch, persistent execution results, review actions, and project execution tracking. See [V2.10.0 Release Notes](docs/releases/V2.10.0.md) for API endpoints, governance checks, migration details, and current boundaries.
