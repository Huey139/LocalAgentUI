# LocalAgentUI Architecture Overview (V2.14.2.0)

This document combines the current V2.8.8 responsibility model with the implemented code boundaries. Diagrams show logical relationships; they do not imply that every box is a separate service or that every planned workflow is complete.

## Logging and runtime diagnostics

The backend uses a centralized Structured JSON Logging layer. See [Structured Logging Architecture](STRUCTURED_LOGGING.md) for logger routing, request/Agent context propagation, launcher controls, rotation and retention.

## 1. Overall system architecture

```mermaid
flowchart TB
  U[Product Owner / User]
  subgraph UI[Presentation Layer]
    CHAT[Chat & Work Modes]
    AM[Agent Management]
    CM[Capability & Tool Management]
    PM[Projects & Workspaces]
    SET[Settings / Context Monitor]
  end
  subgraph APP[Application and Governance]
    API[FastAPI APIs]
    WF[Proposal / Project Workflows]
    GOV[Approval and Permission Checks]
    PROMPT[Prompt Builder]
    REQ[Conversation Request Assembly]
  end
  subgraph ORCH[Orchestration]
    MAIN[Main Agent]
    ROUTER[Per-turn Work Mode / Intent Routing]
    DISP[Agent Dispatcher]
  end
  subgraph EXEC[Execution]
    SPEC[Specialist Agent Runtime]
    TOOL[Registered Tools]
    OLLAMA[Ollama-compatible Runtime]
  end
  subgraph CTX[Context and Memory Sources]
    ENV[P0.5 Runtime Snapshot]
    SESSION[P5 Session / Task Metadata]
    HISTORY[Chat History and Rolling Summary]
    MEMORY[Curated Global / Project Memory]
  end
  subgraph DATA[Local Persistence]
    DB[(SQLite)]
    FS[Workspace / Artifact Files]
    LOG[Execution Evidence and Logs]
  end
  U --> UI --> API
  API --> ROUTER --> MAIN
  MAIN --> PROMPT
  MAIN --> REQ
  MAIN --> DISP --> SPEC
  SPEC --> TOOL
  MAIN --> OLLAMA
  SPEC --> OLLAMA
  ENV --> PROMPT
  SESSION --> PROMPT
  HISTORY --> REQ
  MEMORY --> REQ
  REQ --> OLLAMA
  API <--> DB
  TOOL --> FS
  API --> FS
  API --> LOG
  GOV --> DISP
```

## 2. Work modes

V2.8.8 supports per-turn classification across three work modes in one Chat:

1. **Chat** — ordinary conversation, explanation, brainstorming and confirmation; no Project binding is required.
2. **Temporary Task** — a bounded lookup or operation such as SQL, file inspection, calculation or web search. It can use a registered Tool or temporary Specialist delegation without creating formal Project records by default.
3. **Project** — Proposal/initiation, planning, formal Project governance, task management and authorised Project-scoped execution.

A Chat can move between modes from turn to turn. An existing Project binding is context, not an instruction to route every turn through Project governance. Intent classification does not itself grant permission to execute an operation.

## 3. Main Agent and Specialist responsibilities

The Main Agent is the coordinator and supervisor. It can answer directly, use permitted tools, prepare project proposals and delegate bounded work to Specialists.

Specialist Agents execute assigned work using the tools and permissions made available to their runtime. The backend enforces effective permissions; a role prompt or P0.5 environment fact does not grant additional access.

Specialist execution is currently serial. Project execution is queued by a persisted workflow and dispatched by a background worker; the current dispatch lock is still process-local. Durable Task Execution Jobs, Context IDs, transcripts and checkpoints are stored per Task attempt. Cross-process leases and parallel workers are not yet implemented.

## 4. Project initiation and governance

The intended Project lifecycle is:

```mermaid
flowchart TD
  R[User Goal / Project Request] --> I[Initiation and Requirements]
  I --> P[Proposal and Planning]
  P --> A{Product Owner approval}
  A -->|Revise / reject| P
  A -->|Approve| S[Formal Project Setup]
  S --> T[Milestones, Tasks and Assignments]
  T --> E{Execution authorised}
  E -->|No| W[Wait for authorisation]
  E -->|Yes| X[Authorised task execution]
  X --> Q[Main Agent review]
  Q --> F[User acceptance / closure]
```

Proposal approval, Project creation and execution authorisation are distinct governance gates. Planning or proposing a team does not by itself authorise Specialist execution. V2.8.8 improves routing into Proposal planning for project-initiation requests; it does not claim that a durable end-to-end Project execution queue is implemented.

## 5. Prompt and context architecture

Prompt instruction layers and runtime context sources are separate. The actual prompt order is P0 → P0.5 → P1 → P2 → P3 → P4 → P5 → optional P6.

```mermaid
flowchart TB
  subgraph LAYERS[Prompt Assembly]
    P0[P0 Safety]
    P05[P0.5 Verified Runtime Snapshot]
    P1[P1 System Core]
    P2[P2 Agent Role]
    P3[P3 Approved Global Rules]
    P4[P4 Project Prompt]
    P5[P5 Session / Task Metadata]
    P6[P6 Current Instruction - optional]
  end
  subgraph OTHER[Separately assembled context]
    H[Chat History]
    S[Rolling Summary]
    M[Conditional Cross-Chat Retrieval]
    B[Token Budget / Context Report]
  end
  PB[Prompt and Request Assembly]
  OUT[Ollama Chat Request]
  P0 --> PB
  P05 --> PB
  P1 --> PB
  P2 --> PB
  P3 --> PB
  P4 --> PB
  P5 --> PB
  P6 --> PB
  H --> PB
  S --> PB
  M --> PB
  B --> PB
  PB --> OUT
```

Implementation is distributed across `prompt_manager.py`, `runtime_environment.py`, `context_manager.py`, `conversation_manager.py` and `main.py`. See [Prompt Architecture](PROMPT_ARCHITECTURE.md) and [Conversation History, Context and Memory](../CONVERSATION_MEMORY.md).


## 7. Main Agent-Centric Orchestration and isolated Task execution (V2.14.2.0)

The Main Agent is the only project-level business decision and orchestration authority. It interprets the current user instruction, reads authoritative Project state, formulates structured Tool arguments, reviews returned facts and determines the next operation. Backend APIs and Tools perform bounded persistence/operations; they do not independently interpret the user's raw request or compose the user-facing answer.

The Project Orchestration Context is separate from Specialist Task contexts. It contains bounded project-level state (plan version, task/dependency/assignment status, decisions and progress summaries). It does not need to absorb every Specialist transcript.

Each formal Task attempt creates its own durable Execution Job and Context ID:

- `sys_task_execution_jobs` — lifecycle, assigned Agent, attempt, execution mode and artifact references.
- `sys_task_execution_contexts` — Task-only context payload and version.
- `sys_task_execution_messages` — the isolated system/user/assistant/tool transcript for that Job.
- `sys_task_execution_checkpoints` — result and interruption checkpoints.
- `sys_project_orchestration_contexts` — Main Agent's separate Project-level orchestration snapshot.

A Specialist Task does not receive the Project Chat transcript or another Task's transcript. Its prompt contains its own Task instruction, role/system rules, the shared read-only Project Prompt, its task-specific resource bindings and artifacts explicitly handed off by completed prerequisite Tasks. The scheduler currently runs one Task at a time; Task contexts are independent so dependency-independent jobs can be scheduled in parallel in a future release without changing the isolation model.

Task-to-Task handoff is explicit: dependency edges determine which prerequisite outputs are eligible, and registered artifacts in validated/approved/delivered states are recorded in the downstream Job's `input_artifacts_json`. Outputs registered against a Task are recorded in its `output_artifacts_json`.

**Current limitations:** the current worker is serial and process-local; an interrupted in-flight model request is checkpointed and marked interrupted, but exact continuation of the same Ollama request is not implemented. A retry creates a new Task Context version and preserves the prior attempt transcript for audit/replanning. Distributed workers and parallel scheduling are future work.

## 6. Capability, Tool and Permission model

```mermaid
flowchart TB
  AR[Agent Registry]
  CR[Capability Registry]
  TR[Tool Registry]
  PM[Backend Permission Resolution]
  RT[Tool Runtime]
  AR --> PM
  CR --> PM
  TR --> PM
  PM --> RT
```

The effective permission model combines capability-derived and direct Tool grants, while explicit denials take precedence. The runtime receives only the tools made available for that invocation. Tool registration and permission checks are backend enforcement boundaries.

## 7. Context and Memory implementation status

| Capability | V2.8.8 status |
|---|---|
| P0–P6 prompt assembly | Implemented |
| P0.5 verified runtime snapshot | Implemented |
| P5 session/task metadata builder | Implemented |
| SQLite Chat history and rolling summaries | Implemented |
| Conditional keyword-based cross-Chat retrieval | Implemented; not vector/semantic search |
| Curated Global and Project Memory | Implemented |
| Chat-scoped Memory capture/retrieval | Schema exists; runtime workflow not implemented |
| Memory version history | Schema exists; runtime workflow not implemented |
| Automatic Memory consolidation | Schema exists; runtime worker not implemented |
| Standalone Context Recovery Controller | Not implemented |
| Durable restart-safe Specialist queue | Not implemented; concurrency lock is process-local |

## 8. Main implementation map

| Area | Main code location |
|---|---|
| Prompt layer assembly | `backend/prompts/prompt_manager.py` |
| Runtime environment snapshot | `backend/context/runtime_environment.py` |
| Session/task context | `backend/context/context_manager.py` |
| History selection and token estimation | `backend/context/conversation_manager.py` |
| Request orchestration, retrieval and summary lifecycle | `backend/main.py` |
| Specialist dispatch | `backend/agents/agent_dispatcher.py` |
| Database migrations | `backend/db/migrations/` |

## 9. Data and security boundary

SQLite stores application records and conversation history. Workspace and Artifact files are stored on the local filesystem. Runtime environment snapshots exclude secrets and user business records. File access, database operations and tool execution must pass through registered tools and backend permission/path checks.

The architecture is local-first, but optional external services still receive data sent to them: Ollama receives model requests at its configured endpoint, and SerpApi receives queries when optional web search is enabled.

## 10. Reading the documentation

- [Prompt Architecture](PROMPT_ARCHITECTURE.md) — exact prompt order and layer responsibilities.
- [Conversation History, Context and Memory](../CONVERSATION_MEMORY.md) — persistence, retrieval, summaries, compaction and token budgets.
- [Work Modes and Main Agent Orchestration](V2_8_7_WORK_MODES_AND_ORCHESTRATION.md) — work-mode and sequential-dispatch design notes.
- [Configuration](../CONFIGURATION.md) — environment and Ollama runtime settings.
- [Release Notes](../releases/README.md) and root [Changelog](../../CHANGELOG.md) — version-specific changes.

Architecture diagrams are descriptive models. For a feature's exact availability, use the status table above and the V2.8.8 source code.
