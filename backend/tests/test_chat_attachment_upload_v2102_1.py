from __future__ import annotations

import asyncio
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from starlette.datastructures import UploadFile as StarletteUploadFile
from backend import database, main


class ChatAttachmentUploadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.original_db = database.DB_PATH
        database.DB_PATH = root / "test.db"
        database.initialize_database()
        self.workspace_patch = patch.object(main, "WORKSPACE", root / "AgentWorkspace")
        self.workspace_patch.start()
        main.WORKSPACE.mkdir(parents=True, exist_ok=True)
        main._write_chats([{"id": "chat-1", "title": "Test", "category": "Work", "messages": []}])

    def tearDown(self):
        self.workspace_patch.stop()
        database.DB_PATH = self.original_db
        self.temp.cleanup()

    def test_chat_attachment_is_stored_registered_and_context_eligible(self):
        upload = StarletteUploadFile(filename="sales.csv", file=io.BytesIO(b"date,revenue\n2026-01-01,10\n"))
        result = asyncio.run(main.upload_chat_attachment("chat-1", upload))
        self.assertTrue(result["path"].startswith("chat_attachments/"))
        self.assertTrue(result["resource_id"])
        self.assertTrue(result["context_eligible"])
        self.assertTrue((main.WORKSPACE / result["path"]).is_file())
        with database.connect() as conn:
            row = conn.execute("SELECT resource_name FROM sys_resources WHERE resource_id=?", (result["resource_id"],)).fetchone()
        self.assertEqual(row["resource_name"], "sales.csv")

    def test_chat_attachment_rejects_unknown_chat(self):
        upload = StarletteUploadFile(filename="notes.txt", file=io.BytesIO(b"hello"))
        with self.assertRaises(Exception) as context:
            asyncio.run(main.upload_chat_attachment("missing-chat", upload))
        self.assertEqual(getattr(context.exception, "status_code", None), 404)

    def test_non_text_attachment_is_saved_but_not_added_to_text_context(self):
        # V2.22.10.0: Word/Excel/PowerPoint/ZIP are read now; a type with no reader is still only stored.
        upload = StarletteUploadFile(filename="installer.dmg", file=io.BytesIO(b"binary"))
        result = asyncio.run(main.upload_chat_attachment("chat-1", upload))
        self.assertFalse(result["context_eligible"])
        self.assertTrue((main.WORKSPACE / result["path"]).is_file())

    def test_previous_chat_attachment_is_reused_when_user_refers_to_it(self):
        upload = StarletteUploadFile(filename="sales.csv", file=io.BytesIO(b"date,revenue\n2026-01-01,10\n"))
        result = asyncio.run(main.upload_chat_attachment("chat-1", upload))
        chats, chat = main._get_chat("chat-1")
        chat["messages"].append({"role": "user", "content": "请分析附件", "context_files": [result["path"]]})
        resolved = main._resolve_chat_context_files(chat, "看下这个文件是做什么的", [])
        self.assertEqual(resolved, [result["path"]])

    def test_unrelated_followup_does_not_inherit_previous_attachment(self):
        upload = StarletteUploadFile(filename="sales.csv", file=io.BytesIO(b"date,revenue\n2026-01-01,10\n"))
        result = asyncio.run(main.upload_chat_attachment("chat-1", upload))
        chats, chat = main._get_chat("chat-1")
        chat["messages"].append({"role": "user", "content": "请分析附件", "context_files": [result["path"]]})
        self.assertEqual(main._resolve_chat_context_files(chat, "你好，介绍一下自己", []), [])

    def test_attachment_reference_does_not_activate_project_filesystem_tools(self):
        self.assertFalse(main._needs_project_tools("看下这个文件是做什么的"))
        self.assertFalse(main._needs_workspace_file_tools("看下这个文件是做什么的"))
        self.assertTrue(main._needs_project_tools("请读取项目源码 frontend/src/App.jsx"))
        self.assertTrue(main._needs_workspace_file_tools("请列出项目目录中的文件"))


if __name__ == "__main__":
    unittest.main()
