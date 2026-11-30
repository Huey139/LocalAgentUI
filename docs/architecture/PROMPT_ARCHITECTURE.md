# Prompt Architecture (V2.8.8)

This document describes the prompt assembly implemented in V2.8.8. It distinguishes **instruction layers** from **runtime evidence** and from conversation history. The layer names are architectural labels; they do not imply that every source of context is owned by one manager.

## 1. Runtime assembly order

`backend/prompts/prompt_manager.py` builds the shared prompt for Main Agent and Specialist Agent Runtime in this order:

| Order | Layer | Source | Responsibility |
|---:|---|---|---|
| 1 | P0 | `backend/prompts/system/p0_platform_safety.md` | Safety, trust boundaries, permissions and truthfulness constraints |
| 2 | P0.5 | `backend/context/runtime_environment.py` | Backend-verified runtime environment snapshot |
| 3 | P1 | `backend/prompts/system/p1_system_core.md` | Product identity and system operating principles |
| 4 | P2 | `backend/prompts/roles/<agent_id>.md` | Role-specific instructions for Main Agent or the selected Specialist |
| 5 | P3 | `backend/prompts/global_rules/approved_global_rules.md` | Approved cross-project rules; a fallback is used when no file is available |
| 6 | P4 | Project Prompt resolved by `project_id` | Project-specific instructions; a non-project invocation receives a “not associated” placeholder |
| 7 | P5 | Runtime/session and task metadata | Chat/session identifiers, Project ID, model, work mode, task ID, local time/time zone, workspace access flags and bounded task context |
| 8 | P6 | Current instruction, when supplied | Current user request for Main Agent or assigned task instruction for a Specialist |

P0.5 is an additional runtime-injection layer between P0 and P1. It is **not** a replacement for P0 and is not an additional numbered instruction layer in the P0–P6 sequence. P6 is appended only when `current_instruction` is not `None`.

## 2. Main Agent and Specialist composition

Both Main Agent and Specialist Agent Runtime use `assemble_runtime_prompt()`.

- **Main Agent:** P2 loads `main_agent.md`; P6 contains the current user request when supplied. Main Agent P5 may also include the registered Specialist ID catalogue and formal Project catalogue as reference metadata.
- **Specialist Agent:** P2 loads that Specialist's role prompt; P6 contains the task instruction assigned by Main Agent when supplied. The Specialist receives only the runtime tools and permissions made available to that invocation.
- P0, P1 and P3 are shared. P2 varies by Agent. P4 is selected by Project ID. P5 and P6 vary by invocation.

The shared prompt builder does not grant tools or permissions. Tool availability and permission enforcement remain backend responsibilities.

## 3. P0.5 — verified runtime environment

`build_runtime_environment()` creates an invocation-scoped snapshot. The snapshot can include:

- Operating system and Python version.
- Ollama-compatible endpoint summary and selected model.
- SQLite database existence, inspection status and schema version.
- Workspace and authorised project roots, plus read/write flags.
- System capability availability and the tools available/allowed for the current Agent invocation.

The formatted P0.5 block is deliberately compact. It excludes credentials, environment-variable values, user business records and arbitrary filesystem contents.

**P0.5 is evidence, not authorisation.** A database being present does not grant write access; a path appearing in the snapshot does not grant unrestricted filesystem access. Only supplied tools and backend-enforced permissions are callable.

## 4. P4 — Project Prompt resolution and lifecycle

P4 is resolved from a trusted `project_id` through the Project Prompt loader. It is not selected from a Chat title, recency, or a guessed project association.

- A Project Prompt is stored under the project-specific prompt location keyed by Project ID.
- Project Prompt status and version metadata are included in the prompt context.
- A Project Prompt in `pending_review` is not equivalent to an approved/active prompt baseline.
- A non-project request receives a P4 placeholder stating that it is not associated with a Project.
- A global or ambiguous multi-project request must not silently inherit an unrelated Project Prompt.

Project Prompt content describes project scope and domain instructions. It does not grant filesystem, database, tool or execution permissions.

## 5. P5 — session and task metadata

P5 is a compact metadata block, not a duplicate of the complete Chat history. It can include:

- Chat and session identifiers.
- Project ID and Project Prompt status/version.
- Selected model and work mode (`chat`, `project` or `temporary_task`).
- Task ID and bounded task description/context, when supplied.
- Local timestamp and time-zone name.
- Workspace/project roots and read/write flags.
- For Main Agent, reference-only Specialist and Project catalogues.

Conversation history and rolling summaries are assembled separately by the conversation request path; they should not be described as fields wholly managed by `context_manager.py`.

## 6. Prompt layers versus context sources

P0–P6 describe **instructions and invocation metadata**. Other information is supplied through separate runtime paths:

| Source | V2.8.8 handling |
|---|---|
| Runtime environment | P0.5 snapshot from `runtime_environment.py` |
| Session/task metadata | P5 built from `context_manager.py` and runtime inputs |
| Project instructions | P4 loaded by Project ID |
| Current Chat history | Loaded and selected by `conversation_manager.py` and request assembly in `main.py` |
| Rolling Chat summary | Loaded separately and included as historical reference, not as instructions |
| Cross-Chat context | Conditionally retrieved in `main.py` and appended to the system context |
| Durable Global/Project Memory | Curated `sys_memory_items`, selectively retrieved when cross-Chat retrieval is triggered |

These sources are related, but they are not all prompt layers and are not all controlled by one unified Context Manager.

## 7. Implementation boundary

In V2.8.8, prompt assembly is centralised in `prompt_manager.py`, but context responsibilities remain distributed:

- `prompt_manager.py`: P0–P6 and P0.5 prompt assembly.
- `runtime_environment.py`: verified, secret-free environment snapshot.
- `context_manager.py`: compact P5 session metadata and task-context formatting.
- `conversation_manager.py`: token estimation, history selection, message conversion and final message assembly helpers.
- `main.py`: orchestration of Chat history loading, rolling summaries, conditional cross-Chat retrieval, runtime budget settings, request assembly, context reporting and token-usage persistence.

A future dedicated Context Manager / Memory Manager may consolidate these responsibilities. That is a target architecture, not a claim that V2.8.8 already contains a single end-to-end manager for all context and memory operations.
