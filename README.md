# LocalAgentUI

**A Local AI Workforce Management & Orchestration System**

LocalAgentUI is an experimental, local-first application for organising AI agents as a managed workforce. A Main Agent coordinates work, delegates suitable tasks to Specialist Agents, and uses registered tools under explicit permission and approval rules. The graphical interface brings agent configuration, project workflows, prompt management, execution evidence and local data into one place.

> **Project status: experimental / active development.** LocalAgentUI is primarily developed and tested on macOS. It is a personal software project and is not represented as a production-ready enterprise platform. Features, APIs and database schemas may change between releases.

## What the application does

### Main Agent and Specialist orchestration

- The Main Agent acts as the coordinator: it can respond directly, execute registered tools, or delegate suitable work to a Specialist Agent.
- Temporary Specialist delegation is separate from formal Project Task execution. Ad-hoc work does not need to be forced into a Proposal or Project workflow.
- Project-scoped task dispatch remains subject to Project linkage, task validation and execution authorisation.
- Agent identities, model assignments, capabilities and tool permissions are managed separately. Effective permissions are checked by the backend runtime.

### Proposals, Projects and workspaces

- Supports Proposal discussion, revision, team planning and formal Project lifecycle workflows.
- Supports direct Project creation when explicitly requested, separately from Proposal drafting and temporary work.
- Connects Chats with business context such as Proposals and Projects.
- Provides Temporary, Project and Global workspaces, together with an Artifact Registry and execution evidence.

### Prompt and conversation context

- Uses a layered P0–P6 prompt assembly model for platform rules, system instructions, Agent roles, shared rules, Project instructions, session context and the current request.
- Stores Chat messages and tool-call traces in SQLite, with rolling per-Chat summaries and cross-Chat retrieval.
- Supports curated Global and Project-scoped Memory items. Retrieval is relevance-filtered; this is not an unconditional replay of every historical Chat.
- Preserves unsummarised history when it fits the configured context budget and reports context overflow rather than silently discarding older messages.

### Data and tool execution

- Supports explicit read-only SQL requests against the local SQLite database. A single read-oriented statement is executed through the registered database tool, with SQLite authorizer enforcement and actual result rows supplied as execution evidence.
- Supports importing CSV and JSON files into isolated `user_data_*` tables, with import metadata and guarded create, append and replace modes.
- Provides Chat history lookup tools and optional SerpApi-backed web search.
- Uses Ollama through its OpenAI-compatible chat-completions interface for local model execution.

## Architecture at a glance

The application is organised into these main layers:

1. **Frontend** — React and Vite user interface for Chat, Agent Management, Projects, workspaces and Settings.
2. **Backend API and governance** — FastAPI endpoints, lifecycle rules, approval checks, permission enforcement and evidence recording.
3. **Orchestration** — Main Agent routing, planning and Specialist dispatch.
4. **Execution** — Specialist runtimes, registered tools and the Ollama model interface.
5. **Persistence** — SQLite business records and conversation history, plus filesystem workspaces and artifacts.

See [Architecture Overview](docs/architecture/README.md) for diagrams and component details.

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
- [Conversation History and Memory](docs/CONVERSATION_MEMORY.md)
- [Unified Execution and Delegation](docs/UNIFIED_EXECUTION_DELEGATION.md)
- [Release Notes](docs/releases/README.md)
- [Version Changelog](CHANGELOG.md)

## Data, privacy and security

By default, the SQLite database is stored at `data/local_agent.db`. Chat history, summaries and Memory items are persisted locally; Agent configuration is stored under `~/AgentWorkspace/.agent_state`. Managed workspaces and shared outputs are stored under the project directory. These locations may contain personal or project data and must not be committed to a public repository.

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

See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup, checks and contribution expectations. The project is evolving; verify current implementation and release notes before relying on a feature or API.

## License

This project is licensed under the [Apache License 2.0](LICENSE).
