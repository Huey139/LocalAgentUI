# LocalAgentUI

**A local-first AI team on your own Mac. A Main Agent turns a request into a project plan, Specialist Agents do the work, and a QA Agent checks it. Everything runs on Ollama, with no cloud model.**

[中文说明](README_CN.md) · [Changelog](CHANGELOG.md) · [Documentation](docs/README.md)

> **Status: experimental, under active development (version 2.22.12.1).** Developed and tested mainly on macOS (Apple Silicon, 8 GB) with small local models such as `qwen3.5:4b` and `qwen3:1.7b`. APIs and the database schema may change between releases.

![Project card with the requirement checklist](docs/images/chat.png)

## Why LocalAgentUI

Small local models can do real work, such as cleaning a dataset, fitting a regression or building an Excel or PDF report, if the system around them does what the model cannot do reliably on its own: plan in small steps, keep each step's context short, check results with code, and recover from failure without starting over. LocalAgentUI is that system. It follows the agent-engineering practices published by Anthropic and OpenAI, adapted to models of a few billion parameters.

## What it does

You describe what you want in Chat. The Main Agent decides, turn by turn, which of three modes fits:

1. **Chat**: questions and conversation.
2. **Temporary task**: a bounded lookup or operation (an SQL query, a file inspection, a calculation, a web search) with registered tools, without creating a project.
3. **Project**: when you ask for deliverables ("analyse this sales data and forecast next month's revenue"), the Main Agent drafts a project for you to confirm.

## How a project runs

**1. Start: agree on what will be delivered.**
The Main Agent drafts a project card with a numbered requirement checklist (R1, R2, …), the deliverables and the input files. You change it in plain words ("drop R3, add a chart by region"). The Main Agent revises the whole draft, and the card shows what changed. Input files are found by name in your uploads, the project folder and the folders you authorised. Each file is checked (rows, columns or sheets, SHA-256), and the project cannot start while an input is missing or ambiguous.

**2. Planning: a plan a small model can carry out.**
A step-by-step planner thinks first, then lays out the Tasks, their dependencies and the files they pass on, then writes one contract per Task: goal, inputs, method, pinned choices (missing values, time range, split, seed…), outputs, out of scope, effort, and structured checks from a catalogue the system can run (`columns`, `row_count`, `sum_equals`, `value_between`, …). A plan has at most 8 Tasks, including a final QA Task. Larger projects are split into phases. The system validates the plan against the real column names of the data before saving it. You can edit any Task on the Execution page, or ask in the project chat ("change Task 3 to forecast by month and run it again").

**3. Execution: Specialists work in isolation.**
A background worker runs the Tasks in plan order. Each Specialist sees only its own Task, its inputs and the outputs of earlier Tasks. It is asked to state what "done" means for the real data before it starts, and the system validates those criteria against the actual files. It writes Python in a sandbox, runs its own Task checks (`run_task_checks`) and fixes what fails. After every attempt the system runs the contract itself. A failed script is patched rather than rewritten, with the failing line and the installed library's real documentation. Progress, not the clock, decides when to stop: a stuck attempt is stopped early, and an attempt that runs out of budget while still making progress continues from a checkpoint.

**4. QA: a method review, verified by the system.**
QA receives the contract results, the Specialist's script with line numbers and the pinned choices, and reviews the method (raw data used? right grouping? baselines?) instead of re-running the work. Its verdict is checked as well: every number in its evidence must come from a tool result it actually read, and a pass must be backed by opened deliverables. A Specialist can dispute a QA finding. The Main Agent rules once, and if it cannot, execution pauses and you decide.

**5. Delivery and follow-up.**
When a project finishes, pauses or fails, a notice in the project chat lists the deliverables, the Task results and the folder, with buttons to open the folder, download files or resume. You can stop a project at any time and continue it later. Questions about the results ("what was the R² of the regression?") are answered from the project's files: every number in the answer is checked against those files, and a value that was never computed is reported as not computed. A successful project can be saved as a **Playbook** and reused for a similar request.

![Project workspace with the delivered files](docs/images/project-workspace.png)

## Features

| Area | What you get |
|---|---|
| Chat | Categories (`Project`, `Chat` and your own), pinning, renaming, formulas (KaTeX), a Context panel that shows what fills the context window, compaction, reopens the last conversation |
| Files in and out | Attach files of any common type: Word, Excel, CSV, PDF (text, tables, scanned pages through OCR), PowerPoint, images, text and code, ZIP archives. They are read in full and shown in their own language. Ask for results in any format (Word, Excel, CSV, PDF, PowerPoint, Markdown, HTML, JSON, text) and each comes back with a Download button; several formats from one request come from the same content. Pack and unpack ZIP archives, download a whole project as one ZIP. Resize, crop, rotate, convert and combine images, and ask what an image shows |
| Projects | Confirmation card with a requirement checklist and input-file check; Overview, Execution (plan, Task contracts, QA, runtime monitor, Stop/Continue), Team, Project Prompt and Knowledge tabs |
| Agents | Main Agent plus built-in Specialists (Data Analyst, Developer, Excel Specialist, File Manager, Research Agent, SQL Agent) and a QA Agent. Each has its own model, capabilities and tools. You can add, edit, remove or restore agents, and different agents can run different models |
| Tools | Built-in tool groups (files, file export, archives, images, Excel, Python, database query and changes, web search, PDF reading, OCR), custom HTTPS API tools, keys stored outside the repository, Capability overview, and Python library management (approved list, one-click install, agent requests) |
| Prompts | Every prompt layer above the project level in one page: edit, version history, restore defaults, and a check against the input budget. Also contains the Playbook and per-step model settings tabs |
| Settings | Language (Chinese or English, or follow the system; pages, messages, scripts and the model's own words all follow it, proper nouns and source content stay as they are), time zone and location, how QA disagreements are settled, model and context budgets, per-step thinking |
| Workspace | Browse, upload and organise files in the local workspace; project folders are shown by project name |
| Governance | Tool permissions enforced by the backend, explicit execution authorisation, a confined `python_run`, Task contracts run by the system, persisted QA evidence, audit events |
| Persistence | SQLite with versioned migrations: chats, summaries, projects, tasks, runs and artifacts stay on your machine |

![Execution page: Tasks, assigned Specialists and QA results](docs/images/execution.png)

![Prompt management: layered prompts with versions](docs/images/prompts.png)

## Known limitations

- Checks catch structural errors (missing files, wrong columns, totals that do not add up) much more reliably than wrong analysis. A project can pass every check and still contain a wrong model or wrong numbers in a report. Review the key results yourself.
- Numbers in written reports are checked against the project's data files, but a number that appears nowhere is only a warning for QA, not a failure. Charts are not checked.
- Small models still fail Task attempts often (running out of tool rounds, malformed tool calls); a project usually needs one or more Continue execution presses. See [Troubleshooting](docs/TROUBLESHOOTING.md).
- With a 4B model on an 8 GB Mac, a multi-step analysis project can take hours.
- Only one Ollama server is supported; all agents use the same endpoint.
- No scheduled tasks, notifications or mail yet; see the [Roadmap](ROADMAP.md).
- The local API has no login; it is meant to be reached only from the same Mac.

## Requirements

- macOS (primary platform; other systems are untested)
- Python 3.10+
- Node.js 20.19+ or 22.13+, and npm
- [Ollama](https://ollama.com) with at least one local model
- Git

## Quick start

Pull a model (a 4B model gives clearly better plans than 1.7B):

```bash
ollama pull qwen3.5:4b
```

Get the code and start:

```bash
git clone https://github.com/Huey139/LocalAgentUI.git
cd LocalAgentUI
chmod +x START_LOCAL_AGENT.command STOP_LOCAL_AGENT.command
./START_LOCAL_AGENT.command
```

The start script creates a project `.venv`, installs backend dependencies whenever `backend/requirements.txt` changes, installs frontend dependencies on the first run, and starts both services. You can also double-click the `.command` files in Finder.

- UI: <http://127.0.0.1:5173>
- API: <http://127.0.0.1:8000> (interactive docs at `/docs`)
- Stop: `./STOP_LOCAL_AGENT.command`

For data analysis and PDF/Word reports, install the optional Python libraries after the first start (or from **Tools → Built-in tools → Python → Libraries**):

```bash
.venv/bin/python -m pip install -r requirements-analysis.txt
```

Most people need no `.env`. To change the default model, the Ollama address or the workspace folder, copy `.env.example` to `.env` and edit it. Web search keys go on the Tool page.

### Try it

Attach a CSV of sales data in Chat and write, for example:

> Analyse this sales data: clean it, show the monthly trend, fit a regression to forecast next month's revenue, and deliver a PDF report.

Check the requirement checklist on the card and confirm. Execution runs in the background, and with a 4B model a project of this size takes a while. Progress is shown on the Execution page, and the result notice with the report appears in the project chat.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `OLLAMA_BASE_URL` | `http://localhost:11434/v1` | Ollama endpoint |
| `OLLAMA_MODEL` | `qwen3:1.7b` | Default model for the Main Agent and built-in Specialists (each can be changed on the Agents page) |
| `AGENT_WORKSPACE` | `~/AgentWorkspace` | Project workspaces, artifacts and agent state |
| `LOCAL_AGENT_DB_PATH` | `data/local_agent.db` | SQLite database |
| `LOCAL_AGENT_MAX_PLAN_TASKS` | `8` | Maximum Tasks in one plan, including the final QA Task |
| `LOCAL_AGENT_PROJECT_TIME_BUDGET_SECONDS` | `10800` | Upper limit for one execution run before it pauses |
| `SERPAPI_API_KEY` | — | Optional; overrides the SerpApi key set on the Tool page |

Logging options are at the top of `START_LOCAL_AGENT.command`. See [Configuration](docs/CONFIGURATION.md) for all options (budgets, timeouts, language, sandbox) and [Troubleshooting](docs/TROUBLESHOOTING.md) for common problems.

## Architecture

```text
frontend/                React + Vite UI (Chat, Projects, Workspace, Agents, Tools, Prompts, Settings)
backend/
  main.py                FastAPI app, Chat endpoint, Main Agent loop
  project_api.py         Projects, Tasks, team and overview APIs
  services/              Project start, input-file resolution, planner, Task specs, requirements, Playbooks, result answers
  orchestration/         Background execution worker, Task contracts and checks, QA dispatch and verification, notices
  agents/                Agent registry, Specialist runtime, progress and stuck detection
  tools/                 File readers and exporters, ZIP, images, OCR, Excel, Python sandbox, SQL, web search, API tools, manifests
  prompts/               Layered prompts: system, roles, process guidance, reference cards
  core/                  Ollama client, language layer and message catalogue, per-step generation settings, logging
  db/                    Versioned SQLite migrations
  evals/                 Trajectory evaluations
  tests/                 pytest suite
docs/                    Installation, configuration, architecture, release notes
examples/                A sample Excel project with expected results
```

More detail: [Architecture overview](docs/architecture/README.md) · [Project execution](docs/architecture/PROJECT_EXECUTION.md) · [Agents and tools](docs/architecture/AGENTS_AND_TOOLS.md) · [Prompt architecture](docs/architecture/PROMPT_ARCHITECTURE.md) · [Context and files](docs/architecture/CONTEXT_AND_FILES.md) · [Database](docs/architecture/DATABASE.md) · [Conversation memory](docs/CONVERSATION_MEMORY.md). The [Roadmap](ROADMAP.md) lists what comes next.

## Development

Backend tests (they use a scripted model and never call your local Ollama):

```bash
.venv/bin/python -m pytest -q backend/tests
```

Frontend production build:

```bash
cd frontend && npm run build
```

Versions have four parts, `A.B.C.D`: B is a major change, C a new feature, D a bug fix. The version lives in `VERSION` and `frontend/package.json`. See [CHANGELOG.md](CHANGELOG.md) and the [release procedure](docs/GITHUB_RELEASE_CHECKLIST.md).

## Data and privacy

Everything runs locally. Model requests go only to your configured Ollama endpoint, and web search queries go to SerpApi only if you add a key. Keys entered on the Tool page are stored in `~/AgentWorkspace/.agent_state/secrets.json` (readable only by you), outside the repository. The database and its backups (`data/`), workspaces, logs (`.local-agent-run/`) and `.env` are ignored by Git. Keep them out of public repositories.

## License

[Apache License 2.0](LICENSE)
