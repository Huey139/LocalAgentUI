from backend.agents.agent_runtime import AgentRuntime


def test_tool_call_shaped_json_in_content_is_not_a_successful_tool_execution():
    assert AgentRuntime._is_unexecuted_tool_request('{"name":"workspace_find_latest_csv","arguments":{"directory":"workspaces"}}')
    assert AgentRuntime._is_unexecuted_tool_request('```json\n{"tool":"excel_create_workbook","arguments":{}}\n```')
    assert not AgentRuntime._is_unexecuted_tool_request('{"status":"completed","summary":"done"}')
    assert not AgentRuntime._is_unexecuted_tool_request("The report is complete.")
