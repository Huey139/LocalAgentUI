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


def test_native_payload_passes_think_as_top_level_flag():
    payload = build_native_chat_payload({
        "model": "qwen3:4b",
        "messages": [{"role": "user", "content": "call the discovery tool"}],
        "think": False,
        "stream": False,
    }, 20480)
    assert payload["think"] is False
    assert "think" not in payload["options"]


def test_native_response_exposes_finish_reason_and_only_thinking_diagnostics(monkeypatch):
    import backend.core.ollama_native as native
    logged = []
    monkeypatch.setattr(native, "log_payload", lambda event, data, **kwargs: logged.append((event, data)))
    client = _Client({
        "message": {"role": "assistant", "content": "", "thinking": "private reasoning text"},
        "done": True,
        "done_reason": "length",
        "prompt_eval_count": 100,
        "eval_count": 2048,
    })
    result = asyncio.run(ollama_native_chat(
        client, "http://localhost:11434",
        {"model": "qwen3:4b", "messages": [{"role": "user", "content": "analyze"}], "stream": False, "think": True},
        num_ctx=20480,
    ))
    assert result["choices"][0]["finish_reason"] == "length"
    assert result["diagnostics"]["thinking_characters"] == len("private reasoning text")
    assert result["choices"][0]["message"]["content"] == ""
    serialized_logs = json.dumps(logged, ensure_ascii=False)
    assert "private reasoning text" not in serialized_logs


def test_main_chat_accepts_model_unloaded_after_successful_inference(monkeypatch):
    from backend import main

    async def fake_native_chat(client, base_url, request_body, *, num_ctx, on_delta=None):
        assert num_ctx == 32768
        return {"choices": [{"message": {"role": "assistant", "content": "tool call ready"}}], "usage": {}}

    async def unloaded_status(_model):
        return {"loaded": False, "actual_runtime_context": None, "status_source": "ollama_api_ps"}

    monkeypatch.setattr(main, "_get_model_runtime_config", lambda _model: {"num_ctx": 32768, "model": "qwen3.5:4b"})
    monkeypatch.setattr(main, "ollama_native_chat", fake_native_chat)
    monkeypatch.setattr(main, "_ollama_runtime_status", unloaded_status)
    result = asyncio.run(main._stream_ollama_chat_completion(
        object(), {"model": "qwen3.5:4b", "messages": [], "stream": True}
    ))
    assert result["choices"][0]["message"]["content"] == "tool call ready"


def test_post_inference_verification_accepts_unavailable_observation(monkeypatch):
    from backend import main

    async def unavailable(_model):
        return {"loaded": False, "actual_runtime_context": None}

    monkeypatch.setattr(main, "_ollama_runtime_status", unavailable)
    result = asyncio.run(main._verify_post_inference_runtime_context("qwen3.5:4b", 32768, "test"))
    assert result["status"] == "unavailable"
    assert result["target_runtime_context"] == 32768


def test_ollama_http_error_logs_upstream_body_without_logging_prompt(monkeypatch):
    import logging
    import pytest
    import backend.core.ollama_native as native

    class ErrorResponse:
        status_code = 500
        text = '{"error":"simulated inference failure"}'
        def raise_for_status(self):
            raise RuntimeError("HTTP 500")

    captured = []
    monkeypatch.setattr(native.logger, "exception", lambda message, *args: captured.append((message, args)))

    async def run():
        await native._raise_for_status_with_diagnostics(
            ErrorResponse(), {"model": "qwen3.5:4b", "messages": [{"content": "private prompt"}]},
            transport="non_stream",
        )

    with pytest.raises(RuntimeError, match="HTTP 500"):
        asyncio.run(run())
    assert captured
    assert "simulated inference failure" in captured[0][1][-1]
    assert "private prompt" not in repr(captured)
