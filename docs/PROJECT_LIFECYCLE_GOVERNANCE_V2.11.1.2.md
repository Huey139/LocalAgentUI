# Project Lifecycle Governance — V2.11.1.2

## Purpose

A request to establish a project is not an instruction to begin substantive project execution. The Main Agent must keep the Chat in the Pre-Initiation workflow across clarification turns until a Proposal/Initiation Package is prepared and the Product Owner makes the formal decision.

## Lifecycle and stage gates

| Stage | Required work | Allowed actions | Exit condition |
|---|---|---|---|
| 1. Request / Discovery | Capture objective, success measures, constraints, available data and unresolved questions | Clarify requirements; inspect the conversation context | Sufficient information to draft the Proposal |
| 2. Pre-Initiation Planning | Business, Data and Technical Scope; Readiness; tasks/dependencies/milestones; deliverables and acceptance criteria; risks; resource analysis; proposed team and assignments | Draft and revise the Proposal/Initiation Package; bounded readiness checks only | Complete package prepared; UNKNOWN/BLOCKED items disclosed |
| 3. Product Owner Review | Validate package completeness and present assumptions, evidence, blockers and open decisions | Submit one approval request for the exact complete package version | Product Owner approves, requests changes or rejects |
| 4. Formal Project Approval | Persist approval and immutable baseline | Create formal Project and Baseline after backend confirmation | Approved Project exists |
| 5. Execution Authorisation | Confirm separate execution authority and active project instructions | Materialise approved team/task assignments after authorisation | Execution gate passes |
| 6. Execution & Monitoring | Validate each task's dependencies, assignment, data/resources, permissions and runtime; track progress against baseline | Execute eligible tasks; report status and evidence | Deliverables ready for acceptance |
| 7. Acceptance / Closure | Evaluate deliverables against acceptance criteria | Submit evidence and record Product Owner acceptance | Accepted / Closed |

## Pre-Initiation restrictions

- No substantive project analysis, model development, final deliverable production or execution dispatch before approval and execution authorisation.
- Temporary Specialist support is allowed only for explicitly bounded planning/readiness work (for example, checking the attached dataset's columns and date coverage to assess Data Readiness). It must not be represented as project execution.
- Do not create formal executable Tasks, Team Members or Assignments before the Initiation Package is approved.
- UNKNOWN is not READY. Blocking readiness items prevent a READY_FOR_APPROVAL claim; disclose the evidence gap and proposed resolution.
- Business, Data and Technical Scope, Project Plan and Team Plan are components of one Initiation Package and receive one Product Owner approval, not separate approvals.
- Formal Project Approval and Execution Authorisation are distinct gates.

## Multi-turn continuity

When a Chat starts a new-project request and the Main Agent asks clarification questions, subsequent user answers remain part of the same Pre-Initiation workflow even if the answer does not repeat the word "project". Do not reclassify such a follow-up as an unrelated temporary analysis task. The pending initiation context ends when the request is abandoned, a formal Project is bound, or the relevant Proposal lifecycle has otherwise been resolved.

## Progress reporting

Report the current stage and each milestone/task as Not Started, Ready, In Progress, Blocked or Completed. Include owner, dependency, evidence and blocker where available. Never invent percentages, dates, completion events or task assignments. A Specialist dispatch is not task completion.

## Change control

Routine adjustments within the approved baseline and delegated authority may be made by the Main Agent. Changes to objectives, scope, deliverables, material milestones, resources or acceptance criteria require a Change Request, impact analysis and Product Owner confirmation before implementation. Reassess only affected components; do not restart project initiation unnecessarily.
