"""V2.22.5.3: a transient Ollama failure (runner died → 500 "…: EOF", broken connection) is retried
with backoff before the turn fails; permanent errors and requests that already streamed text are not."""
from __future__ import annotations

import asyncio

import httpx
import pytest

from backend.core import ollama_native


def _error(status, body):
    error = httpx.HTTPStatusError("boom", request=httpx.Request("POST", "http://x/api/chat"), response=httpx.Response(status))
    error.ollama_status_code = status
    error.ollama_error_body = body
    return error


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    monkeypatch.setattr(ollama_native, "TRANSIENT_RETRY_DELAYS", (0.0, 0.0))


def _run(failures, *, stream_first=False, on_delta=None):
    calls = []

    async def call(delta):
        calls.append(1)
        if len(calls) <= len(failures):
            if stream_first and delta:
                await delta({"type": "delta", "content": "partial"})
            raise failures[len(calls) - 1]
        return {"ok": True}

    return calls, asyncio.run(ollama_native._with_transient_retries(call, on_delta, model="m"))


def test_a_dead_runner_is_retried_and_the_call_succeeds():
    calls, result = _run([_error(500, '{"error":"Post \\"http://127.0.0.1:50179/v1/completions\\": EOF"}'),
                          httpx.RemoteProtocolError("Server disconnected without sending a response.")])
    assert result == {"ok": True} and len(calls) == 3


def test_retries_stop_after_two_and_the_error_is_raised():
    with pytest.raises(httpx.HTTPStatusError):
        _run([_error(500, "EOF")] * 3)


@pytest.mark.parametrize("status,body", [(400, "does not support thinking"), (500, "model requires more system memory (5.1 GiB)")])
def test_permanent_errors_are_not_retried(status, body):
    calls = []

    async def call(delta):
        calls.append(1)
        raise _error(status, body)

    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(ollama_native._with_transient_retries(call, None, model="m"))
    assert len(calls) == 1


def test_a_request_that_already_streamed_text_is_not_repeated():
    seen = []

    async def on_delta(event):
        seen.append(event)

    with pytest.raises(httpx.HTTPStatusError):
        _run([_error(500, "EOF")], stream_first=True, on_delta=on_delta)
    assert len(seen) == 1


def test_the_user_sees_a_plain_explanation_not_the_raw_http_error():
    message = ollama_native.friendly_model_error(_error(500, "EOF"), zh=True)
    assert "自动重试两次" in message and "HTTPStatusError" not in message
    assert "内存不够" in ollama_native.friendly_model_error(_error(500, "model requires more system memory"), zh=True)
