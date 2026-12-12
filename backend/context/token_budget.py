"""Derive per-call generation limits from the persisted runtime profile."""

from __future__ import annotations


def calculate_num_predict(
    *,
    output_reserve_tokens: int,
    context_window_tokens: int,
    estimated_input_tokens: int,
    safety_margin_tokens: int = 512,
) -> int:
    """Return a safe per-call output ceiling bounded by UI runtime settings.

    Output Token Reserve is the configured ceiling, not a promise that all of it
    can be generated on every call. The current prompt size and context window
    can reduce the usable amount. The function deliberately has no unrelated
    hard-coded 2048-token default.
    """
    reserve = max(0, int(output_reserve_tokens))
    context_window = max(1, int(context_window_tokens))
    input_tokens = max(0, int(estimated_input_tokens))
    safety = max(0, int(safety_margin_tokens))
    context_remaining = max(0, context_window - input_tokens - safety)
    return max(1, min(reserve, context_remaining))
