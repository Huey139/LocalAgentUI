"""A model that writes its tool call as JSON text (qwen2.5-coder:3b) gets it executed,
but only for tools supplied in that request."""
from __future__ import annotations

import json

from backend.agents.agent_runtime import AgentRuntime
from backend.tests.test_deliverable_enforcement import PROJECT_ID, _run_runtime

# The Excel Specialist's real reply from the failed run, verbatim.
QWEN_CODER_REPLY = """```json
{
  "name": "python_run",
  "arguments": {
    "code": "open('sales_report.xlsx','w').write('x')"
  }
}
```"""


def test_text_tool_call_formats():
    allowed = {"excel_report_from_csv", "python_run"}
    fenced = AgentRuntime._text_tool_calls('```json\n{"name":"excel_report_from_csv","arguments":{"csv":"a.csv"}}\n```', allowed)
    assert fenced[0]["function"]["name"] == "excel_report_from_csv"
    assert json.loads(fenced[0]["function"]["arguments"]) == {"csv": "a.csv"}
    tagged = AgentRuntime._text_tool_calls('<tool_call>{"name":"python_run","arguments":"{\\"code\\":\\"1\\"}"}</tool_call>', allowed)
    assert json.loads(tagged[0]["function"]["arguments"]) == {"code": "1"}
    bare = AgentRuntime._text_tool_calls('{"function":{"name":"python_run","arguments":{"code":"1"}}}', allowed)
    assert bare[0]["function"]["name"] == "python_run"


def test_unknown_tool_or_plain_json_is_not_executed():
    allowed = {"python_run"}
    assert AgentRuntime._text_tool_calls('{"name":"sqlite_drop_table","arguments":{}}', allowed) == []
    assert AgentRuntime._text_tool_calls('{"status":"completed","summary":"done"}', allowed) == []
    assert AgentRuntime._text_tool_calls('{"name":"python_run","arguments":["x"]}', allowed) == []
    assert AgentRuntime._text_tool_calls("The report is complete.", allowed) == []


def test_runtime_executes_a_text_tool_call(monkeypatch, tmp_path):
    result, seen = _run_runtime(monkeypatch, tmp_path, [
        {"content": QWEN_CODER_REPLY},
        {"content": "已生成 sales_report.xlsx"},
    ])
    assert result.success is True and result.content == "已生成 sales_report.xlsx"
    assert (tmp_path / "ws" / "workspaces" / PROJECT_ID / "artifacts" / "sales_report.xlsx").is_file()
    # The second round saw a real tool result for the call.
    assert seen[1]["messages"][-1]["role"] == "tool"
    assert seen[1]["messages"][-2]["tool_calls"][0]["function"]["name"] == "python_run"


def test_text_call_to_a_tool_not_supplied_still_fails(monkeypatch, tmp_path):
    result, _ = _run_runtime(monkeypatch, tmp_path, [{"content": '{"name":"sqlite_drop_table","arguments":{"table":"x"}}'}])
    assert result.success is False and "tool-call-shaped" in result.error


# Two calls on two lines, the second with an extra closing brace: the Developer's real reply.
TWO_CALLS = (
    '{"name": "python_run", "arguments": {"code": "print(1)"}}\n'
    '{"name": "workspace_write", "arguments": {"path": "README.md", "content": "# R", "overwrite": true}}}'
)


def test_several_bare_calls_and_a_stray_brace():
    calls = AgentRuntime._text_tool_calls(TWO_CALLS, {"python_run", "workspace_write"})
    assert [c["function"]["name"] for c in calls] == ["python_run", "workspace_write"]
    assert json.loads(calls[1]["function"]["arguments"])["path"] == "README.md"


def test_playbook_hint_does_not_carry_last_runs_document(monkeypatch):
    from backend.services import playbooks

    class Row(dict):
        pass

    plan = {"tasks": [{"task_key": "k", "method": [
        {"tool": "workspace_write", "arguments": {"path": "README.md", "overwrite": True,
                                                   "content": "# 报告\n\n## 总金额\n- **48681.47** 元\n## 金额最高的地区\n- 华南"}},
    ]}]}

    class Conn:
        def __enter__(self):
            return self
        def __exit__(self, *_):
            return False
        def execute(self, *_):
            class Cursor:
                def fetchone(self_inner):
                    return {"task_map_json": json.dumps({"t4": "k"}), "name": "PB", "plan_json": json.dumps(plan)}
            return Cursor()

    monkeypatch.setattr(playbooks, "connect", lambda: Conn())
    hint = playbooks.method_hint("t4")
    assert "48681.47" not in hint and "华南" not in hint
    assert "README.md" in hint and "# 报告 / ## 总金额 / ## 金额最高的地区" in hint
    assert "never from last time" in hint


# The Developer's real reply from the third run: the f-string lost its opening quote,
# so the JSON breaks inside the code string.
BROKEN = ('```json\n{"name": "python_run", "arguments": {"code": "import openpyxl\\nfor s in wb:\\n'
          '    print(f\\\\n\\\\n工作表：{s.title}\\\\n\\\\n")\\nprint(1)"}}\n```')


def test_broken_text_call_is_named_and_fails_with_a_model_hint(monkeypatch, tmp_path):
    assert AgentRuntime._text_tool_calls(BROKEN, {"python_run"}) == []
    assert AgentRuntime._broken_text_tool_call(BROKEN, {"python_run"}) == "python_run"
    assert AgentRuntime._broken_text_tool_call("The report is done.", {"python_run"}) == ""

    result, seen = _run_runtime(monkeypatch, tmp_path, [{"content": BROKEN}, {"content": BROKEN}])
    assert len(seen) == 2 and "JSON is invalid" in seen[1]["messages"][-1]["content"]
    assert result.success is False and result.error.startswith("Invalid tool-call JSON") and "Agent Management" in result.error


def test_broken_call_then_a_valid_one_recovers(monkeypatch, tmp_path):
    result, _ = _run_runtime(monkeypatch, tmp_path, [
        {"content": BROKEN},
        {"content": QWEN_CODER_REPLY},
        {"content": "已生成 sales_report.xlsx"},
    ])
    assert result.success is True
