from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import database, project_api
from backend.database import connect, initialize_database
from backend.main import (
    _execute_management_tool,
    _chat_has_unresolved_project_initiation,
    _is_explicit_direct_project_creation,
    _management_tool_schemas,
    _needs_management_mutations,
    _needs_management_tools,
    _is_proposal_detail_followup,
    _needs_project_tools,
    _needs_proposal_tools,
    _needs_workspace_file_tools,
    _project_task_belongs_to_project,
)
from backend.proposal_api import ProposalCreate, create_proposal


class MainAgentProjectCreationRoutingTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = database.DB_PATH
        database.DB_PATH = Path(self.temp_dir.name) / "test.db"
        initialize_database()
        self.prompt_patcher = patch.object(
            project_api, "initialise_project_prompt",
            return_value={"status": "draft", "version": 1},
        )
        self.prompt_patcher.start()

    def tearDown(self):
        self.prompt_patcher.stop()
        database.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def test_chinese_direct_project_table_request_is_detected(self):
        request = "向项目表写一个test的项目测试，这个是以测试为目的，检查你的写入能力。test project 确认立项"
        self.assertTrue(_is_explicit_direct_project_creation(request))
        self.assertTrue(_needs_management_tools(request))
        self.assertTrue(_needs_management_mutations(request))
        # A database Project-table write is not a project-directory operation.
        self.assertFalse(_needs_project_tools(request))
        self.assertFalse(_needs_workspace_file_tools(request))


    def test_broad_chinese_project_request_enters_discovery_not_proposal(self):
        request = "做一个项目，有关分析销售数据的，分析一下趋势以及预测下个月的revenue。使用回归之类的算法模型技术。先做下项目分析工作"
        self.assertFalse(_needs_proposal_tools(request))
        self.assertFalse(_needs_project_tools(request))

    def test_broad_project_creation_phrases_do_not_activate_proposal_tools(self):
        examples = [
            "帮我做一个销售分析项目",
            "做项目，分析销售趋势并预测下个月收入",
            "先做下项目分析工作，再安排人员",
            "开展一个客户流失预测项目",
        ]
        for request in examples:
            with self.subTest(request=request):
                self.assertFalse(_needs_proposal_tools(request))
                self.assertFalse(_needs_project_tools(request))

    def test_explicit_initiation_package_request_activates_proposal_tools(self):
        self.assertTrue(_needs_proposal_tools("整理正式立项方案"))

    def test_followup_answer_keeps_chat_in_pre_initiation_mode(self):
        chat = {"messages": [
            {"role": "user", "content": "做一个sales分析项目"},
            {"role": "assistant", "content": "请说明项目目标、数据范围和交付物。"},
            {"role": "user", "content": "分析销售影响因素，预测下个月销售额，使用全部历史数据和附件。"},
        ]}
        self.assertTrue(_chat_has_unresolved_project_initiation(chat))

    def test_unrelated_chat_does_not_inherit_initiation_mode(self):
        chat = {"messages": [
            {"role": "user", "content": "解释一下销售预测的原理"},
            {"role": "assistant", "content": "销售预测可以使用时间序列模型。"},
            {"role": "user", "content": "MAE 和 RMSE 有什么区别？"},
        ]}
        self.assertFalse(_chat_has_unresolved_project_initiation(chat))

    def test_bound_project_does_not_remain_pre_initiation(self):
        chat = {"project_id": "project-123", "messages": [
            {"role": "user", "content": "做一个sales分析项目"},
            {"role": "user", "content": "使用全部历史数据预测下个月销售额"},
        ]}
        self.assertFalse(_chat_has_unresolved_project_initiation(chat))

    def test_repository_file_request_still_activates_project_file_tools(self):
        self.assertTrue(_needs_project_tools("查看项目代码并分析 backend/main.py"))
        self.assertTrue(_needs_project_tools("检查项目文件目录"))

    def test_proposal_list_request_activates_management_tools(self):
        self.assertTrue(_needs_management_tools("Please list all existing project proposals."))
        self.assertTrue(_needs_management_tools("列出所有现有项目提案"))
        self.assertFalse(_needs_management_mutations("列出所有现有项目提案"))


    def test_user_detail_reply_activates_proposal_tool_after_agent_requested_details(self):
        chat = {"messages": [
            {"role": "user", "content": "正式立项这个项目"},
            {"role": "assistant", "content": (
                "To prepare a project proposal, please share the required project scope, "
                "timeline, project name and deliverables."
            )},
            {"role": "user", "content": "1 项目名称：分析销售数据趋势 2 后续我会给你具体数据，然后使用回归or其他模型来分析这个数据。3 给出销售数据的趋势分析和预测。4 一个月以内完成。"},
        ]}
        self.assertTrue(_is_proposal_detail_followup(
            chat, chat["messages"][-1]["content"]
        ))

    def test_detail_reply_without_pending_proposal_request_does_not_trigger(self):
        chat = {"messages": [
            {"role": "assistant", "content": "Here is a general explanation of sales analysis."},
            {"role": "user", "content": "项目名称：分析销售数据趋势，交付物是预测报告，一个月以内完成。"},
        ]}
        self.assertFalse(_is_proposal_detail_followup(
            chat, chat["messages"][-1]["content"]
        ))

    def test_project_management_schemas_expose_direct_create_and_proposal_list(self):
        schemas = _management_tool_schemas(include_mutations=True)
        names = {item["function"]["name"] for item in schemas}
        self.assertIn("create_project", names)
        self.assertIn("list_project_proposals", names)

    def test_direct_create_writes_project_and_lifecycle_without_tasks_or_execution_auth(self):
        result = _execute_management_tool("create_project", {
            "name": "test project",
            "description": "Created to test Main Agent database write capability.",
            "objective": "Verify direct formal Project creation.",
            "priority": "medium",
        })
        project_id = result["id"]
        with connect() as conn:
            project = conn.execute("SELECT * FROM sys_projects WHERE id=?", (project_id,)).fetchone()
            lifecycle = conn.execute(
                "SELECT lifecycle_status FROM sys_project_lifecycle WHERE project_id=?",
                (project_id,),
            ).fetchone()
            task_count = conn.execute(
                "SELECT COUNT(*) FROM sys_tasks WHERE project_id=?", (project_id,)
            ).fetchone()[0]
        self.assertIsNotNone(project)
        self.assertEqual(project["name"], "test project")
        self.assertEqual(lifecycle["lifecycle_status"], "formal_project_approved")
        self.assertEqual(task_count, 0)
        self.assertNotIn("execution_authorized", result)

    def test_prompt_initialisation_failure_does_not_hide_committed_project(self):
        with patch.object(project_api, "initialise_project_prompt", side_effect=OSError("prompt storage unavailable")):
            result = _execute_management_tool("create_project", {"name": "Prompt Failure Test"})
        self.assertEqual(result["project_prompt"]["status"], "initialisation_failed")
        with connect() as conn:
            row = conn.execute("SELECT id FROM sys_projects WHERE id=?", (result["id"],)).fetchone()
        self.assertIsNotNone(row)

    def test_proposal_listing_uses_proposal_table_not_project_table(self):
        proposal = create_proposal(ProposalCreate(
            title="Proposal list test",
            objective="Verify Proposal listing remains distinct from Project listing.",
        ))
        result = _execute_management_tool("list_project_proposals", {})
        items = result["items"]
        self.assertTrue(any(item["id"] == proposal["id"] for item in items))
        with connect() as conn:
            project_count = conn.execute("SELECT COUNT(*) FROM sys_projects").fetchone()[0]
        self.assertEqual(project_count, 0)

    def test_project_task_scope_validation_requires_task_belonging_to_linked_project(self):
        project_a = _execute_management_tool("create_project", {"name": "Dispatch Project A"})
        project_b = _execute_management_tool("create_project", {"name": "Dispatch Project B"})
        with connect() as conn:
            conn.execute(
                "INSERT INTO sys_tasks(id,project_id,name,created_at,updated_at) VALUES(?,?,?,?,?)",
                ("task-a1", project_a["id"], "Task A1", "2026-11-29T00:00:00Z", "2026-11-29T00:00:00Z"),
            )
        self.assertTrue(_project_task_belongs_to_project(project_a["id"], "task-a1"))
        self.assertFalse(_project_task_belongs_to_project(project_b["id"], "task-a1"))
        self.assertFalse(_project_task_belongs_to_project(project_a["id"], "missing-task"))


if __name__ == "__main__":
    unittest.main()
