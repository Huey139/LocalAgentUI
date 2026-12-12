from __future__ import annotations


def resolve_main_thinking(
    policy: str,
    *,
    complex_turn: bool,
    has_tool_evidence: bool,
    available_tool_count: int,
) -> bool:
    """Resolve Main Agent Thinking without starving pending tool execution.

    Explicit ``on``/``off`` settings remain authoritative. In ``auto`` mode,
    Thinking is reserved for synthesis after the current turn has no callable
    tools left. This keeps Discovery and other tool workflows action-oriented.
    """
    value = str(policy or "auto").strip().lower()
    if value == "on":
        return True
    if value == "off":
        return False
    if value != "auto":
        value = "auto"
    return bool(complex_turn and has_tool_evidence and int(available_tool_count or 0) == 0)
