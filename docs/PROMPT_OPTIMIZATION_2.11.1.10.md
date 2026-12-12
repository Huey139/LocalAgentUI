# Prompt Optimization — V2.11.1.10

## Scope
This patch reduces repeated wording in the Main Agent role prompt and System Core. It preserves the six-layer prompt assembly and the existing Project lifecycle, approval boundaries, routing, tool-permission model, and truthful-reporting requirements.

## Measured baseline
Using the application's `estimate_tokens()` function on `assemble_main_agent_prompt()` with the default, non-project session:

| Metric | V2.11.1.9 | V2.11.1.10 |
|---|---:|---:|
| Assembled prompt characters | 12,434 | 10,498 |
| Estimated prompt tokens | 4,145 | 3,500 |

This is a 15.6% reduction in the assembled base prompt estimate. It is not a measurement of the complete Ollama request: tool schemas, chat history, runtime context, project prompt and other request messages are additional.

## Files changed
- `backend/prompts/roles/main_agent.md`
- `backend/prompts/system/p1_system_core.md`
- `VERSION`
- `CHANGELOG.md`

## Intentionally unchanged
- P0 safety rules and P3 approved-global-rules mechanism
- P4 Project Prompt storage, approval and activation
- P5/P6 context assembly and six-layer ordering
- Tool schemas, tool routing, database schema and project lifecycle behavior
- Runtime `num_ctx`, `num_predict` and Thinking settings

## Verification
- `python3 -m compileall -q backend`: passed
- Focused prompt, dispatcher-routing and capability-permission tests: 17 passed
- Full suite: 270 passed; 1 failure in `test_chat_action_card_can_submit_and_approve_package_once` (initiation validation response missing `result.package`). This failure is outside the changed prompt files and was already present in the supplied V2.11.1.9 baseline.
