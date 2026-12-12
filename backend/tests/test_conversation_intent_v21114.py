from __future__ import annotations

import unittest

from ..intent_router import classify_conversation_intent, classify_intent, resolve_project_workflow_flags


class ConversationIntentV21114Tests(unittest.TestCase):
    def test_ordinary_date_question_is_general(self):
        route = classify_conversation_intent("今天星期几？")
        self.assertEqual(route.intent, "general_conversation")

    def test_existing_project_progress_is_inquiry(self):
        route = classify_conversation_intent("Sales 项目进展怎么样？", active_project_id="p-1")
        self.assertEqual(route.intent, "existing_project_inquiry")

    def test_broad_new_project_request_enters_discovery(self):
        route = classify_conversation_intent("做一个关于 sales 的销售分析和预测的项目")
        self.assertEqual(route.intent, "new_project_discovery")
        self.assertEqual(route.workflow, "discovery_new")

    def test_establish_project_wording_enters_discovery(self):
        route = classify_conversation_intent(
            "使用 workspace 中的 CSV 文件做销售分析和下月预测，建立项目"
        )
        self.assertEqual(route.intent, "new_project_discovery")
        self.assertEqual(route.workflow, "discovery_new")

    def test_initiation_request_is_not_discovery_when_ready_context_exists(self):
        route = classify_conversation_intent("需求和数据已经确认，整理正式立项方案")
        self.assertEqual(route.intent, "project_initiation")

    def test_unrelated_question_temporarily_interrupts_active_discovery(self):
        route = classify_conversation_intent("今天星期几？", active_discovery=True)
        self.assertEqual(route.intent, "general_conversation")

    def test_active_discovery_continues_for_project_detail(self):
        route = classify_conversation_intent("数据是按月汇总的，包含客户、产品和销售额。", active_discovery=True)
        self.assertEqual(route.intent, "new_project_discovery")

    def test_active_discovery_must_route_to_tool_query_not_direct_response(self):
        route = classify_conversation_intent(
            "Business Objective: identify the top three factors affecting sales; prepare a forecast and project plan.",
            active_discovery=True,
        )
        discovery, proposal = resolve_project_workflow_flags(route, active_discovery_status="requirement_discovery")
        self.assertTrue(discovery)
        self.assertFalse(proposal)
        decision = classify_intent(
            "Business Objective: identify the top three factors affecting sales; prepare a forecast and project plan.",
            project_tools=discovery,
        )
        self.assertEqual(decision.mode, "tool_query")
        self.assertTrue(decision.project_tools)
        self.assertEqual(decision.work_mode, "project")

    def test_explicit_historical_discovery_resume_is_recognised(self):
        route = classify_conversation_intent("继续之前的 Sales 项目探索 Discovery")
        self.assertEqual(route.intent, "new_project_discovery")
        self.assertEqual(route.workflow, "discovery_resume")


class ConversationWorkflowGateV21114Tests(unittest.TestCase):
    def test_broad_new_project_request_never_exposes_proposal_mode(self):
        route = classify_conversation_intent("做一个关于 sales 的销售分析和预测的项目")
        discovery, proposal = resolve_project_workflow_flags(route)
        self.assertTrue(discovery)
        self.assertFalse(proposal)

    def test_general_chat_does_not_activate_project_workflows(self):
        route = classify_conversation_intent("今天星期几？")
        discovery, proposal = resolve_project_workflow_flags(route)
        self.assertFalse(discovery)
        self.assertFalse(proposal)

    def test_initiation_request_without_discovery_returns_to_discovery(self):
        route = classify_conversation_intent("整理正式立项方案")
        discovery, proposal = resolve_project_workflow_flags(route)
        self.assertTrue(discovery)
        self.assertFalse(proposal)

    def test_initiation_requires_ready_discovery(self):
        route = classify_conversation_intent("整理正式立项方案")
        discovery, proposal = resolve_project_workflow_flags(route, active_discovery_status="requirement_discovery")
        self.assertTrue(discovery)
        self.assertFalse(proposal)

    def test_ready_discovery_allows_proposal_mode(self):
        route = classify_conversation_intent("整理正式立项方案", active_discovery=True)
        discovery, proposal = resolve_project_workflow_flags(
            route, active_discovery_status="ready_for_initiation", explicit_proposal_context=True
        )
        self.assertFalse(discovery)
        self.assertTrue(proposal)

    def test_direct_project_creation_is_not_discovery_or_proposal(self):
        route = classify_conversation_intent("直接创建一个测试项目")
        discovery, proposal = resolve_project_workflow_flags(route, direct_project_creation=True)
        self.assertFalse(discovery)
        self.assertFalse(proposal)


if __name__ == "__main__":
    unittest.main()

    def test_workspace_sales_forecast_routes_to_workspace_analysis_not_general_chat(self):
        route = classify_conversation_intent(
            "使用workspace中的最新csv作为数据范围，分析销售额的影响因素，以及预测未来1月的销售额。"
        )
        self.assertEqual(route.intent, "workspace_analysis")
        self.assertEqual(route.workflow, "workspace_analysis")
        self.assertGreaterEqual(route.confidence, 0.9)


def test_formal_project_creation_confirmation_is_initiation_intent():
    route = classify_conversation_intent("创建正式 Project")
    assert route.intent == "project_initiation"
    assert route.workflow == "initiation"

class BoundProjectReplanningRoutingV21442Tests(unittest.TestCase):
    def test_full_replan_in_bound_project_routes_to_project_management(self):
        request = """这个 Project 已经建立过正式 Task Plan。保留现有 Project 和 Project Data Requirements，检查原 Task Plan、所有 Tasks、Dependencies、Agent Assignments、Execution Jobs 和 Results。创建一份新的正式 Task Plan，覆盖原计划中的全部工作。新 Task 使用新的 Task ID，重新建立 Task Dependencies，安排 Task-level QA、Integration QA 和 Final QA。新 Task Plan 建立完成后，直接启动正式 Project Execution。"""
        route = classify_conversation_intent(request, active_project_id="ec4102b0-a1e5-42f1-b2ed-7fdd4dea3a78")
        self.assertEqual(route.intent, "existing_project_operation")
        self.assertEqual(route.workflow, "project_operation")
        self.assertFalse(route.requires_clarification)

    def test_same_replan_language_without_bound_project_does_not_assume_existing_project(self):
        request = "为现有项目重新制定整个 Task Plan，并启动正式执行。"
        route = classify_conversation_intent(request)
        self.assertNotEqual(route.intent, "existing_project_operation")

    def test_explicit_new_project_still_enters_discovery_without_project_binding(self):
        route = classify_conversation_intent("帮我创建一个新的销售分析项目")
        self.assertEqual(route.intent, "new_project_discovery")
        self.assertEqual(route.workflow, "discovery_new")


class BoundProjectExecutionStartRoutingV215Tests(unittest.TestCase):
    def test_start_project_execution_with_chinese_english_mix_uses_bound_project(self):
        for request in ("启动项目 Execution", "执行本项目", "启动当前项目执行", "启动当前项目 Execution"):
            with self.subTest(request=request):
                route = classify_conversation_intent(request, active_project_id="project-1")
                self.assertEqual(route.intent, "existing_project_operation")
                self.assertEqual(route.workflow, "project_operation")
                self.assertFalse(route.requires_clarification)

    def test_start_project_execution_without_binding_does_not_invent_project_target(self):
        route = classify_conversation_intent("启动项目 Execution")
        self.assertNotEqual(route.intent, "existing_project_operation")
