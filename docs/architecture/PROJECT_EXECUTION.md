# Project execution

From "analyse this sales data and forecast next month" to delivered files: how a project is started, planned, executed, checked and delivered. Version 2.22.12.

```mermaid
flowchart TD
  R[Request in Chat] --> C[Project card<br/>requirements R1..Rn, deliverables, input files]
  C -->|user changes it in plain words| C
  C -->|Confirm| P{Playbook matches?}
  P -->|yes| PB[Plan from the Playbook]
  P -->|no| PL[Planner: think → interface → briefs → check]
  PB --> V[Plan validated against the real data]
  PL --> V
  V --> X[Background worker runs Tasks in dependency order]
  X --> S[Specialist attempt]
  S --> K[System checks: files, contract, deliverables]
  K -->|fail| RW[Rework with the failing values]
  RW --> S
  K -->|pass| Q[Independent QA review, verified by the system]
  Q -->|fail / dispute| D[Rework, or ruling by Main Agent / user]
  D --> S
  Q -->|pass| N{More Tasks?}
  N -->|yes| X
  N -->|no| F[Final QA: every requirement with evidence]
  F --> DL[Delivery notice: files, results, ZIP, Playbook]
```

## 1. Start: agree on what is delivered

`services/quick_project.py`. When the Main Agent understands that the user wants a project, it calls `propose_project` with a complete draft: name, objective, deliverables and a numbered requirement checklist (R1, R2, …). The backend shows it as a card. The user changes it in plain words ("drop R3, add a chart by region"); the Main Agent sends the whole revised draft and the card marks what changed. The checklist can also be edited directly on the card.

Input files are resolved by name (`services/input_resolver.py`): this chat's attachments, the project folder, earlier uploads, the resource registry and the folders the user authorised, in that order. Each candidate is checked by content (size, rows, columns or sheets, SHA-256). A missing or ambiguous input keeps the project from starting; no Specialist ever invents data in its place.

On **Confirm** the Project is created, the chat is bound to it, its Project Prompt (P4) is written and activated, and the turn continues as a planning instruction.

Project text (name, objective, checklist, plan, briefs) follows Settings → Language; `LOCAL_AGENT_PROJECT_TEXT_LANGUAGE=en` keeps it in English.

## 2. Planning: a plan a small model can carry out

If a saved **Playbook** matches the request, the plan is built from it without a planning model call (`services/playbooks.py`). Otherwise the planner (`services/planner.py`) works in four steps:

1. **Think** (thinking on, free text): the Tasks, their order, what each reads and writes, a suggested approach and which requirement each delivers.
2. **Interface** (small structured output): every Task's key, name, dependencies, input and output files.
3. **Brief** (one structured call per Task, never blocking): goal, expected contents of each output, approach, what is out of scope, when it is done. A failed brief is replaced by the interface summary.
4. **Check** (code): only problems that make the plan impossible to run block it, such as an input nobody provides or a Task without output. Everything else becomes notes on the Task.

Each Task carries a **specification** (`services/task_spec.py`): goal, inputs with columns and source, method, pinned choices (missing values, time range, split, seed…), outputs with what they must contain, out of scope, structured checks the system runs, review points for QA, reproducibility and effort. Dependencies are derived from inputs. Requirements are guaranteed by code (`services/requirements.py`): every R item is owned by at least one Task and carried into it word for word.

A plan has at most 8 Tasks including a final QA Task (`LOCAL_AGENT_MAX_PLAN_TASKS`); larger work is split into phases. The plan is validated against the real column names before it is saved, and the first plan is approved by the act of starting execution. Users can edit Tasks on the Execution page or ask in the project chat.

## 3. Execution: one Specialist, one Task, a short context

`orchestration/project_orchestrator.py` runs a background worker per Project. It dispatches dependency-ready Tasks one at a time; a chat turn never waits for it. Each attempt gets its own Task Execution Job, context, transcript and checkpoints in the database.

What a Specialist sees: its role, its Task specification, the confirmed requirement text, the Project's scope and deliverables (a short form of P4), its input files and the outputs of earlier Tasks. Not the chat, not other Tasks' transcripts. It is told what the other Tasks own, so it stays in its lane.

Before the work starts, "done" is agreed: when a Task has no acceptance criteria, the system drafts them from the Task and the real data (`completion_checks.py`); the Specialist can replace them with `propose_acceptance`. The Specialist writes Python in a sandbox (`python_run`), runs its own contract checks (`run_task_checks`) and fixes what fails. A failed script is patched with `python_patch_run` (only the failing lines), with the failing line and the installed library's real signature attached (`tools/python_diagnostics.py`, `python_api_docs.py`).

**Budgets and progress** (`agents/agent_runtime.py`, `agents/progress.py`): 12 tool rounds and 30 minutes by default, scaled by the Task's effort (small ×⅔, medium ×1, large ×1.5). Progress signals are new or changed deliverables, fewer failing checks, and a tool call succeeding after a failure. An attempt that keeps hitting the same error, fails five actions in a row or produces nothing new for six is stopped early as stuck; one that runs out of budget while still making progress continues once from a checkpoint (half the budget again). The next attempt starts from a note of what was finished.

**Retries**: an attempt that fails returns the Task for rework with the exact reasons. A Task gets three attempts per retry window; after that it is blocked and the user decides. "Continue execution", or a change the Main Agent makes to the Task, opens a new window. A Task that would fail the same way again (same model, same error) is not restarted unchanged.

## 4. After each attempt: checks the system makes

1. **Deliverables exist** and were written in this round; a reply with no file goes back for rework without a QA run.
2. **Contract checks** from the catalogue (`orchestration/checks.py`): `columns`, `row_count`, `sum_equals`, `value_between` and others, run with pandas/numpy. Pass, fail (rework with expected and actual values) or error (could not run: recorded as unverified, never held against the work).
3. **Deliverable checks** (`deliverable_checks.py`): files open, sheets are not empty, images are present in reports, and so on.
4. **Report numbers**: numbers in a report deliverable that appear in no data file are listed for QA, which must account for each (a warning for now).

## 5. QA: a method review, verified by the system

The QA Agent reviews independently with read-only tools. It receives the contract results, the Specialist's script with line numbers, the pinned choices and the requirements, and reviews the method (raw data used? right grouping? baselines?) rather than re-running the work.

Its verdict is checked too (`qa_verification.py`): every number, date and file name in its evidence must appear in a tool result it actually received; key numbers are recomputed from the raw data and compared by the system; a pass needs every deliverable opened. A malformed verdict is rewritten into the required format by one extra call; if QA cannot finish twice and the contract passed, the Task is accepted on its contract.

**Disputes**: a Specialist can dispute a QA finding with evidence. By default the Main Agent rules once; if it cannot, or the same Task is disputed again, execution pauses and the user decides with buttons (Settings → QA disagreements).

**Final QA** checks every requirement R1..Rn; each pass must name an evidence file and a location in it, or the check runs again.

## 6. Delivery, stopping and recovery

Every outcome (completed, paused, blocked, failed, stopped, resumed, QA dispute) is posted in the project chat with what happened and what to do, and buttons: open the deliverables folder, download everything as a ZIP, continue execution, settle a dispute, save as Playbook. Failure reasons are shown in the interface language.

The user can stop at any time; the running attempt is interrupted, finished work is kept, and "Continue execution" picks up the rest. After a backend restart, interrupted attempts are reconciled and active runs are requeued. One continuous run is capped at three hours (`LOCAL_AGENT_PROJECT_TIME_BUDGET_SECONDS`) and then pauses. When the worker meets a problem it cannot solve, it hands a recovery turn to the Main Agent (bounded per user message).

## 7. After delivery

- **Questions about results** ("what was the R² of the regression?") are answered from the Project's files (`services/project_results.py`); every number in the answer is checked against them, and a value that was never computed is reported as not computed.
- **Playbooks**: a project whose Tasks all passed can be saved, with the user's consent, as its requirement checklist, Task structure and the scripts that passed. A similar request later is planned from it, and each Specialist starts from the method that worked.

## The older formal path

Before 2.22 projects went through Discovery → Proposal → Team Plan → formal approval → execution authorisation, driven by chat commands (`plan team for proposal …`, `formally approve proposal …`). That code is still present for existing records and explicit commands, but new projects start from the project card. The old design is described in [archive/superseded](../releases/archive/superseded/).
