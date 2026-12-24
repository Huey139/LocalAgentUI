# Architecture overview

This describes LocalAgentUI as it is in version 2.22.12. Where a document and the code differ, the code is right. Older designs are kept in [releases/archive/superseded](../releases/archive/superseded/).

## What the system is

A local web app (React + FastAPI) in which a **Main Agent** talks with the user, and **Specialist Agents** carry out project Tasks one at a time, checked by a **QA Agent**. Every model runs on the user's own Ollama. The design goal is that small models (1.7B–4B parameters) can finish real work. The system does the parts such models do not do reliably: it plans in small steps, keeps each step's context short, checks results with code instead of trusting the model's account, and recovers from failures without starting over.

```mermaid
flowchart LR
  U[User] --> FE[Frontend<br/>React + Vite :5173]
  FE --> API[FastAPI backend :8000]
  API --> MA[Main Agent loop<br/>main.py]
  MA -->|tools| T[Tool registry]
  MA -->|delegate| SR[Specialist runtime]
  API --> W[Background execution worker<br/>orchestration/]
  W --> SR
  W --> QA[QA review + system checks]
  SR -->|tools| T
  MA --> O[(Ollama)]
  SR --> O
  QA --> O
  API --> DB[(SQLite<br/>data/local_agent.db)]
  T --> FS[Files<br/>~/AgentWorkspace, workspaces/]
```

## What happens with a message

The Main Agent decides per turn which of three paths fits; the chat can change paths from turn to turn.

| Path | When | What runs |
|---|---|---|
| Chat | questions, explanations | the Main Agent answers; it may read files, search the web or query the database with read-only tools |
| Temporary task | a bounded job without a project ("turn these images into Excel") | the Main Agent works with its own tools (`export_file`, `read_document`, ZIP and image tools) or delegates once to a Specialist; nothing is created as a Project |
| Project | deliverables that need several steps ("analyse this sales data and forecast next month") | a project card is drafted for confirmation; after it the project is planned and executed in the background (see [Project execution](PROJECT_EXECUTION.md)) |

A turn goes: routing (intent and work mode) → tools offered for this turn → prompt assembly → model loop (model call, tool calls, results) → checks on the answer (numbers against the evidence) → the reply, its activity lines and download buttons. Turns stream to the UI and are idempotent by `request_id`, so a reloaded page picks up the same turn.

## Main parts

| Part | Document |
|---|---|
| Project start, planning, Task contracts, execution, QA, delivery, Playbooks | [Project execution](PROJECT_EXECUTION.md) |
| Agents, the Specialist runtime, capabilities, tool groups and permissions, file scopes | [Agents and tools](AGENTS_AND_TOOLS.md) |
| Prompt layers, versions and the language rule | [Prompt architecture](PROMPT_ARCHITECTURE.md) |
| Chat context, budgets and summaries; attachments, readers, exporters; workspaces and artifacts | [Context and files](CONTEXT_AND_FILES.md) |
| Tables and migrations | [Database](DATABASE.md) |
| JSONL logs, request and Agent context | [Structured logging](STRUCTURED_LOGGING.md) |

## Design rules that run through the code

- **The system checks, the model proposes.** Task contracts are run by code (`orchestration/checks.py`); QA verdicts are checked against what QA's tools really returned (`qa_verification.py`); numbers in answers and reports are checked against the data (`answer_grounding.py`, `completion_checks.py`); every exported file is opened again before it is reported.
- **Small steps, short contexts.** The planner works in four steps; each Specialist sees only its own Task, its inputs and the outputs of earlier Tasks, never the chat or another Task's transcript.
- **Files and the database are the truth.** Answers about results are read from the Project's files; whether something is running is read from the execution state, not from the model's memory.
- **Progress decides, not the clock.** A stuck attempt is stopped early; one that is still making progress continues from a checkpoint (`agents/progress.py`).
- **One rule for every project.** Fixes are judged by whether every project would hit the problem; no project-specific special cases.
- **One interface language.** Settings → Language decides everything the user reads; source content keeps its own language unless a translation is asked for (`core/language.py`, `core/messages.py`).
- **Local first.** Models run on Ollama; data stays in SQLite and local folders; web search (SerpApi) is the only optional outside service.

## Code map

| Folder / file | Responsibility |
|---|---|
| `frontend/src/` | `App.jsx` (Chat, Projects, Workspace, Agents, Settings), `ToolsPage.jsx`, `PromptsPage.jsx`, `i18n.js` (interface language), `timeFormat.js` |
| `backend/main.py` | FastAPI app, chat endpoint and Main Agent loop, chats and categories, files, settings, model runtime |
| `backend/services/` | project start (`quick_project.py`), input files (`input_resolver.py`), requirements (`requirements.py`), planner (`planner.py`), Task specifications (`task_spec.py`), Playbooks, answers about results (`project_results.py`), answer grounding |
| `backend/orchestration/` | background worker and project lifecycle (`project_orchestrator.py`), contract checks (`checks.py`, `contracts.py`), deliverable checks, system-made checks (`completion_checks.py`), QA verification |
| `backend/agents/` | Agent registry, dispatcher, Specialist runtime (`agent_runtime.py`), progress and stuck detection |
| `backend/tools/` | every tool and its manifest (`manifests/`), the tool catalog, file scopes, exporters and readers, Python sandbox, credentials |
| `backend/prompts/` | prompt files (`system/`, `roles/`, `process/`, `reference/`), assembly (`prompt_manager.py`), versions (`prompt_store.py`) |
| `backend/context/` | runtime snapshot (P0.5), session context (P5), history assembly and token estimates, tool-result compaction |
| `backend/core/` | Ollama client, language and settings, message catalogue, per-step generation settings, logging |
| `backend/db/migrations/` | versioned SQLite migrations (schema v28) |
| `backend/tests/`, `backend/evals/` | pytest suite with a scripted model (no Ollama needed); trajectory evaluations |
| `scripts/` | helper scripts (`ui_language.sh` for the start/stop scripts) |

Some modules from the older proposal-and-discovery path (`proposal_api.py`, `discovery_api.py`, `services/discovery_*.py`, `governance/`) are still loaded for existing records and explicit commands; new projects start through the project card.

## Current limits

- One Specialist works at a time (serial worker); the dispatch lock is process-local.
- One Ollama endpoint for all Agents.
- No scheduled tasks, email connection or notifications outside the app yet (see the [roadmap](../../ROADMAP.md)).
- Developed and tested on macOS (Apple Silicon); OCR uses Apple Vision and is macOS-only.
- Checks catch structural errors far more reliably than a wrong analysis method; review key results yourself.
