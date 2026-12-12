"""Conversation persistence and category management regression tests."""
from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from backend import main, database


class ChatManagementTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        base = Path(self.temp_dir.name)
        self.original_db_path = database.DB_PATH
        database.DB_PATH = base / "test.db"
        database.initialize_database()
        self.chats_file = base / "chats.json"
        self.categories_file = base / "categories.json"
        self.categories_file.write_text(json.dumps(["Work", "Learning"]), encoding="utf-8")
        self.patchers = [
            patch.object(main, "CHATS_FILE", self.chats_file),
            patch.object(main, "CATEGORIES_FILE", self.categories_file),
        ]
        for item in self.patchers:
            item.start()
        main._write_chats([
            {"id": "keep-1", "title": "Keep me", "category": "Work", "messages": [{"role": "user", "content": "x"}]},
            {"id": "delete-1", "title": "Delete me", "category": "Learning", "messages": [{"role": "user", "content": "y"}]},
        ])

    def tearDown(self):
        for item in self.patchers:
            item.stop()
        database.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def test_delete_category_preserves_conversations_as_uncategorised(self):
        result = asyncio.run(main.delete_category("Learning"))
        chats = main._read_chats()
        categories = json.loads(self.categories_file.read_text(encoding="utf-8"))
        self.assertEqual(result["moved_conversations"], 1)
        self.assertEqual(categories, ["Work"])
        self.assertEqual(next(chat for chat in chats if chat["id"] == "delete-1")["category"], "未分类")
        self.assertEqual(len(chats), 2)

    def test_delete_chat_removes_conversation_and_messages(self):
        result = asyncio.run(main.delete_chat("delete-1"))
        chats = main._read_chats()
        self.assertEqual(result["status"], "deleted")
        self.assertEqual([chat["id"] for chat in chats], ["keep-1"])
        with database.connect() as conn:
            count = conn.execute("SELECT COUNT(*) FROM sys_chat_messages WHERE chat_id='delete-1'").fetchone()[0]
        self.assertEqual(count, 0)

    def test_delete_chat_cleans_chat_state_and_detaches_durable_records(self):
        stamp = database.now_iso()
        with database.connect() as conn:
            conn.execute(
                "INSERT INTO sys_business_contexts(chat_id,object_type,object_id,context_json,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                ("delete-1", "proposal", "proposal-1", "{}", stamp, stamp),
            )
            conn.execute(
                "INSERT INTO sys_project_discoveries(discovery_id,title,status,origin_chat_id,current_chat_id,original_request,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                ("discovery-1", "Keep discovery", "open", "delete-1", "delete-1", "request", stamp, stamp),
            )
            conn.execute(
                "INSERT INTO sys_conversation_workflows(chat_id,intent,workflow_state,discovery_id,context_json,updated_at) VALUES(?,?,?,?,?,?)",
                ("delete-1", "new_project_discovery", "discovery", "discovery-1", "{}", stamp),
            )
            conn.execute(
                "INSERT INTO sys_workflow_checkpoints(checkpoint_id,chat_id,workflow_type,workflow_id,step_name,checkpoint_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                ("checkpoint-1", "delete-1", "discovery", "discovery-1", "assessment", "{}", stamp, stamp),
            )
            conn.execute(
                "INSERT INTO sys_workspaces(workspace_id,workspace_type,chat_id,name,root_path,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                ("workspace-1", "temporary", "delete-1", "Temporary", "/tmp/workspace-1", stamp, stamp),
            )
            conn.execute(
                "INSERT INTO sys_execution_evidence(evidence_id,chat_id,action,status,result_json,created_at) VALUES(?,?,?,?,?,?)",
                ("evidence-1", "delete-1", "test_action", "succeeded", "{}", stamp),
            )
            conn.execute(
                "INSERT INTO sys_business_decision_registry(id,discovery_id,decision_key,decision_value_json,decision_status,source_chat_id,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                ("decision-1", "discovery-1", "objective", '"sales analysis"', "confirmed", "delete-1", stamp, stamp),
            )

        result = asyncio.run(main.delete_chat("delete-1"))
        self.assertEqual(result["status"], "deleted")
        with database.connect() as conn:
            for table in ("sys_chats", "sys_chat_messages", "sys_business_contexts", "sys_conversation_workflows", "sys_workflow_checkpoints"):
                count = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {'id' if table == 'sys_chats' else 'chat_id'}='delete-1'").fetchone()[0]
                self.assertEqual(count, 0, f"{table} retained deleted Chat state")
            workspace = conn.execute("SELECT chat_id FROM sys_workspaces WHERE workspace_id='workspace-1'").fetchone()
            evidence = conn.execute("SELECT chat_id FROM sys_execution_evidence WHERE evidence_id='evidence-1'").fetchone()
            discovery = conn.execute("SELECT origin_chat_id,current_chat_id FROM sys_project_discoveries WHERE discovery_id='discovery-1'").fetchone()
            decision = conn.execute("SELECT source_chat_id FROM sys_business_decision_registry WHERE id='decision-1'").fetchone()
        self.assertIsNone(workspace["chat_id"])
        self.assertIsNone(evidence["chat_id"])
        self.assertEqual((discovery["origin_chat_id"], discovery["current_chat_id"]), ("", ""))
        self.assertIsNone(decision["source_chat_id"])

    def test_delete_missing_chat_returns_404(self):
        with self.assertRaises(HTTPException) as context:
            asyncio.run(main.delete_chat("missing"))
        self.assertEqual(context.exception.status_code, 404)

    def test_protected_category_cannot_be_deleted(self):
        with self.assertRaises(HTTPException) as context:
            asyncio.run(main.delete_category("未分类"))
        self.assertEqual(context.exception.status_code, 400)

    def test_legacy_json_is_migrated_and_kept_as_backup(self):
        with database.connect() as conn:
            conn.execute("DELETE FROM sys_chat_messages")
            conn.execute("DELETE FROM sys_chats")
        legacy = [{"id": "legacy-1", "title": "Legacy", "category": "Work",
                   "messages": [{"role": "user", "content": "first message"},
                                {"role": "assistant", "content": "reply"}]}]
        self.chats_file.write_text(json.dumps(legacy), encoding="utf-8")
        main._migrate_legacy_chats_file()
        migrated = main._read_chats()
        self.assertEqual(migrated[0]["id"], "legacy-1")
        self.assertEqual([m["content"] for m in migrated[0]["messages"]], ["first message", "reply"])
        self.assertTrue(self.chats_file.with_name("chats.json.legacy.bak").exists())

    def test_project_binding_is_persisted_and_resolved_before_agent_tools(self):
        stamp = database.now_iso()
        with database.connect() as conn:
            conn.execute(
                "INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES(?,?,?,?)",
                ("project-a", "Project A", stamp, stamp),
            )
        updated = asyncio.run(main.update_chat("keep-1", main.ChatUpdate(project_id="project-a")))
        self.assertEqual(updated["project_id"], "project-a")
        with database.connect() as conn:
            row = conn.execute("SELECT project_id FROM sys_chats WHERE id='keep-1'").fetchone()
            business = conn.execute("SELECT project_id FROM sys_business_contexts WHERE chat_id='keep-1'").fetchone()
        self.assertEqual(row["project_id"], "project-a")
        self.assertEqual(business["project_id"], "project-a")
        self.assertEqual(main._resolve_persisted_chat_project(updated), "project-a")

    def test_project_binding_can_be_recovered_from_business_context(self):
        stamp = database.now_iso()
        with database.connect() as conn:
            conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES(?,?,?,?)", ("project-b", "Project B", stamp, stamp))
            conn.execute("INSERT INTO sys_business_contexts(chat_id,object_type,object_id,project_id,context_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?)", ("keep-1", "project", "project-b", "project-b", "{}", stamp, stamp))
        chat = next(item for item in main._read_chats() if item["id"] == "keep-1")
        self.assertEqual(main._resolve_persisted_chat_project(chat), "project-b")
        self.assertEqual(chat["project_name"], "Project B")

    def test_messages_are_persisted_per_chat_in_sequence(self):
        chats = main._read_chats()
        first = next(chat for chat in chats if chat["id"] == "keep-1")
        first["messages"].extend([
            {"role": "assistant", "content": "tool requested", "tool_calls": [{"id": "call-1", "type": "function", "function": {"name": "list_projects", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "call-1", "name": "list_projects", "content": '{"items": []}'},
        ])
        main._write_chats(chats)
        reloaded = next(chat for chat in main._read_chats() if chat["id"] == "keep-1")
        self.assertEqual([item["sequence"] for item in reloaded["messages"]], [1, 2, 3])
        self.assertEqual(reloaded["messages"][1]["tool_calls"][0]["id"], "call-1")
        self.assertEqual(reloaded["messages"][2]["tool_call_id"], "call-1")


if __name__ == "__main__":
    unittest.main()
