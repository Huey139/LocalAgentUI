# Replan
- Do not trust old Completed status: judge by execution jobs/results. Keep history; never delete.
- Use create_project_task_plan with replace_existing=true (old tasks are retired, history kept, new tasks get new IDs). Then call start_or_resume_project_execution with reassign_all=true.
- Never mark tasks completed or bypass dependency validation to look executable. Report capability gaps and tool errors as they are.
