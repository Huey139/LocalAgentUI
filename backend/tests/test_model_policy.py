from backend.core.model_policy import resolve_main_thinking


def test_auto_disables_thinking_while_tools_remain_even_after_tool_evidence():
    assert not resolve_main_thinking(
        "auto", complex_turn=True, has_tool_evidence=True, available_tool_count=13
    )


def test_auto_enables_thinking_for_complex_synthesis_after_tools_are_exhausted():
    assert resolve_main_thinking(
        "auto", complex_turn=True, has_tool_evidence=True, available_tool_count=0
    )


def test_auto_disables_thinking_for_initial_tool_selection():
    assert not resolve_main_thinking(
        "auto", complex_turn=True, has_tool_evidence=False, available_tool_count=13
    )


def test_explicit_thinking_override_is_preserved():
    assert resolve_main_thinking(
        "on", complex_turn=False, has_tool_evidence=False, available_tool_count=3
    )
    assert not resolve_main_thinking(
        "off", complex_turn=True, has_tool_evidence=True, available_tool_count=0
    )
