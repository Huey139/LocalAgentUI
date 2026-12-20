"""Agents may use different models. A model without Thinking (qwen2.5-coder:3b)
answers think=true with HTTP 400; the request must be retried without it."""
from __future__ import annotations

import asyncio

import pytest

import backend.core.ollama_native as native


class _Status(Exception):
    pass


class _Response:
    def __init__(self, status, body, text=""):
        self.status_code, self.body, self.text = status, body, text
    def raise_for_status(self):
        if self.status_code >= 400:
            raise _Status(f"HTTP {self.status_code}")
    def json(self):
        return self.body


class _Ollama:
    """Rejects `think` for models listed in no_think, and tools for models in no_tools."""
    def __init__(self, no_think=(), no_tools=()):
        self.no_think, self.no_tools, self.calls = set(no_think), set(no_tools), []
    async def post(self, url, json):
        self.calls.append(json)
        if json.get("think") and json["model"] in self.no_think:
            return _Response(400, {}, '{"error":"\\"%s\\" does not support thinking"}' % json["model"])
        if json.get("tools") and json["model"] in self.no_tools:
            return _Response(400, {}, '{"error":"registry.ollama.ai/library/%s does not support tools"}' % json["model"])
        return _Response(200, {"message": {"role": "assistant", "content": "ok"}, "done": True})


@pytest.fixture(autouse=True)
def _fresh_model_memory(monkeypatch):
    monkeypatch.setattr(native, "_MODELS_WITHOUT_THINKING", set())


def _chat(client, model, **extra):
    body = {"model": model, "messages": [{"role": "user", "content": "go"}], "stream": False, **extra}
    return asyncio.run(native.ollama_native_chat(client, "http://localhost:11434/v1", body, num_ctx=8192))


def test_model_without_thinking_is_retried_without_think_and_remembered():
    client = _Ollama(no_think={"qwen2.5-coder:3b"})
    result = _chat(client, "qwen2.5-coder:3b", think=True)
    assert result["choices"][0]["message"]["content"] == "ok"
    assert [call.get("think") for call in client.calls] == [True, None]
    assert native.model_supports_thinking("qwen2.5-coder:3b") is False

    # Later requests for that model skip `think` up front: one call, no 400.
    client.calls.clear()
    _chat(client, "qwen2.5-coder:3b", think=True)
    assert len(client.calls) == 1 and "think" not in client.calls[0]


def test_thinking_models_are_unaffected():
    client = _Ollama(no_think={"qwen2.5-coder:3b"})
    _chat(client, "qwen3.5:4b", think=True)
    assert len(client.calls) == 1 and client.calls[0]["think"] is True
    assert native.model_supports_thinking("qwen3.5:4b") is True


def test_model_without_tools_gives_an_actionable_error():
    client = _Ollama(no_tools={"gemma:2b"})
    tools = [{"type": "function", "function": {"name": "read_file", "parameters": {"type": "object"}}}]
    with pytest.raises(native.ModelCapabilityError, match="gemma:2b does not support tool calling"):
        _chat(client, "gemma:2b", tools=tools)
