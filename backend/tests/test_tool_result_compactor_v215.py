from __future__ import annotations

import json

from backend.context.tool_result_compactor import compact_tool_result_content


def test_small_tool_result_is_preserved_exactly():
    source = '{"success": true, "rows": [{"id": 1}]}'
    assert compact_tool_result_content(source) == source


def test_large_json_tool_result_is_compacted_and_retains_metadata():
    source = json.dumps({
        "success": True,
        "tool": "sqlite_query",
        "result": {"row_count": 1000, "rows": [{"value": "x" * 5000} for _ in range(40)]},
    })
    compacted = compact_tool_result_content(source, max_chars=3000)
    parsed = json.loads(compacted)
    assert parsed["success"] is True
    assert parsed["tool"] == "sqlite_query"
    assert parsed["_context_compaction"]["applied"] is True
    assert len(compacted) <= 3000


def test_large_plain_text_tool_result_is_bounded():
    compacted = compact_tool_result_content("A" * 50000, max_chars=2000)
    assert len(compacted) <= 2000
    assert "omitted" in compacted
