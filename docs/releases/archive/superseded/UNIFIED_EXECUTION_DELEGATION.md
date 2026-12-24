> **Superseded.** This describes an earlier design and is kept for history. The current description is [AGENTS_AND_TOOLS.md](../../../architecture/AGENTS_AND_TOOLS.md).

# Unified Execution & Specialist Delegation (V2.7.4)

## Purpose

Main Agent is the system-wide task orchestrator, not only a Project Manager. Every user request can follow one of three paths:

1. **Direct response** — Main Agent answers using the supplied conversation context.
2. **Direct tool execution** — Main Agent invokes a registered tool it is authorised to use.
3. **Temporary Specialist delegation** — Main Agent delegates a bounded ad-hoc task to an enabled Specialist and integrates the returned result into the current Chat.

Formal Project / Proposal governance is a separate business workflow and is not a prerequisite for ordinary queries, research, data inspection or analysis.

## Default Main Agent read capabilities

The following read-only tools are registered on every Main Agent turn:

- `sqlite_query`: one read-only SQL statement against the configured application database.
- `list_recent_chats`: list recent conversations and available rolling summaries for broad history requests.
- `search_chat_history`: keyword/phrase search across persisted Chat titles and messages.
- `get_chat_history`: retrieve an exact Chat transcript by Chat ID.

`sqlite_modify` is not a default capability. It is exposed only when the current request explicitly asks for a database modification and the existing request classifier identifies that operation. The SQLite authorizer continues to restrict query and modification statements separately.

## Temporary delegation

`delegate_to_specialist` is available alongside normal tool-oriented requests when at least one enabled Specialist has an assigned model. The model receives only the configured Specialist profiles and their effective tool list.

The default `task_scope` is `temporary`:

- No Project, Proposal, Milestone, formal Project Task or assignment is created.
- No Project execution authorisation or Active Project Prompt is required.
- No formal `task_id` may be supplied.
- The Specialist runs through the existing Agent Runtime and receives only tools allowed by its runtime permissions.
- The result is returned to Main Agent and then to the current Chat.
- A dispatch evidence record is written to `sys_execution_evidence`.

## Project-scoped dispatch

`task_scope=project` is reserved for execution of an existing formal Project Task. The Backend verifies that:

1. The current Chat is linked to a Project.
2. A Task ID is supplied.
3. The Task belongs to the Project linked to the Chat.
4. Project execution is authorised and the Active Project Prompt requirement is satisfied.

Project-scoped dispatch does not create a task. Project and task creation remain governed by the Project Manager and approval workflow.

## Specialist availability and permissions

A Specialist is dispatchable only when it is enabled and has an assigned model. The Agent Runtime resolves capability grants, direct tool grants and explicit denials. Read-only SQLite query is available by default unless explicitly denied; SQLite modification requires an explicit tool/capability grant. An Agent role prompt or descriptive capability label does not itself grant execution permission.

## Tool registration model

Built-in runtime tools are registered directly into the per-turn `ToolManager`; they are not required to have rows in `sys_tools` or `sys_agent_tools`. The `sys_tools` / `sys_agent_tools` tables are part of the persistent governance schema, while the current built-in runtime path uses Python registration and the owner-managed API tool catalogue. Custom API tools remain stored in the workspace Tool Registry (`tools.json`) and are loaded only when enabled and authorised.

## Audit

Main Agent persists temporary delegation outcomes in `sys_execution_evidence` using action `specialist.temporary_delegation`; Project-scoped dispatch uses `specialist.project_task_dispatch`. Chat history also retains the assistant tool call and corresponding tool result.

## Non-goals

- Temporary delegation does not create formal Project work.
- A Specialist cannot inherit or borrow Main Agent permissions.
- Delegation is not an approval bypass for destructive, external-impacting or formal Project execution actions.
- No Specialist may be represented as available when disabled or lacking a configured model.


## V2.7.4 reliability corrections

- Execute an explicitly supplied read-only SQL statement through `sqlite_query` in the backend preflight, rather than relying solely on the model to decide to call the function. The verified query result is passed into the model as current-turn database evidence and recorded in execution evidence.
- Detect when a user is answering the Proposal details explicitly requested by the immediately preceding Assistant message. In that case, expose `prepare_project_proposal` and instruct Main Agent to save the discussion draft instead of asking for the same details again or claiming the tool is unavailable.
- Keep these behaviours bounded: only one complete explicit SQL statement is extracted; the SQLite authorizer remains the read-only enforcement boundary; a Proposal detail follow-up is only recognised when the previous Assistant message asked for Proposal inputs.
