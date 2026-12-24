# Prompt architecture

How the system prompt of every model call is built, where each part comes from, and how prompts are versioned. Version 2.22.12. Code: `backend/prompts/prompt_manager.py`, `prompt_store.py`, `compact_profiles.py`, `backend/project_prompts.py`, `backend/core/language.py`, `backend/core/generation_profiles.py`.

## Layers

Prompts are written in English; each call gets a short layer that sets the language of what the model writes. Layers are joined with `---`.

| Layer | Content | Source |
|---|---|---|
| P0 | platform safety, trust boundaries, truthfulness | `prompts/system/p0_platform_safety.md` |
| P0.5 | verified runtime snapshot: model, tools available this call, folders and access switches | `context/runtime_environment.py` (no secrets, no business data) |
| P1 | product identity and operating principles | `prompts/system/p1_system_core.md` |
| P2 | the Agent's role | `prompts/roles/<agent_id>.md` |
| P3 | approved global rules | `prompts/global_rules/approved_global_rules.md` (skipped when empty in compact profiles) |
| P4 | the Project Prompt: objective, scope, deliverables, constraints | per project, `~/AgentWorkspace/.agent_state/project_prompts/<id>/project_prompt.md`; "not associated with a project" otherwise |
| P5 | session and task metadata: chat, project, model, work mode, task, local time and time zone, location, folders and access, P4 version; for the Main Agent the Specialist IDs | `context/context_manager.py` |
| Output language | which language the model writes in; source content keeps its own language; no mixing apart from proper nouns, names and code | `core/language.py` |
| P6 | the current user request or Task instruction, when there is one | the caller |

Process guidance (`prompts/process/*.md`) is added where a turn needs it: `main_capabilities` and `main_evidence` for ordinary Main Agent turns, `task_planning`, `planning_rules`, `planning_truth` and `replan_rules` for planning turns, `specialist_rules` and `qa_rules`/`qa_review` for Task work, `project_proposal` for turning a request into a project card, `main_routing` when a chat needs tools, `recovery_guide` for recovery turns. Reference cards (`prompts/reference/`), short rules of thumb tied to official documentation, are added to the Tasks they fit: `model_evaluation` to modelling Tasks.

## Three assembly profiles

| Profile | Used for | Layers |
|---|---|---|
| Full | ordinary Main Agent turns | P0, P0.5, P1, P2, P3, P4, P5, language, P6, plus process guidance, the Project's result index and the live execution state in a project chat |
| Compact planning | task planning, replanning, starting or continuing execution | P0, a one-line P0.5, P1, the planning role, P3 if not empty, a compact P4, a one-line P5, language, P6; only the planning tools are offered |
| Compact Specialist | one Project Task | P0, P2, the scope and deliverables part of P4 (about 800 characters), P5 with the full Task specification, Specialist or QA rules, language, P6 |

The compact profiles exist because a 4B model pays for every prompt token on every round, and long background made small models drift into acting like the Main Agent. The planner's own steps (think, interface, brief) use short dedicated system prompts in `services/planner.py`.

## Versions

- **Prompts above the project level** (system, roles, process, reference) are edited on the Prompts page. Defaults are the files in the repository; every save is an immutable version in `sys_prompt_versions`, and `sys_prompt_state` points at the one in use (none means the default). Restoring the default or an older version only moves the pointer. Each version records the hash of the default it was based on, so a release that changes a default flags the edited prompt for comparison. Prompts the workflow depends on have protected tokens (tool names, JSON keys, placeholders) that a version must keep. Defaults of an earlier release can be restored from `prompts/legacy/`.
- **The Project Prompt (P4)** is written when a project is created and activated when execution starts. Later changes are candidate versions that replace the active one only after the user approves them (Project → Project Prompt).
- The Prompts page also checks the assembled size against the input budget.

## Generation settings per step

`core/generation_profiles.py` fixes Thinking and sampling per step instead of leaving them to runtime defaults: thinking on for planning, recovery and the QA verdict; for Specialists on the first round and after a failed tool call; off for routine rounds and QA evidence gathering. Sampling follows the Qwen3 model card, and a fixed seed can be set (`LOCAL_AGENT_SEED`) so two runs of the same project behave alike. Settings → per-step thinking shows and overrides them.
