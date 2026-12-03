from __future__ import annotations

import json
import uuid
from typing import Any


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

    def absorb(chunk: dict[str, Any]) -> None:
        message = chunk.get("message") or {}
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

    if payload["stream"] and hasattr(client, "stream"):
        async with client.stream("POST", f"{root}/api/chat", json=payload) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                if not line:
                    continue
                try:
                    chunk = json.loads(line)
                except json.JSONDecodeError:
                    continue
                message = chunk.get("message") or {}
                content = message.get("content")
                if isinstance(content, str) and content:
                    content_parts.append(content)
                    if on_delta:
                        await on_delta({"type": "delta", "content": content})
                calls = _normalise_native_tool_calls(message.get("tool_calls"))
                if calls:
                    tool_calls.extend(calls)
                if isinstance(chunk.get("prompt_eval_count"), int):
                    usage["prompt_tokens"] = chunk["prompt_eval_count"]
                if isinstance(chunk.get("eval_count"), int):
                    usage["completion_tokens"] = chunk["eval_count"]
    else:
        payload["stream"] = False
        response = await client.post(f"{root}/api/chat", json=payload)
        response.raise_for_status()
        chunk = response.json()
        absorb(chunk)
        if content_parts and on_delta:
            await on_delta({"type": "delta", "content": "".join(content_parts)})

    message: dict[str, Any] = {"role": "assistant", "content": "".join(content_parts)}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return {"choices": [{"message": message}], "usage": usage}
