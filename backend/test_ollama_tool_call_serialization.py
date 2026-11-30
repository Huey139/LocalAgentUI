import copy
import json

from backend.main import _serialize_tool_calls_for_openai


def _message(arguments, call_id="call-1"):
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [{
            "id": call_id,
            "type": "function",
            "function": {"name": "example_tool", "arguments": arguments},
        }],
    }


def test_tool_call_dict_arguments_are_json_strings():
    source = [_message({"count": 2, "enabled": True})]
    result = _serialize_tool_calls_for_openai(source)
    encoded = result[0]["tool_calls"][0]["function"]["arguments"]
    assert isinstance(encoded, str)
    assert json.loads(encoded) == {"count": 2, "enabled": True}


def test_tool_call_string_arguments_are_not_double_encoded():
    raw = '{"query":"hello"}'
    result = _serialize_tool_calls_for_openai([_message(raw)])
    assert result[0]["tool_calls"][0]["function"]["arguments"] == raw


def test_empty_or_missing_arguments_become_empty_json_object():
    assert json.loads(_serialize_tool_calls_for_openai([_message({})])[0]["tool_calls"][0]["function"]["arguments"]) == {}
    missing = _message(None)
    assert _serialize_tool_calls_for_openai([missing])[0]["tool_calls"][0]["function"]["arguments"] == "{}"


def test_tool_arguments_preserve_unicode_and_json_escaping():
    value = {"text": '中文 "引号"', "path": r"C:\\Users\\Huey", "line": "first\\nsecond"}
    result = _serialize_tool_calls_for_openai([_message(value)])
    restored = json.loads(result[0]["tool_calls"][0]["function"]["arguments"])
    assert restored == value


def test_multiple_tool_calls_are_serialized_independently():
    message = _message({"a": 1})
    message["tool_calls"].append(_message({"b": "二"}, "call-2")["tool_calls"][0])
    result = _serialize_tool_calls_for_openai([message])
    assert json.loads(result[0]["tool_calls"][0]["function"]["arguments"]) == {"a": 1}
    assert json.loads(result[0]["tool_calls"][1]["function"]["arguments"]) == {"b": "二"}


def test_serialization_does_not_mutate_persisted_or_restored_history():
    original = [_message({"nested": {"value": 7}})]
    restored_history = copy.deepcopy(original)
    _serialize_tool_calls_for_openai(restored_history)
    assert restored_history == original
    assert isinstance(restored_history[0]["tool_calls"][0]["function"]["arguments"], dict)


def test_tool_result_continuation_round_trip():
    history = [
        _message({"city": "Auckland"}),
        {"role": "tool", "tool_call_id": "call-1", "name": "example_tool", "content": '{"ok":true}'},
    ]
    request_messages = _serialize_tool_calls_for_openai(history)
    assert isinstance(request_messages[0]["tool_calls"][0]["function"]["arguments"], str)
    assert request_messages[1] == history[1]
