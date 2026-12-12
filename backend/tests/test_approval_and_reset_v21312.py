from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import database
from backend.database import connect, initialize_database
from backend.main import _is_contextual_affirmative_approval
from backend.reset_test_data import reset_test_data
from backend.project_api import ProjectCreate, create_project


class ApprovalAndResetV21312Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.original = database.DB_PATH
        database.DB_PATH = Path(self.temp.name) / "local_agent.db"
        initialize_database()

    def tearDown(self):
        database.DB_PATH = self.original
        self.temp.cleanup()

    def test_short_yes_only_approves_after_explicit_approval_request(self):
        chat = {"messages": [
            {"role": "assistant", "content": "请对上述 Proposal 进行审批。"},
            {"role": "user", "content": "yes"},
        ]}
        self.assertTrue(_is_contextual_affirmative_approval(chat, "yes"))

    def test_short_yes_is_not_approval_without_prior_approval_request(self):
        chat = {"messages": [
            {"role": "assistant", "content": "项目方案如下。"},
            {"role": "user", "content": "yes"},
        ]}
        self.assertFalse(_is_contextual_affirmative_approval(chat, "yes"))

    def test_explicit_approval_phrase_does_not_require_context(self):
        chat = {"messages": [{"role": "user", "content": "确认正式立项"}]}
        self.assertTrue(_is_contextual_affirmative_approval(chat, "确认正式立项") is False)

    def test_reset_preserves_agent_and_tool_configuration_but_clears_business_data(self):
        with connect() as conn:
            agent = conn.execute("SELECT id FROM sys_agents LIMIT 1").fetchone()
            self.assertIsNotNone(agent)
            conn.execute(
                "INSERT INTO sys_tools(id,name,description,category,input_schema_json,output_schema_json,permission_scope,is_builtin,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                ("test-tool", "test-tool", "test", "test", "{}", "{}", "restricted", 0, "enabled", "2026-12-10T00:00:00Z", "2026-12-10T00:00:00Z"),
            )
            tool = conn.execute("SELECT id FROM sys_tools WHERE id='test-tool'").fetchone()
        project = create_project(ProjectCreate(name="Reset Test Project", objective="temporary"))
        result = reset_test_data(backup=True)
        self.assertTrue(Path(result["backup"]).exists())
        with connect() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sys_projects").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sys_chats").fetchone()[0], 0)
            self.assertIsNotNone(conn.execute("SELECT id FROM sys_agents WHERE id=?", (agent["id"],)).fetchone())
            self.assertIsNotNone(conn.execute("SELECT id FROM sys_tools WHERE id=?", (tool["id"],)).fetchone())


if __name__ == "__main__":
    unittest.main()
