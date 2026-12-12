from backend.core.output_classification import (
    ACTION, EMPTY, INCOMPLETE, RESPONSE,
    classify_main_agent_output, is_user_deliverable,
)


def test_structured_tool_call_is_action_even_if_content_contains_narration():
    message = {
        "content": "I will inspect the file now.",
        "tool_calls": [{"function": {"name": "inspect_file", "arguments": "{}"}}],
    }
    assert classify_main_agent_output(message, "stop") == ACTION
    assert not is_user_deliverable(ACTION)


def test_complete_content_is_user_facing_response():
    message = {"content": "The analysis is complete.", "tool_calls": []}
    assert classify_main_agent_output(message, "stop") == RESPONSE
    assert is_user_deliverable(RESPONSE)


def test_length_terminated_content_is_incomplete_not_a_response():
    message = {"content": "I need to inspect the data and then", "tool_calls": []}
    assert classify_main_agent_output(message, "length") == INCOMPLETE
    assert not is_user_deliverable(INCOMPLETE)


def test_empty_output_is_not_deliverable():
    assert classify_main_agent_output({"content": "  ", "tool_calls": []}, "stop") == EMPTY
    assert not is_user_deliverable(EMPTY)


def test_empty_output_with_length_reason_is_still_incomplete_and_recoverable():
    assert classify_main_agent_output({"content": "", "tool_calls": []}, "length") == INCOMPLETE


def test_length_terminated_partial_tool_call_is_not_executed_as_action():
    message = {"content": "", "tool_calls": [{"function": {"name": "create_project", "arguments": "{"}}]}
    assert classify_main_agent_output(message, "length") == INCOMPLETE


def test_create_formal_project_is_explicit_formal_approval():
    from ..main import _is_explicit_natural_formal_approval
    assert _is_explicit_natural_formal_approval("创建正式 Project")
    assert _is_explicit_natural_formal_approval("创建正式项目")
