from backend.intent_router import classify_intent, classify_work_mode


def test_ordinary_question_stays_chat_even_when_chat_has_project_binding():
    decision = classify_intent("Explain random forest", active_project_id="project-123")
    assert decision.work_mode == "chat"
    assert decision.mode == "direct_response"


def test_chinese_project_initiation_enters_project_mode():
    mode, _ = classify_work_mode("帮我做一个销售分析项目，先分析需求和安排人员")
    assert mode == "project"


def test_project_proposal_capability_enters_project_mode():
    decision = classify_intent("prepare a proposal", proposal_tools=True)
    assert decision.work_mode == "project"


def test_temporary_database_query_does_not_require_project():
    decision = classify_intent("查询数据库中客户记录数量", database_tools=True)
    assert decision.work_mode == "temporary_task"
    assert decision.project_tools is False


def test_temporary_file_or_data_check_is_not_project_mode():
    mode, _ = classify_work_mode("帮我检查一下这个 CSV 文件")
    assert mode == "temporary_task"


def test_existing_project_binding_does_not_force_project_mode():
    mode, _ = classify_work_mode("What is the difference between MAE and RMSE?", active_project_id="p1")
    assert mode == "chat"


def test_project_management_action_enters_project_mode():
    decision = classify_intent("查看项目任务进度", management_tools=True)
    assert decision.work_mode == "project"


def test_workspace_sales_forecast_is_a_temporary_analysis_task_not_a_project():
    request = "使用workspace中的最新csv作为数据范围，分析销售额的影响因素，以及预测未来1月的销售额。"
    mode, reason = classify_work_mode(request)
    assert mode == "temporary_task"
    assert "workspace-scoped" in reason
    decision = classify_intent(request, project_tools=True)
    assert decision.mode == "tool_query"
    assert decision.work_mode == "temporary_task"
    assert decision.allow_agent_delegation is True


def test_workspace_analysis_does_not_expose_sqlite_query_as_a_data_source():
    from backend.main import _register_main_default_tools
    from backend.tools.tool_manager import ToolManager

    manager = ToolManager()
    _register_main_default_tools(manager, chat_id="workspace-analysis-test", allow_database_query=False)
    assert "sqlite_query" not in manager.names()
    assert "search_chat_history" in manager.names()
    assert "get_chat_history" in manager.names()
