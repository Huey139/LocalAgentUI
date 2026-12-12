# V2.10.8.7 Validation — Team Formation Finalization

## Log-confirmed root cause

The uploaded application/error logs show that the Team Formation intent was intercepted and the Team Planning service started. The model runtime log also confirms that `qwen3:4b` was prepared and verified with `num_ctx=16384`.

The Chat request then failed during finalization with:

`UnboundLocalError: cannot access local variable 'selected_model' where it is not associated with a value`

The exception occurred at the shared `_send_message_impl` finalizer when it unconditionally called `_unload_ollama_model_runtime(selected_model, ...)`. The Team Formation route bypassed the generic LLM branch where that local variable had previously been assigned.

## Changes

- Initialize `selected_model` as an optional local at the beginning of `_send_message_impl`.
- Set it to the configured Main Agent model before invoking Project Team Planning.
- Guard the final model-unload call when a route did not use a model.
- Keep context-usage persistence safe for specialized routes.

## Verification

- Focused tests cover Team Formation routing, response formatting, model cleanup control flow, Chat streaming, Project Workspace, Project Detail and Ollama Runtime.
- Python compile checks passed.
- `bash -n START_LOCAL_AGENT.command` passed.

## Important boundary

The logs prove that Team Formation service execution started, but the Chat finalization exception prevented the request from returning successfully. They do not prove whether the Team Plan was committed before the exception. After installing this patch, verify the Project → Team page and confirm the latest Team Plan ID/version. Do not infer formal team membership from a generated draft.
