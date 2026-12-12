# Discovery Execution Routing — V2.11.1.13

## Problem
A turn can be classified by the conversation router as `new_project_discovery` and have `discovery_mode=True`, while the independent execution router still returns `direct_response`. The model then receives a conversational routing instruction despite Discovery tools being registered. This is a control-plane inconsistency, not a missing user requirement.

## Change 1 — Intent routing
`discovery_mode` is now included in the `project_tools` capability input to `classify_intent`. Therefore active/new Discovery turns become `tool_query` / `project` turns and the model is instructed to use the registered Discovery workflow tools. This does not enable Proposal or Project creation.

## Change 2 — Automatic Thinking policy
In `auto` mode, Main Agent Thinking remains disabled while any callable tool schemas are available, even if earlier tool evidence exists. Thinking can be enabled for complex synthesis only after tool dispatch is exhausted. Explicit `on` and `off` configuration overrides are unchanged.

## Regression tests
- Active Discovery + requirement follow-up must resolve to `tool_query`.
- Initial tool selection must not enable Thinking in auto mode.
- Tool execution must not enable Thinking while tools remain available.
- Complex synthesis may enable Thinking after tools are exhausted.
- Explicit Thinking overrides remain authoritative.

## Scope boundary
This patch fixes routing and generation-budget policy. It does not claim to guarantee a successful full Discovery plan for every local model. Data assessment, Discovery field completeness, and user approval continue to be governed by the existing backend services and validation gates.
