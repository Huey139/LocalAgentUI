"""Per-step generation settings: Thinking, sampling and a fixed seed.

Before this, Specialist and QA requests set neither Thinking nor sampling, so
every run used the runtime defaults and two runs of the same project produced
different scripts. Each step now has an explicit setting:

step            Thinking  why
--------------  --------  -----------------------------------------------------
main_planning   on        the Task Plan decides everything downstream
main_recovery   on        diagnosing a failure needs reasoning
main_chat       policy    unchanged (LOCAL_AGENT_MAIN_THINK_MODE)
specialist      first round and after a failed tool call; off for routine rounds
qa_inspect      off       gathering evidence with tools
qa_verdict      on        the final judgement

Sampling follows the Qwen3 model card (Thinking: temperature 0.6, top_p 0.95,
top_k 20, presence_penalty 0; non-thinking: 0.7 / 0.8 / 20 / 1.5) and is only
applied to Qwen3-family models; others keep their defaults. A fixed seed makes
repeated runs of the same request far more repeatable.

A Thinking call is capped (num_predict) so hidden reasoning cannot run away; the
callers retry once with Thinking off when the cap is hit without output.
num_ctx is deliberately NOT varied per step: on Ollama a different num_ctx
reloads the model, which on an 8 GB machine costs more than it saves.

Environment overrides: LOCAL_AGENT_THINK_<STEP>=on|off (e.g. LOCAL_AGENT_THINK_SPECIALIST=off),
LOCAL_AGENT_SEED (number, or "off"), LOCAL_AGENT_THINK_NUM_PREDICT (default 6144),
LOCAL_AGENT_SAMPLING=off to send no sampling options at all.
"""
from __future__ import annotations

import os
from typing import Any

STEP_THINK_DEFAULTS = {
    "main_planning": True,
    "main_recovery": True,
    "specialist_first": True,
    "specialist_after_error": True,
    "specialist": False,
    "qa_inspect": False,
    "qa_verdict": True,
}

_THINKING_SAMPLING = {"temperature": 0.6, "top_p": 0.95, "top_k": 20, "presence_penalty": 0.0}
_PLAIN_SAMPLING = {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "presence_penalty": 1.5}


def _flag(name: str) -> bool | None:
    value = os.getenv(name, "").strip().lower()
    if value in {"1", "on", "true", "yes"}:
        return True
    if value in {"0", "off", "false", "no"}:
        return False
    return None


def step_thinking(step: str) -> bool:
    override = _flag(f"LOCAL_AGENT_THINK_{step.upper()}")
    if override is None and step.startswith("specialist_"):
        override = _flag("LOCAL_AGENT_THINK_SPECIALIST")
    if override is not None:
        return override
    return STEP_THINK_DEFAULTS.get(step, False)


def is_qwen3_family(model: str) -> bool:
    name = str(model or "").lower()
    return name.startswith("qwen3") or "/qwen3" in name


def seed() -> int | None:
    value = os.getenv("LOCAL_AGENT_SEED", "42").strip().lower()
    if value in {"", "off", "none", "random"}:
        return None
    try:
        return int(value)
    except ValueError:
        return 42


def thinking_num_predict() -> int:
    try:
        return max(1024, int(os.getenv("LOCAL_AGENT_THINK_NUM_PREDICT", "6144")))
    except ValueError:
        return 6144


def generation_options(model: str, *, think: bool) -> dict[str, Any]:
    """Ollama ``options`` for one request (sampling + seed; never num_ctx)."""
    options: dict[str, Any] = {}
    if (_flag("LOCAL_AGENT_SAMPLING") is not False) and is_qwen3_family(model):
        options.update(_THINKING_SAMPLING if think else _PLAIN_SAMPLING)
    value = seed()
    if value is not None:
        options["seed"] = value
    return options


def apply_step(body: dict[str, Any], model: str, step: str, *, think: bool | None = None) -> dict[str, Any]:
    """Set think/options/num_predict on a request body for ``step`` and return it."""
    enabled = step_thinking(step) if think is None else bool(think)
    body["think"] = enabled
    options = dict(body.get("options") or {})
    options.update(generation_options(model, think=enabled))
    body["options"] = options
    if enabled and "num_predict" not in body:
        body["num_predict"] = thinking_num_predict()
    return body


def describe() -> dict[str, Any]:
    """Current effective settings, for diagnostics/UI."""
    return {
        "steps": {step: step_thinking(step) for step in STEP_THINK_DEFAULTS},
        "seed": seed(),
        "thinking_num_predict": thinking_num_predict(),
        "sampling": "qwen3_model_card" if _flag("LOCAL_AGENT_SAMPLING") is not False else "runtime_default",
    }
