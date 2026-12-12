from backend.main import _format_project_team_plan_for_chat, _is_project_team_formation_request


def test_project_chat_team_formation_phrases_are_routed_as_actions():
    assert _is_project_team_formation_request("安排一下team")
    assert _is_project_team_formation_request("安排一下 team")
    assert _is_project_team_formation_request("请安排一下 Team")
    assert _is_project_team_formation_request("请为当前项目组建团队")
    assert _is_project_team_formation_request("Generate a team plan")
    assert _is_project_team_formation_request("Team formation")


def test_non_requests_are_not_routed_as_team_formation():
    assert not _is_project_team_formation_request("暂时不要安排团队")
    assert not _is_project_team_formation_request("解释一下团队管理流程")
    assert not _is_project_team_formation_request("")


def test_chat_response_distinguishes_saved_plan_from_formal_team():
    response = _format_project_team_plan_for_chat({
        "project_id": "p1",
        "project_name": "Sales Forecast",
        "team_plan_id": "team-plan-123",
        "version": 2,
        "status": "draft",
        "project_summary": "Forecast next month's revenue.",
        "workstreams": [{
            "name": "Data Analysis",
            "objective": "Prepare and analyse sales data.",
            "candidate_agents": [{"agent_id": "a1", "agent_name": "Data Analyst", "status": "ready"}],
            "rationale": "The task requires data analysis capability.",
        }],
        "capability_gaps": [],
    })
    assert "Team Plan ID:** team-plan-123" in response
    assert "Team Plan has been saved" in response
    assert "Formal team status:** Not yet established" in response
    assert "Data Analyst (ready)" in response
    assert "No Team Members were created" in response


def test_team_formation_dispatch_precedes_generic_llm_routing():
    import inspect
    from backend.main import _send_message_impl

    source = inspect.getsource(_send_message_impl)
    action_route = source.index("if _is_project_team_formation_request(text):")
    generic_model_route = source.index(
        'selected_model = _main_agent_config()["model"]',
        source.index('plan = await analyze_team_plan(project_id)'),
    )
    service_call = source.index("plan = await analyze_team_plan(project_id)")
    assert action_route < generic_model_route
    assert action_route < service_call < generic_model_route



def test_team_formation_initializes_and_guards_model_cleanup():
    import inspect
    from backend.main import _send_message_impl

    source = inspect.getsource(_send_message_impl)
    assert "selected_model: str | None = None" in source
    team_route = source.index("if _is_project_team_formation_request(text):")
    planner_model = source.index('selected_model = _main_agent_config()["model"]', team_route)
    planner_call = source.index("plan = await analyze_team_plan(project_id)", team_route)
    cleanup_guard = source.index("if selected_model:", planner_call)
    cleanup_call = source.index(
        'await _unload_ollama_model_runtime(selected_model, reason="main_chat_turn_completed")',
        cleanup_guard,
    )
    assert team_route < planner_model < planner_call < cleanup_guard < cleanup_call
