from __future__ import annotations

import asyncio
import json

from backend.core.ollama_native import build_native_chat_payload, ollama_native_chat


def test_native_payload_always_carries_runtime_num_ctx():
    payload = build_native_chat_payload({
        "model": "qwen3:4b",
        "messages": [{"role": "user", "content": "hello"}],
        "stream": True,
        "options": {"temperature": 0.2, "num_ctx": 4096},
        "tool_choice": "auto",
    }, 16384)
    assert payload["options"]["num_ctx"] == 16384
    assert payload["options"]["temperature"] == 0.2
    assert "tool_choice" not in payload


def test_native_payload_converts_openai_tool_history():
    payload = build_native_chat_payload({
        "model": "qwen3:4b",
        "messages": [
            {"role": "assistant", "content": "", "tool_calls": [{
                "id": "call-1", "type": "function",
                "function": {"name": "read_file", "arguments": '{"path":"sales.csv"}'},
            }]},
            {"role": "tool", "tool_call_id": "call-1", "name": "read_file", "content": "rows=10"},
        ],
    }, 16384)
    assert payload["messages"][0]["tool_calls"][0]["function"]["arguments"] == {"path": "sales.csv"}
    assert payload["messages"][1]["tool_name"] == "read_file"


class _Response:
    def __init__(self, body):
        self.body = body
    def raise_for_status(self):
        return None
    def json(self):
        return self.body


class _Client:
    def __init__(self, body):
        self.body = body
        self.calls = []
    async def post(self, url, json):
        self.calls.append((url, json))
        return _Response(self.body)


def test_native_nonstream_chat_uses_api_chat_and_normalizes_tool_calls():
    client = _Client({
        "message": {
            "role": "assistant", "content": "",
            "tool_calls": [{"function": {"name": "read_file", "arguments": {"path": "a.csv"}}}],
        },
        "prompt_eval_count": 23, "eval_count": 4, "done": True,
    })
    result = asyncio.run(ollama_native_chat(
        client, "http://localhost:11434/v1",
        {"model": "qwen3:4b", "messages": [{"role": "user", "content": "read"}], "stream": False},
        num_ctx=16384,
    ))
    url, body = client.calls[0]
    assert url == "http://localhost:11434/api/chat"
    assert body["options"]["num_ctx"] == 16384
    call = result["choices"][0]["message"]["tool_calls"][0]
    assert call["function"]["name"] == "read_file"
    assert json.loads(call["function"]["arguments"]) == {"path": "a.csv"}
    assert result["usage"] == {"prompt_tokens": 23, "completion_tokens": 4}


def test_main_chat_fails_closed_when_live_context_does_not_match(monkeypatch):
    from backend import main
    import pytest

    async def fake_native_chat(client, base_url, request_body, *, num_ctx, on_delta=None):
        assert num_ctx == 16384
        return {"choices": [{"message": {"role": "assistant", "content": "should not be accepted"}}], "usage": {}}

    async def wrong_live_status(_model):
        return {"loaded": True, "actual_runtime_context": 4096, "status_source": "ollama_api_ps"}

    monkeypatch.setattr(main, "_get_model_runtime_config", lambda _model: {"num_ctx": 16384, "model": "qwen3:4b"})
    monkeypatch.setattr(main, "ollama_native_chat", fake_native_chat)
    monkeypatch.setattr(main, "_ollama_runtime_status", wrong_live_status)
    with pytest.raises(RuntimeError, match="expected 16384, got 4096"):
        asyncio.run(main._stream_ollama_chat_completion(
            object(), {"model": "qwen3:4b", "messages": [], "stream": True}
        ))
