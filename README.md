# LocalAgentUI

**A local-first AI workforce: one Main Agent plans the work, Specialist Agents do it, a QA Agent checks it — all on your own Mac with Ollama.**

[中文说明](README_CN.md) · [Changelog](CHANGELOG.md) · [Release notes](docs/releases/README.md)

> **Status: experimental, active development (current version V2.16.0.0).** Developed and tested mainly on macOS (Apple Silicon) with small local models such as `qwen3:1.7b` and `qwen3.5:4b`. APIs and database schema may change between releases.

![Chat with a completed project notice](docs/images/chat.png)

## What it does

You describe what you want in Chat. LocalAgentUI decides whether it is a quick answer, a one-off task, or a real project:

1. **Chat** — ordinary questions and conversation with the Main Agent.
2. **Temporary task** — a bounded lookup or operation (SQL query, file inspection, calculation, web search) using registered tools, without creating project records.
3. **Project** — when you ask for a deliverable ("make me a sales report project"), the Main Agent proposes a project on a confirmation card. One click creates it and starts execution.

During project execution:

- The Main Agent writes a **Task Plan** and assigns each task to a built-in **Specialist** (Data Analyst, Developer, Excel Specialist, File Manager, Research Agent, SQL Agent).
- Specialists run in a **background worker**, one at a time, each with its own isolated context, tool trace and artifacts under `~/AgentWorkspace/workspaces/<project_id>/artifacts/`.
- A separate **QA Agent** inspects every result with read-only tools. A pass completes the task; a fail triggers bounded rework.
- When the project finishes, pauses or fails, a **notice is posted back into the project Chat** listing the deliverables, task results and the project folder, with buttons to open the folder, download files or resume execution.

![Project workspace](docs/images/project-workspace.png)

## Features

| Area | What you get |
|---|---|
| Chat | Categories (`Project`, `Chat` and your own), pinning, rename, file attachments, reopens the last conversation, context budget view |
| Projects | Confirm-card creation from Chat, Overview, Execution (task plan, QA, runtime monitor), Team, Project Prompt (P4) and Knowledge (P5) tabs |
| Agents | Main Agent model selection; enable, disable, edit or add Specialists with their own model, capabilities and tools |
| Tools | File management inside the project workspace, Excel read/write, Python execution in the project workspace, read-only SQL, CSV/JSON import, chat history lookup, optional SerpApi web search, custom HTTPS API tools |
| Workspace | Browse, upload and organise files in the local workspace |
| Governance | Backend-enforced tool permissions, explicit execution authorisation, persisted QA evidence, audit events |
| Persistence | SQLite with versioned migrations; chat history, summaries, projects, tasks, runs and artifacts stay on your machine |

![Execution page](docs/images/execution.png)

## Requirements

- macOS (primary platform; other systems are untested)
- Python 3.10+
- Node.js 20.19+ or 22.13+ and npm
- [Ollama](https://ollama.com) with at least one local model
- Git

## Quick start

```bash
# 1. Pull a model
ollama pull qwen3:1.7b        # or a larger one, e.g. qwen3.5:4b

# 2. Get the code
git clone https://github.com/Huey139/LocalAgentUI.git
cd LocalAgentUI

# 3. Optional: override defaults (model, Ollama URL, SerpApi key, workspace path)
cp .env.example .env

# 4. Start
chmod +x START_LOCAL_AGENT.command STOP_LOCAL_AGENT.command
./START_LOCAL_AGENT.command
```

The start script creates a project `.venv`, installs backend dependencies when `backend/requirements.txt` changes, installs frontend dependencies on first run, then starts both services. You can also double-click the `.command` files in Finder.

- UI: <http://127.0.0.1:5173>
- API: <http://127.0.0.1:8000> (interactive docs at `/docs`)
- Stop: `./STOP_LOCAL_AGENT.command`

### Try it

In Chat, type something like:

> 帮我做一个销售报表项目：生成 20 条随机销售数据，汇总后输出 sales_report.xlsx

Confirm the project card. Execution runs in the background, and with a 4B model it takes a few minutes. When it finishes, the result notice and the Excel file appear in the project Chat.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `OLLAMA_BASE_URL` | `http://localhost:11434/v1` | Ollama endpoint |
| `OLLAMA_MODEL` | `qwen3:1.7b` | Default model for the Main Agent and built-in Specialists (each can be overridden in the Agents page) |
| `AGENT_WORKSPACE` | `~/AgentWorkspace` | Project workspaces, artifacts and agent state |
| `LOCAL_AGENT_DB_PATH` | `data/local_agent.db` | SQLite database |
| `SERPAPI_API_KEY` | — | Optional web search |

Logging options are at the top of `START_LOCAL_AGENT.command`. See [Configuration](docs/CONFIGURATION.md) and [Troubleshooting](docs/TROUBLESHOOTING.md).

## Architecture

```text
frontend/  React + Vite UI (Chat, Projects, Workspace, Agents, Tools, Capabilities, Settings)
backend/
  main.py                  FastAPI app, Chat endpoint, Main Agent loop, project tools
  project_api.py           Projects, tasks, team, overview APIs
  orchestration/           Background execution worker, QA dispatch, chat notices
  agents/                  Agent registry, Specialist runtime and dispatcher
  tools/                   File, Excel, Python, SQL and chat-history tools
  prompts/roles/           Main Agent and Specialist role prompts
  migrations/              Versioned SQLite migrations
  tests/                   pytest suite
docs/      Installation, configuration, architecture, release notes
```

More detail: [Architecture overview](docs/architecture/README.md) · [Prompt architecture](docs/architecture/PROMPT_ARCHITECTURE.md) · [Conversation memory](docs/CONVERSATION_MEMORY.md).

## Development

```bash
.venv/bin/python -m pytest -q backend/tests   # backend tests
cd frontend && npm run build                  # frontend production build
```

The version number lives in `VERSION` (read by the backend and shown in the sidebar) and `frontend/package.json`. Every release adds an entry at the top of [CHANGELOG.md](CHANGELOG.md).

## Data and privacy

Everything runs locally. Model requests go only to your configured Ollama endpoint; web search queries go to SerpApi only if you configure a key. The database (`data/`), workspaces, logs (`.local-agent-run/`) and `.env` are ignored by Git — keep them out of public repositories.

## License

[Apache License 2.0](LICENSE)
