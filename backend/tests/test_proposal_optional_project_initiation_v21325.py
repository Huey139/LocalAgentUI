from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import database, project_api
from backend.database import connect, initialize_database
from backend.intent_router import classify_conversation_intent, resolve_project_workflow_flags
from backend.main import (
    _assistant_requests_project_authorization,
    _is_contextual_affirmative_approval,
    _has_pending_project_authorization,
)
from backend.project_api import create_project_from_discovery
from backend.services.discovery_service import create_discovery, update_conversation_workflow


class ProposalOptionalProjectInitiationTests(unittest.TestCase):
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
        self.chat_id = "chat-proposal-optional"
        with connect() as conn:
            conn.execute(
                "INSERT INTO sys_chats(id,title,category,created_at,updated_at) VALUES(?,?,?,?,?)",
                (self.chat_id, "New Chat", "工作", "2026-12-10T00:00:00+00:00", "2026-12-10T00:00:00+00:00"),
            )

    def tearDown(self):
        self.prompt_patcher.stop()
        database.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def test_new_project_request_with_task_plan_is_not_existing_project_inquiry(self):
        request = (
            "创建一个简单的 Excel 报表项目。先完成需求分析，制定项目方案和任务计划，"
            "识别需要的 Specialist Agents，并按照正式项目流程推进。不要跳过 Project 授权"
        )
        route = classify_conversation_intent(request)
        self.assertEqual(route.intent, "new_project_discovery")
        self.assertEqual(route.workflow, "discovery_new")

    def test_proposal_is_not_automatically_enabled_for_ready_discovery(self):
        route = classify_conversation_intent("确认立项", active_discovery=True)
        discovery_mode, proposal_mode = resolve_project_workflow_flags(
            route, active_discovery_status="ready_for_initiation"
        )
        self.assertFalse(discovery_mode)
        self.assertFalse(proposal_mode)

    def test_explicit_proposal_request_still_enables_proposal_mode(self):
        route = classify_conversation_intent("整理正式立项方案", active_discovery=True)
        discovery_mode, proposal_mode = resolve_project_workflow_flags(
            route, active_discovery_status="ready_for_initiation", explicit_proposal_context=True
        )
        self.assertFalse(discovery_mode)
        self.assertTrue(proposal_mode)

    def test_pending_project_authorization_is_persisted_and_short_yes_is_contextual(self):
        discovery = create_discovery(self.chat_id, "创建一个简单的 Excel 报表项目。")
        update_conversation_workflow(
            self.chat_id,
            intent="project_initiation",
            workflow_state="awaiting_project_authorization",
            discovery_id=discovery["discovery_id"],
            context={
                "pending_decision": "project_creation_authorization",
                "discovery_id": discovery["discovery_id"],
                "approved_plan_snapshot": "Project plan and task plan are ready. 是否授权创建正式 Project？",
            },
        )
        self.assertTrue(_has_pending_project_authorization(self.chat_id))
        self.assertTrue(_is_contextual_affirmative_approval(
            {"messages": []}, "确认", pending_project_authorization=True
        ))
        self.assertFalse(_is_contextual_affirmative_approval(
            {"messages": [{"role": "assistant", "content": "现在要开始正式执行吗？"}]}, "确认"
        ))

    def test_authorized_project_creation_does_not_require_proposal_and_is_idempotent(self):
        discovery = create_discovery(self.chat_id, "创建一个简单的 Excel 报表项目。")
        update_conversation_workflow(
            self.chat_id,
            intent="project_initiation",
            workflow_state="awaiting_project_authorization",
            discovery_id=discovery["discovery_id"],
            context={
                "pending_decision": "project_creation_authorization",
                "discovery_id": discovery["discovery_id"],
                "approved_plan_snapshot": "Approved project plan: create a multi-sheet Excel sales report.",
            },
        )
        plan = "Approved project plan: create a multi-sheet Excel sales report."
        result = create_project_from_discovery(
            discovery["discovery_id"], self.chat_id, "确认", plan
        )
        self.assertTrue(result["id"])
        self.assertIsNone(result["proposal_id"])
        self.assertFalse(result["execution_authorized"])

        repeated = create_project_from_discovery(
            discovery["discovery_id"], self.chat_id, "确认", plan
        )
        self.assertEqual(repeated["id"], result["id"])

        with connect() as conn:
            lifecycle = conn.execute(
                "SELECT proposal_id,project_id,lifecycle_status FROM sys_project_lifecycle WHERE project_id=?",
                (result["id"],),
            ).fetchone()
            chat = conn.execute("SELECT project_id,project_name FROM sys_chats WHERE id=?", (self.chat_id,)).fetchone()
            discovery_row = conn.execute(
                "SELECT project_id FROM sys_project_discoveries WHERE discovery_id=?",
                (discovery["discovery_id"],),
            ).fetchone()
            activity = conn.execute(
                "SELECT action,details_json FROM sys_activity_logs WHERE project_id=? AND action='project.initiation_authorized'",
                (result["id"],),
            ).fetchall()
        self.assertIsNone(lifecycle["proposal_id"])
        self.assertEqual(lifecycle["lifecycle_status"], "formal_project_approved")
        self.assertEqual(chat["project_id"], result["id"])
        self.assertEqual(discovery_row["project_id"], result["id"])
        self.assertEqual(len(activity), 1)
        self.assertIn('"execution_authorized": false', activity[0]["details_json"])

    def test_task_plan_is_auto_approved_after_execution_authorization(self):
        stamp = "2026-12-10T00:00:00+00:00"
        with connect() as conn:
            conn.execute(
                "INSERT INTO sys_projects(id,name,objective,status,priority,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                ("project-exec-authorized", "Excel Report", "Build an Excel report", "planning", "medium", stamp, stamp),
            )
            conn.execute(
                "INSERT INTO sys_project_lifecycle(id,proposal_id,project_id,lifecycle_status,transition_comment,created_at,updated_at) VALUES(?,NULL,?,'execution_authorized','Explicit start command',?,?)",
                ("lifecycle-exec-authorized", "project-exec-authorized", stamp, stamp),
            )
        result = project_api.create_project_task_plan(
            "project-exec-authorized",
            [{"task_key": "build_report", "name": "Build Excel report", "deliverables": ["report.xlsx"]}],
            [],
            "Initial execution task plan",
        )
        self.assertEqual(result["status"], "approved")
        with connect() as conn:
            plan = conn.execute(
                "SELECT status,approved_at FROM sys_project_plan_versions WHERE id=?",
                (result["plan_version_id"],),
            ).fetchone()
            log = conn.execute(
                "SELECT approval_status FROM sys_plan_change_logs WHERE plan_version_id=?",
                (result["plan_version_id"],),
            ).fetchone()
        self.assertEqual(plan["status"], "approved")
        self.assertTrue(plan["approved_at"])
        self.assertEqual(log["approval_status"], "approved")

    def test_project_creation_service_rejects_without_persisted_owner_authorization(self):
        discovery = create_discovery(self.chat_id, "Create a sales report project")
        with self.assertRaises(Exception) as blocked:
            create_project_from_discovery(
                discovery["discovery_id"], self.chat_id, "确认",
                "A project plan snapshot.",
            )
        self.assertEqual(getattr(blocked.exception, "status_code", None), 409)
        with connect() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sys_projects").fetchone()[0], 0)

    def test_authorization_question_detector_does_not_treat_execution_question_as_project_approval(self):
        self.assertTrue(_assistant_requests_project_authorization("是否授权创建正式 Project？这不会启动执行。"))
        self.assertTrue(_assistant_requests_project_authorization("是否批准创建项目？"))
        self.assertFalse(_assistant_requests_project_authorization("是否批准创建项目？是否授权开始执行？"))
        self.assertFalse(_assistant_requests_project_authorization("现在要开始正式执行吗？"))
        self.assertFalse(_assistant_requests_project_authorization("正式 Project 已创建。"))


if __name__ == "__main__":
    unittest.main()
