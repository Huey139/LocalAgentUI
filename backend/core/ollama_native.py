from __future__ import annotations

import json
import uuid
import logging
import time
from typing import Any

from .logging_config import log_payload

logger = logging.getLogger("local_agent.runtime")



async def _raise_for_status_with_diagnostics(response: Any, payload: dict[str, Any], *, transport: str) -> None:
    """Raise HTTP errors while retaining a bounded Ollama error body for diagnosis.

    Do not log prompts or message contents here; Ollama's error body is the
    useful upstream diagnostic and is truncated to keep logs bounded.
    """
    try:
        response.raise_for_status()
    except Exception:
        body = "<unavailable>"
        try:
            if hasattr(response, "aread"):
                await response.aread()
            raw = getattr(response, "text", "")
            if isinstance(raw, str) and raw:
                body = raw[:2000]
        except Exception as read_error:
            body = f"<unable to read upstream response body: {type(read_error).__name__}>"
        logger.exception(
            "[OLLAMA_HTTP_ERROR] status=%s model=%s transport=%s error_body=%r",
            getattr(response, "status_code", None), payload.get("model"), transport, body,
        )
        raise

def ollama_api_root(base_url: str) -> str:
    return base_url.rstrip("/").removesuffix("/v1")


def _native_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    converted: list[dict[str, Any]] = []
    for source in messages:
        if not isinstance(source, dict):
            continue
        item: dict[str, Any] = {"role": source.get("role", "user"), "content": source.get("content") or ""}
        if source.get("images"):
            item["images"] = source["images"]
        if source.get("name") and item["role"] == "tool":
            item["tool_name"] = source["name"]
        calls = source.get("tool_calls")
        if item["role"] == "assistant" and isinstance(calls, list):
            native_calls = []
            for call in calls:
                function = call.get("function", {}) if isinstance(call, dict) else {}
                arguments = function.get("arguments", {})
                if isinstance(arguments, str):
                    try:
                        arguments = json.loads(arguments) if arguments.strip() else {}
                    except json.JSONDecodeError:
                        arguments = {}
                native_calls.append({"function": {
                    "name": str(function.get("name") or ""),
                    "arguments": arguments if isinstance(arguments, dict) else {},
                }})
            if native_calls:
                item["tool_calls"] = native_calls
        converted.append(item)
    return converted


def _strip_embedded_thinking(content: str) -> str:
    """Remove Qwen-style reasoning accidentally emitted in Content when think=false.

    Some local models place private reasoning in ordinary Content and append only
    a closing </think> marker. In that case discard the prefix rather than expose it.
    """
    import re
    value = str(content or "")
    # Complete tagged blocks can appear before or between user-facing segments.
    value = re.sub(r"<think>.*?</think>", "", value, flags=re.IGNORECASE | re.DOTALL)
    # Qwen3 may emit an unclosed reasoning prefix followed by a lone closing tag.
    closing = re.search(r"</think\s*>", value, flags=re.IGNORECASE)
    if closing:
        value = value[closing.end():]
    # Do not show dangling tag fragments.
    value = re.sub(r"</?think\s*>", "", value, flags=re.IGNORECASE)
    return value.strip()


def _normalise_native_tool_calls(calls: Any) -> list[dict[str, Any]]:
    result = []
    if not isinstance(calls, list):
        return result
    for call in calls:
        function = call.get("function", {}) if isinstance(call, dict) else {}
        if not isinstance(function, dict) or not function.get("name"):
            continue
        arguments = function.get("arguments", {})
        if not isinstance(arguments, str):
            arguments = json.dumps(arguments if isinstance(arguments, dict) else {}, ensure_ascii=False)
        result.append({
            "id": f"ollama-call-{uuid.uuid4().hex}",
            "type": "function",
            "function": {"name": str(function["name"]), "arguments": arguments},
        })
    return result


def build_native_chat_payload(request_body: dict[str, Any], num_ctx: int) -> dict[str, Any]:
    """Build a native Ollama /api/chat request; OpenAI-compatible chat cannot set num_ctx."""
    payload: dict[str, Any] = {
        "model": request_body["model"],
        "messages": _native_messages(request_body.get("messages") or []),
        "stream": bool(request_body.get("stream", True)),
        "options": {"num_ctx": int(num_ctx)},
    }
    for key in ("temperature", "top_p", "seed", "stop", "num_predict", "repeat_penalty"):
        if key in request_body:
            payload["options"][key] = request_body[key]
    options = request_body.get("options")
    if isinstance(options, dict):
        payload["options"].update({k: v for k, v in options.items() if k != "num_ctx"})
    # Ollama's native API accepts `think` at the request top level (not in
    # `options`). Keep it explicit so task policy can disable hidden reasoning
    # for tool-selection turns without changing the model's global default.
    if isinstance(request_body.get("think"), bool):
        payload["think"] = request_body["think"]
    if request_body.get("tools"):
        payload["tools"] = request_body["tools"]
    response_format = request_body.get("response_format")
    if isinstance(response_format, dict) and response_format.get("type") == "json_object":
        payload["format"] = "json"
    elif isinstance(response_format, dict) and response_format.get("type") == "json_schema":
        schema = response_format.get("json_schema", {}).get("schema")
        if isinstance(schema, dict):
            payload["format"] = schema
    return payload


async def ollama_native_chat(
    client: Any,
    base_url: str,
    request_body: dict[str, Any],
    *,
    num_ctx: int,
    on_delta=None,
) -> dict[str, Any]:
    """Call native /api/chat and normalize its response to the app's OpenAI-shaped internal contract."""
    payload = build_native_chat_payload(request_body, num_ctx)
    root = ollama_api_root(base_url)
    content_parts: list[str] = []
    tool_calls: list[dict[str, Any]] = []
    usage: dict[str, int] = {}
    finish_reason: str | None = None
    thinking_characters = 0
    stream_started = time.monotonic()
    log_payload("ollama_chat_request", payload, direction="outbound", transport="ollama_http_json", http_method="POST", http_path=f"{root}/api/chat")
    chunk_count = 0
    content_characters = 0

    def absorb(chunk: dict[str, Any]) -> None:
        nonlocal finish_reason, thinking_characters
        message = chunk.get("message") or {}
        thinking = message.get("thinking")
        if isinstance(thinking, str):
            thinking_characters += len(thinking)
        content = message.get("content")
        if isinstance(content, str) and content:
            content_parts.append(content)
        calls = _normalise_native_tool_calls(message.get("tool_calls"))
        if calls:
            tool_calls.extend(calls)
        if isinstance(chunk.get("prompt_eval_count"), int):
            usage["prompt_tokens"] = chunk["prompt_eval_count"]
        if isinstance(chunk.get("eval_count"), int):
            usage["completion_tokens"] = chunk["eval_count"]
        if chunk.get("done_reason") is not None:
            finish_reason = str(chunk.get("done_reason"))

    if payload["stream"] and hasattr(client, "stream"):
        async with client.stream("POST", f"{root}/api/chat", json=payload) as response:
            await _raise_for_status_with_diagnostics(response, payload, transport="stream")
            async for line in response.aiter_lines():
                if not line:
                    continue
                try:
                    chunk = json.loads(line)
                except json.JSONDecodeError:
                    continue
                chunk_count += 1
                message = chunk.get("message") or {}
                thinking = message.get("thinking")
                if isinstance(thinking, str):
                    thinking_characters += len(thinking)
                # Never persist hidden Thinking text in payload logs. Only retain
                # its character count for diagnostics; Content and Tool Calls are
                # the only assistant outputs persisted by the application.
                safe_chunk = dict(chunk)
                if isinstance(message, dict) and "thinking" in message:
                    safe_message = dict(message)
                    safe_message.pop("thinking", None)
                    safe_chunk["message"] = safe_message
                log_payload("ollama_stream_chunk", safe_chunk, direction="inbound", transport="ollama_sse", http_method="POST", http_path=f"{root}/api/chat")
                content = message.get("content")
                if isinstance(content, str) and content:
                    content_parts.append(content)
                    content_characters += len(content)
                    if on_delta:
                        await on_delta({"type": "delta", "content": content})
                calls = _normalise_native_tool_calls(message.get("tool_calls"))
                if calls:
                    tool_calls.extend(calls)
                if isinstance(chunk.get("prompt_eval_count"), int):
                    usage["prompt_tokens"] = chunk["prompt_eval_count"]
                if isinstance(chunk.get("eval_count"), int):
                    usage["completion_tokens"] = chunk["eval_count"]
                if chunk.get("done_reason") is not None:
                    finish_reason = str(chunk.get("done_reason"))
                if chunk_count == 1 or chunk_count % 100 == 0:
                    logger.info(
                        "[OLLAMA_STREAM] phase=progress chunks=%s content_characters=%s elapsed_ms=%s done=%s",
                        chunk_count, content_characters, int((time.monotonic() - stream_started) * 1000),
                        bool(chunk.get("done")),
                    )
                if chunk.get("done"):
                    logger.info(
                        "[OLLAMA_STREAM] phase=completed chunks=%s content_characters=%s thinking_characters=%s finish_reason=%s elapsed_ms=%s usage=%s",
                        chunk_count, content_characters, thinking_characters, finish_reason,
                        int((time.monotonic() - stream_started) * 1000), json.dumps(usage, ensure_ascii=False),
                    )
    else:
        payload["stream"] = False
        response = await client.post(f"{root}/api/chat", json=payload)
        await _raise_for_status_with_diagnostics(response, payload, transport="non_stream")
        chunk = response.json()
        safe_chunk = dict(chunk)
        raw_message = chunk.get("message") or {}
        if isinstance(raw_message, dict) and "thinking" in raw_message:
            safe_message = dict(raw_message)
            safe_message.pop("thinking", None)
            safe_chunk["message"] = safe_message
        log_payload("ollama_chat_response", safe_chunk, direction="inbound", transport="ollama_http_json", http_method="POST", http_path=f"{root}/api/chat")
        absorb(chunk)
        if content_parts and on_delta:
            await on_delta({"type": "delta", "content": "".join(content_parts)})

    safe_content = _strip_embedded_thinking("".join(content_parts))
    message: dict[str, Any] = {"role": "assistant", "content": safe_content}
    if tool_calls:
        message["tool_calls"] = tool_calls
    normalized = {
        "choices": [{"message": message, "finish_reason": finish_reason}],
        "usage": usage,
        "diagnostics": {"thinking_characters": thinking_characters, "content_characters": len(message["content"]),
                       "embedded_thinking_removed": len("".join(content_parts)) - len(message["content"])},
    }
    log_payload("ollama_normalized_response", normalized, direction="internal", transport="normalized_model_response")
    return normalized
