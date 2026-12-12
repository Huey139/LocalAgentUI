# Task and Project QA Governance — V2.14.4.0

## Status model

Task work status and QA status are independent. `Completed` means the work passed the configured completion gate; QA state is stored in `sys_tasks.qa_status`.

- `not_tested`: QA required but no review has been recorded.
- `pending`: Specialist execution succeeded and Task-level QA is waiting.
- `in_progress`: QA review is blocked or still being investigated.
- `passed`: QA review passed.
- `failed`: QA review failed and the Task requires rework.
- `not_required`: legacy Task or Task explicitly created without QA requirement.

New Tasks created through the Task API require QA by default. Existing Tasks are grandfathered as `qa_required=0` during migration V023 so the upgrade does not unexpectedly halt in-flight projects.

## Execution completion gate

For QA-required Tasks, successful Specialist output moves the Task to `under_review` and `qa_status=pending`; it does not mark the Task Completed. Completion requires:

1. The latest `sys_task_executions.execution_status` is `succeeded`.
2. The corresponding latest `sys_task_execution_jobs.status` is `succeeded`.
3. A persisted QA review by an enabled QA Agent records `passed`.

Direct Task status updates and result acceptance enforce the same gate. An interrupted or failed latest execution cannot be accepted.

## QA review levels

Task review API: `POST /api/v1/tasks/{task_id}/qa-review` with `test_level=task`.

Project review API: `POST /api/v1/projects/{project_id}/qa-review` with `test_level` set to `integration`, `system`, `regression`, or `delivery`.

Project-level Delivery QA cannot pass while non-cancelled Tasks remain incomplete or required Task-level QA has not passed.

Each review stores reviewer Agent, Task/Project association, execution provenance where applicable, findings, evidence and timestamp in `sys_task_quality_reviews`.

## Current limitation

The persistence model, API gates and UI views are in place. The background execution worker does not yet automatically dispatch the QA Agent after every successful Specialist Task. The QA review API must be invoked by the QA workflow. Until that dispatch integration is added, the application correctly leaves QA-required Tasks in `under_review` rather than claiming they are Completed.
