"""Bound tool outputs before they re-enter Main Agent model context.

Full tool responses remain persisted in the Chat transcript. This module only
creates a compact, loss-aware representation for subsequent model inference.
"""
from __future__ import annotations

import json
from typing import Any

DEFAULT_MAX_CHARS = 8_000


def _compact_value(value: Any, *, string_limit: int, list_limit: int, depth: int = 0) -> Any:
    if depth >= 5:
        rendered = json.dumps(value, ensure_ascii=False, default=str)
        return rendered[:string_limit] + ("…[depth limited]" if len(rendered) > string_limit else "")
    if isinstance(value, str):
        if len(value) <= string_limit:
            return value
        head = value[: int(string_limit * 0.72)]
        tail = value[-int(string_limit * 0.18):]
        return f"{head}…[omitted {len(value) - len(head) - len(tail)} characters]…{tail}"
    if isinstance(value, dict):
        result = {}
        for index, (key, item) in enumerate(value.items()):
            if index >= 80:
                result["_omitted_keys"] = len(value) - index
                break
            result[str(key)] = _compact_value(
                item, string_limit=string_limit, list_limit=list_limit, depth=depth + 1
            )
        return result
    if isinstance(value, list):
        kept = value[:list_limit]
        result = [
            _compact_value(item, string_limit=string_limit, list_limit=list_limit, depth=depth + 1)
            for item in kept
        ]
        if len(value) > list_limit:
            result.append({"_omitted_items": len(value) - list_limit, "_total_items": len(value)})
        return result
    if isinstance(value, tuple):
        return _compact_value(list(value), string_limit=string_limit, list_limit=list_limit, depth=depth)
    return value


def compact_tool_result_content(content: str, *, max_chars: int = DEFAULT_MAX_CHARS) -> str:
    """Return bounded JSON/text for model context without mutating persisted results."""
    text = str(content or "")
    limit = max(512, int(max_chars))
    if len(text) <= limit:
        return text
    try:
        parsed = json.loads(text)
    except (TypeError, json.JSONDecodeError):
        compacted = _compact_value(text, string_limit=limit - 200, list_limit=20)
        return str(compacted)
    compacted = _compact_value(parsed, string_limit=max(600, limit // 3), list_limit=20)
    if isinstance(compacted, dict):
        compacted["_context_compaction"] = {
            "applied": True,
            "original_characters": len(text),
            "max_characters": limit,
            "note": "Full result remains in the persisted Chat transcript; this is a model-context summary.",
        }
    rendered = json.dumps(compacted, ensure_ascii=False, default=str)
    if len(rendered) > limit:
        # Keep root-level status/identity fields valid and replace oversized
        # nested payloads with a compact omission descriptor.
        envelope = {
            key: value for key, value in compacted.items()
            if not isinstance(value, (dict, list)) and len(str(value)) <= 300
        } if isinstance(compacted, dict) else {}
        envelope["_context_compaction"] = {
            "applied": True,
            "original_characters": len(text),
            "max_characters": limit,
            "nested_payload_omitted": True,
            "note": "Full result remains in the persisted Chat transcript.",
        }
        if isinstance(parsed, dict):
            for key, value in parsed.items():
                if key not in envelope and not isinstance(value, (dict, list)) and len(str(value)) <= 300:
                    envelope[key] = value
        rendered = json.dumps(envelope, ensure_ascii=False, default=str)
    return rendered
