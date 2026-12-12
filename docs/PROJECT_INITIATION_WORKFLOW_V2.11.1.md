# Project Initiation Workflow — V2.11.1

## Policy

LocalAgentUI uses **Plan First → Approve Once → Execute with Governance**.

Before a formal Project is created, Main Agent prepares one Project Initiation Package containing:

- Business, Data and Technical Scope snapshots
- Evidence-based Readiness Assessment
- Project Plan (tasks, dependencies and milestones)
- Resource Analysis
- Proposed Team and Task Assignment Plan
- Deliverables, risks and acceptance criteria

The Product Owner makes one decision on the complete package. Scope components are versioned independently but are not submitted for separate Product Owner approvals.

After approval, LocalAgentUI creates the formal Project, materialises the three approved Scope versions, stores the approved Task Plan and creates an immutable Project Baseline. Team Plan is marked owner-approved as part of this package; formal Team Members and Task Assignments remain a post-approval materialisation step.

Changes requested by the Product Owner create a new Initiation Package version. The previously submitted package is retained as history. A pending package cannot be edited.

## Readiness gate

The package can be submitted only when `readiness.status` is `ready` or `partially_ready` and `blocking_items` is empty. `unknown` and `blocked` are not approval-ready. Non-blocking assumptions and warnings should remain explicit in the package.

## API

### Save or update the current draft package

`PUT /api/v1/proposals/{proposal_id}/initiation-package`

Request body:

```json
{
  "created_by": "main_agent",
  "package": {
    "summary": "Project summary",
    "scope": {
      "business": {},
      "data": {},
      "technical": {}
    },
    "readiness": {
      "status": "ready",
      "items": [],
      "blocking_items": []
    },
    "project_plan": {},
    "resource_analysis": {},
    "team_plan": {},
    "deliverables": [],
    "risks": [],
    "acceptance_criteria": []
  }
}
```

### Read latest package

`GET /api/v1/proposals/{proposal_id}/initiation-package`

### Submit for the single Product Owner decision

`POST /api/v1/proposals/{proposal_id}/submit-initiation`

This creates one `sys_approval_requests` row with `subject_type='project_proposal'` and an `approval_type='project_initiation'` payload. The decision is made through the existing proposal decision endpoint:

`POST /api/v1/proposals/{proposal_id}/decision`

```json
{"action": "approve", "comment": "Approved"}
```

`request_changes` retains the submitted package version and allows a revised package to be created as the next version. `reject` closes the proposal.

### Read the approved Project Baseline

`GET /api/v1/projects/{project_id}/baseline`

The response includes the immutable baseline snapshot and baseline items, including the three approved Scope version IDs.

## Compatibility

- V001–V015 remain unchanged.
- Legacy proposal formal approval without an Initiation Package remains available for compatibility with existing records and tests. New workflow clients should use `submit-initiation` and the single decision endpoint.
- Direct Scope submit/approve API actions are rejected. Scope components are approved through the Initiation Package or a future approved Project Change Request.
- Project execution authorisation remains separate from Project Initiation approval.
