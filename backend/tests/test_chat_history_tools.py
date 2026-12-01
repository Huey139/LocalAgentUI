from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from backend import database
from backend.database import initialize_database, connect
from backend.tools.chat_history_tools import register_chat_history_tools
from backend.tools.tool_manager import ToolManager


class ChatHistoryToolTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = database.DB_PATH
        database.DB_PATH = Path(self.temp_dir.name) / "chat-history.db"
        initialize_database()
        with connect() as conn:
            conn.execute(
                "INSERT INTO sys_chats(id,title,category,metadata_json,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                ("chat-sales", "Sales Trend Discussion", "Work", "{}", "2026-11-29T00:00:00Z", "2026-11-29T00:00:00Z"),
            )
            conn.execute(
                "INSERT INTO sys_chat_messages(id,chat_id,sequence,role,content,metadata_json,created_at) VALUES(?,?,?,?,?,?,?)",
                ("msg-1", "chat-sales", 1, "user", "We discussed monthly sales trend analysis and seasonality.", "{}", "2026-11-29T00:01:00Z"),
            )

    def tearDown(self):
        database.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()


    def test_list_recent_chats_supports_broad_history_requests(self):
        manager = ToolManager()
        register_chat_history_tools(manager)
        import asyncio
        envelope = asyncio.run(manager.execute_async_result("list_recent_chats", {"limit": 10}))
        self.assertTrue(envelope["success"])
        self.assertEqual(envelope["result"]["count"], 1)
        self.assertEqual(envelope["result"]["chats"][0]["chat_id"], "chat-sales")
        self.assertEqual(envelope["result"]["chats"][0]["message_count"], 1)

    def test_search_chat_history_returns_matching_chat_and_message(self):
        manager = ToolManager()
        register_chat_history_tools(manager)
        result = manager.execute_async_result("search_chat_history", {"query": "monthly sales trend"})
        import asyncio
        envelope = asyncio.run(result)
        self.assertTrue(envelope["success"])
        self.assertEqual(envelope["result"]["count"], 1)
        self.assertEqual(envelope["result"]["messages"][0]["chat_id"], "chat-sales")

    def test_get_chat_history_returns_ordered_transcript(self):
        manager = ToolManager()
        register_chat_history_tools(manager)
        import asyncio
        envelope = asyncio.run(manager.execute_async_result("get_chat_history", {"chat_id": "chat-sales"}))
        self.assertTrue(envelope["success"])
        self.assertEqual(envelope["result"]["messages"][0]["sequence"], 1)
        self.assertEqual(envelope["result"]["messages"][0]["role"], "user")

    def test_get_chat_history_reports_unknown_chat(self):
        manager = ToolManager()
        register_chat_history_tools(manager)
        import asyncio
        envelope = asyncio.run(manager.execute_async_result("get_chat_history", {"chat_id": "missing"}))
        self.assertFalse(envelope["success"])
        self.assertEqual(envelope["error_type"], "KeyError")

    def test_scoped_search_never_returns_other_projects_or_global_chats(self):
        with connect() as conn:
            conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES(?,?,?,?)", ("project-a", "Project A", "2026-11-29", "2026-11-29"))
            conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES(?,?,?,?)", ("project-b", "Project B", "2026-11-29", "2026-11-29"))
            conn.execute("UPDATE sys_chats SET project_id=? WHERE id=?", ("project-a", "chat-sales"))
            conn.execute("INSERT INTO sys_chats(id,title,category,project_id,metadata_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?)", ("chat-other", "Other Project", "Work", "project-b", "{}", "2026-11-29", "2026-11-29"))
            conn.execute("INSERT INTO sys_chat_messages(id,chat_id,sequence,role,content,metadata_json,created_at) VALUES(?,?,?,?,?,?,?)", ("msg-other", "chat-other", 1, "user", "monthly sales trend confidential", "{}", "2026-11-29"))
        manager = ToolManager()
        register_chat_history_tools(manager, current_chat_id="current-chat", project_id="project-a", scoped=True)
        import asyncio
        envelope = asyncio.run(manager.execute_async_result("search_chat_history", {"query": "monthly sales trend"}))
        self.assertTrue(envelope["success"])
        self.assertEqual([row["chat_id"] for row in envelope["result"]["messages"]], ["chat-sales"])

    def test_scoped_transcript_read_rejects_other_project(self):
        with connect() as conn:
            conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES(?,?,?,?)", ("project-b", "Project B", "2026-11-29", "2026-11-29"))
            conn.execute("INSERT INTO sys_chats(id,title,category,project_id,metadata_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?)", ("chat-other", "Other Project", "Work", "project-b", "{}", "2026-11-29", "2026-11-29"))
        manager = ToolManager()
        register_chat_history_tools(manager, current_chat_id="current-chat", project_id="project-a", scoped=True)
        import asyncio
        envelope = asyncio.run(manager.execute_async_result("get_chat_history", {"chat_id": "chat-other"}))
        self.assertFalse(envelope["success"])
        self.assertEqual(envelope["error_type"], "PermissionError")


if __name__ == "__main__":
    unittest.main()
