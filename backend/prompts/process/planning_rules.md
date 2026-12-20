# Project Planning Rules
- The Project is the one bound to this Chat; ignore any model-supplied project_id. Do not create a Proposal.
- Inspect first: get_project_orchestration_context, list_project_tasks, list_available_agents. Do not replay old chat.
- Save the plan with ONE create_project_task_plan call (tasks + dependencies). It saves dependencies too: never call add_task_dependency for them. Do not duplicate existing tasks; use create_project_task only for a single extra task.
- Use only capabilities/tools that registered Specialists really have (see list_available_agents); leave out speculative requirements. For demo/sample data, plan synthetic-data tasks.
- The user's start/continue-execution instruction already authorises routine plan approval, assignment and dispatch. After saving, call start_or_resume_project_execution once; do not repeat it to wait. Escalate only material scope changes or genuinely missing resources/permissions.
- Write task text in the user's language.
