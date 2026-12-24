# Database

SQLite at `data/local_agent.db` (`LOCAL_AGENT_DB_PATH`), schema version **28**, 77 tables. The schema version is separate from the application version.

## Migrations

`backend/db/migration_manager.py` applies `backend/db/migrations/v001…v028` in order at startup, each in one transaction, and records it with a checksum in `sys_schema_migrations`. An applied migration whose file has changed stops startup with a checksum error: applied migrations are never edited, a change is a new migration. `backend/db/schema_validator.py` checks the result before the API accepts requests. `RESET_TEST_DATA.command` clears chats, projects, Tasks, workflows, artifacts and execution history and keeps the Agent, tool and permission configuration; it makes a timestamped backup first.

## Tables by area

| Area | Tables |
|---|---|
| Chats | `sys_chats`, `sys_chat_messages`, `sys_chat_summaries`, `sys_chat_compactions`, `sys_chat_turn_requests` (idempotent turns), `sys_context_usage`, `sys_business_contexts` (what a chat is bound to), `sys_conversation_workflows` |
| Memory and knowledge | `sys_memory_items`, `sys_project_knowledge`, `sys_playbooks`, `sys_project_playbook_links`; schema only, not used at runtime: `sys_chat_memory_items`, `sys_memory_versions`, `sys_memory_consolidation_jobs` |
| Projects | `sys_projects`, `sys_project_lifecycle`, `sys_project_requirements` (R1..Rn), `sys_project_resource_bindings` and `sys_project_resource_requirements` (input files), `sys_project_workspace_state`, `sys_project_orchestration_contexts` (the Main Agent's bounded project snapshot), `sys_project_plan_versions`, `sys_plan_change_logs` |
| Tasks | `sys_tasks` (with the Task specification), `sys_task_dependencies`, `sys_task_assignments`, `sys_task_requirements`, `sys_task_resource_bindings` |
| Execution | `sys_project_execution_runs`, `sys_task_executions`, `sys_task_execution_jobs` (one per attempt), `sys_task_execution_contexts`, `sys_task_execution_messages` (the attempt's transcript), `sys_task_execution_checkpoints`, `sys_task_execution_results`, `sys_workflow_runs`, `sys_workflow_steps`, `sys_workflow_events`, `sys_workflow_checkpoints` |
| Checks and QA | `sys_task_check_results` (contract checks run by the system), `sys_task_quality_reviews` (QA verdicts and evidence), `sys_test_records` |
| Files | `sys_artifacts` (registered outputs with checksum and versions), `sys_workspaces`, `sys_resources`, `sys_resource_versions`, `sys_resource_access`, `sys_data_imports` |
| Agents, tools, prompts | `sys_agents`, `sys_agent_tools`, `sys_tools`, `sys_tool_versions`, `sys_tool_executions`, `sys_prompt_versions`, `sys_prompt_state` |
| Teams | `sys_teams`, `sys_team_members`, `sys_team_plans` |
| Evidence and audit | `sys_execution_evidence`, `sys_activity_logs`, `sys_progress_records`, `sys_decisions`, `sys_business_decision_registry`, `sys_approval_requests`, `sys_risks`, `sys_deliverables` |
| Older proposal and discovery path | `sys_project_proposals`, `sys_project_initiation_packages`, `sys_project_discoveries`, `sys_discovery_workflow_runs`, `sys_discovery_workflow_stages`, `sys_discovery_workflow_events`, `sys_project_baselines`, `sys_project_baseline_items`, `sys_project_scope_versions` |

Settings, keys, Agent configuration and Project Prompts are files under `~/AgentWorkspace/.agent_state/`, not tables ([Context and files](CONTEXT_AND_FILES.md)).
