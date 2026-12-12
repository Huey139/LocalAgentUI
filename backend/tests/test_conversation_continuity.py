"""Regression tests for durable, cumulative and cross-Chat conversation context."""
from __future__ import annotations

import asyncio
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import database, main
from backend.db.migration_manager import MIGRATIONS, ensure_migration_table, _execute_script_transactionally
from backend.context.conversation_manager import assemble_llm_messages, select_history_for_context


class _FakeResponse:
    def __init__(self, payload=None):
        self.payload = payload or {"message": {"role": "assistant", "content": "## Purpose and Topics\nLocalAgentUI context continuity.\n\n## Confirmed Decisions\nSQLite stores all Chat messages."}, "done": True}
        self.content = b"{}"

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class _FakeAsyncClient:
    runtime_loaded = False
    runtime_context = 32768

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def get(self, *args, **kwargs):
        models = [{"name": "test-model", "context_length": self.runtime_context}] if type(self).runtime_loaded else []
        return _FakeResponse({"models": models})

    async def post(self, *args, **kwargs):
        url = str(args[0]) if args else ""
        body = kwargs.get("json") or {}
        if url.endswith("/api/generate"):
            if body.get("keep_alive") == 0:
                type(self).runtime_loaded = False
            elif body.get("options", {}).get("num_ctx"):
                type(self).runtime_context = int(body["options"]["num_ctx"])
                type(self).runtime_loaded = True
        return _FakeResponse()




class _CapturingAsyncClient(_FakeAsyncClient):
    last_payload = None

    async def post(self, url, *args, **kwargs):
        body = kwargs.get("json") or {}
        if "messages" in body:
            type(self).last_payload = body
        return await super().post(url, *args, **kwargs)


class ConversationContinuityTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = database.DB_PATH
        database.DB_PATH = Path(self.temp_dir.name) / "continuity.db"
        database.initialize_database()
        self.original_budget = main.os.environ.get("LOCAL_AGENT_CONTEXT_BUDGET_TOKENS")
        main.os.environ["LOCAL_AGENT_CONTEXT_BUDGET_TOKENS"] = "16384"

    def tearDown(self):
        if self.original_budget is None:
            main.os.environ.pop("LOCAL_AGENT_CONTEXT_BUDGET_TOKENS", None)
        else:
            main.os.environ["LOCAL_AGENT_CONTEXT_BUDGET_TOKENS"] = self.original_budget
        database.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def _create_chat(self, chat_id: str, title: str, project_id=None):
        main._write_chats([{"id": chat_id, "title": title, "category": "Work", "project_id": project_id,
                            "project_name": None, "created_at": main._now(), "updated_at": main._now(), "messages": []}])
        return main._read_chats()[0]

    def test_send_message_request_id_is_idempotent_but_new_ids_are_new_turns(self):
        self._create_chat("idempotency-chat", "Idempotency")
        calls = []

        async def fake_impl(chat_id, payload, event_callback=None):
            calls.append((chat_id, payload.request_id, payload.content))
            return {"chat": {"id": chat_id}, "answer": f"answer-{payload.request_id}"}

        payload = main.SendMessage(content="Newton's first law", request_id="stable-request-1")
        with patch.object(main, "_send_message_impl", fake_impl):
            first = asyncio.run(main.send_message("idempotency-chat", payload))
            retry = asyncio.run(main.send_message("idempotency-chat", payload))
            second_turn = asyncio.run(main.send_message(
                "idempotency-chat", main.SendMessage(content="Newton's first law", request_id="new-request-2")
            ))

        self.assertEqual(first, retry)
        self.assertEqual(len(calls), 2)
        self.assertEqual(second_turn["answer"], "answer-new-request-2")
        with database.connect() as conn:
            rows = conn.execute(
                "SELECT request_id,status FROM sys_chat_turn_requests WHERE chat_id=? ORDER BY request_id",
                ("idempotency-chat",),
            ).fetchall()
        self.assertEqual([(row["request_id"], row["status"]) for row in rows], [
            ("new-request-2", "completed"), ("stable-request-1", "completed")
        ])

    def test_concurrent_requests_for_one_chat_are_serialized(self):
        self._create_chat("serialized-chat", "Serialized")
        active = 0
        maximum_active = 0
        execution_order = []

        async def fake_impl(chat_id, payload, event_callback=None):
            nonlocal active, maximum_active
            active += 1
            maximum_active = max(maximum_active, active)
            execution_order.append(payload.request_id)
            await asyncio.sleep(0.01)
            active -= 1
            return {"chat": {"id": chat_id}, "answer": payload.request_id}

        async def run_both():
            with patch.object(main, "_send_message_impl", fake_impl):
                return await asyncio.gather(
                    main.send_message("serialized-chat", main.SendMessage(content="first", request_id="turn-first")),
                    main.send_message("serialized-chat", main.SendMessage(content="second", request_id="turn-second")),
                )

        asyncio.run(run_both())
        self.assertEqual(maximum_active, 1)
        self.assertEqual(execution_order, ["turn-first", "turn-second"])

    def test_duplicate_in_progress_request_is_not_executed_twice(self):
        self._create_chat("in-progress-chat", "In progress")
        with database.connect() as conn:
            stamp = main._now()
            conn.execute(
                "INSERT INTO sys_chat_turn_requests(chat_id,request_id,status,created_at,updated_at) VALUES(?,?, 'in_progress',?,?)",
                ("in-progress-chat", "busy-request", stamp, stamp),
            )
        with self.assertRaises(main.HTTPException) as raised:
            asyncio.run(main.send_message(
                "in-progress-chat", main.SendMessage(content="do not duplicate", request_id="busy-request")
            ))
        self.assertEqual(raised.exception.status_code, 409)

    def test_more_than_sixteen_messages_are_included_when_within_budget(self):
        messages = [{"id": f"m{i}", "sequence": i, "role": "user" if i % 2 else "assistant",
                     "content": f"message {i}", "created_at": main._now()} for i in range(1, 25)]
        selected, report = select_history_for_context(
            messages, system_prompt="system", context_budget_tokens=10000,
            response_reserve_tokens=0, current_request="latest question",
        )
        self.assertEqual(len(selected), 24)
        self.assertEqual(report["total_stored_messages"], 24)
        self.assertEqual(report["messages_sent"], 24)

    def test_exact_llm_message_assembly_accumulates_history_and_current_request(self):
        history = [{"sequence": i, "role": "user" if i % 2 else "assistant", "content": f"history-{i}"}
                   for i in range(1, 22)]
        history[5]["tool_calls"] = [{"id": "call-x", "type": "function", "function": {"name": "list_projects", "arguments": "{}"}}]
        history[6].update({"role": "tool", "tool_call_id": "call-x", "name": "list_projects"})
        messages, report = assemble_llm_messages(
            "SYSTEM PROMPT", history, "latest user request",
            context_budget_tokens=10000, response_reserve_tokens=0,
        )
        self.assertEqual(messages[0], {"role": "system", "content": "SYSTEM PROMPT"})
        self.assertEqual(messages[-1], {"role": "user", "content": "latest user request"})
        self.assertEqual(len(messages), 23)
        self.assertEqual(messages[6]["tool_calls"][0]["id"], "call-x")
        self.assertEqual(messages[7]["tool_call_id"], "call-x")
        self.assertEqual(report["request_message_count"], 23)
        self.assertTrue(report["current_request_included"])

    def test_oversized_saved_summary_is_bounded_and_recent_history_kept(self):
        history = [
            {"sequence": 1, "role": "user", "content": "recent decision alpha"},
            {"sequence": 2, "role": "assistant", "content": "recent state beta"},
        ]
        oversized_summary = "## Confirmed Decisions\n" + ("Important historical decision and identifier. " * 5000) + "\n## Current State\nKeep this latest project state."
        messages, report = assemble_llm_messages(
            "SYSTEM", history, "start the project",
            summary_text=oversized_summary, covered_through_sequence=0,
            context_budget_tokens=4096, response_reserve_tokens=512,
        )
        self.assertTrue(report["summary_truncated_for_budget"])
        self.assertLess(report["estimated_summary_tokens"], 900)
        self.assertEqual(messages[-1]["content"], "start the project")
        self.assertEqual(report["messages_sent"], 2)
        self.assertIn("SAVED CONVERSATION SUMMARY", messages[0]["content"])

    def test_oversized_system_prompt_has_specific_budget_diagnostic(self):
        with self.assertRaisesRegex(ValueError, "System Prompt alone exceeds"):
            assemble_llm_messages(
                "system " * 5000, [], "start", context_budget_tokens=2048,
                response_reserve_tokens=512,
            )

    def test_send_message_uses_compacted_history_when_summary_covers_older_messages(self):
        prior_messages = [
            {"role": "user" if index % 2 else "assistant", "content": f"prior-history-{index}"}
            for index in range(1, 21)
        ]
        main._write_chats([{"id": "request-capture-chat", "title": "Request Capture", "messages": prior_messages}])
        # The test is specifically about replaying a compacted Chat. Seed the
        # durable summary explicitly; a high trigger threshold intentionally
        # prevents send_message from creating a new summary during this test.
        main._save_chat_summary(
            "request-capture-chat", None,
            "Earlier conversation summary covering the first thirteen messages.",
            13, "test-model",
        )
        original_trigger = main.os.environ.get("LOCAL_AGENT_SUMMARY_TRIGGER_MESSAGES")
        main.os.environ["LOCAL_AGENT_SUMMARY_TRIGGER_MESSAGES"] = "1000"
        _CapturingAsyncClient.last_payload = None
        try:
            with patch.object(main, "_main_agent_config", return_value={"model": "test-model"}), \
                 patch.object(main.httpx, "AsyncClient", _CapturingAsyncClient):
                result = asyncio.run(main.send_message("request-capture-chat", main.SendMessage(content="latest-current-request")))
        finally:
            if original_trigger is None:
                main.os.environ.pop("LOCAL_AGENT_SUMMARY_TRIGGER_MESSAGES", None)
            else:
                main.os.environ["LOCAL_AGENT_SUMMARY_TRIGGER_MESSAGES"] = original_trigger
        sent = _CapturingAsyncClient.last_payload["messages"]
        tool_names = {item["function"]["name"] for item in _CapturingAsyncClient.last_payload.get("tools", [])}
        self.assertTrue({"list_recent_chats", "search_chat_history", "get_chat_history"}.issubset(tool_names))
        self.assertNotIn("sqlite_query", tool_names)  # SQL is not a default Main Agent capability on ordinary chat turns.
        self.assertNotIn("sqlite_modify", tool_names)
        self.assertEqual(sent[0]["role"], "system")
        self.assertLess(len(sent), 22)  # Older history is represented by the rolling summary after compaction.
        self.assertEqual(sent[-1]["content"], "# P6 — Current User Request\n\nlatest-current-request")
        self.assertEqual(result["context_report"]["messages_sent"], 7)
        self.assertTrue(result["context_report"]["summary_included"])
        self.assertEqual(result["context_report"]["request_message_count"], 9)
        self.assertIn("SAVED CONVERSATION SUMMARY", sent[0]["content"])


    def test_explicit_sql_request_is_executed_as_sqlite_query_preflight(self):
        class FakeToolManager:
            def __init__(self):
                self.calls = []

            def execute(self, name, arguments):
                self.calls.append((name, arguments))
                if name == "list_database_tables":
                    result = {"database": "test.db", "database_path": "/tmp/test.db",
                              "schema_version": 1, "tables": [
                                  {"name": "sys_chats"}, {"name": "sys_chat_messages"}
                              ]}
                elif name == "get_table_schema":
                    result = {"table_name": arguments["table_name"], "columns": []}
                elif name == "sqlite_query":
                    result = {"columns": ["chat_id", "chat_title"],
                              "rows": [{"chat_id": "chat-1", "chat_title": "Sales"}],
                              "row_count": 1, "truncated": False}
                else:
                    return '{"success":false,"error":"unexpected tool"}'
                return __import__("json").dumps({"success": True, "tool": name, "result": result})

        request = (
            "请使用 sqlite_query 工具，执行以下 SQL：\n"
            "SELECT c.id AS chat_id, c.title AS chat_title "
            "FROM sys_chats c JOIN sys_chat_messages m ON m.chat_id=c.id "
            "ORDER BY c.updated_at DESC LIMIT 30;"
        )
        manager = FakeToolManager()
        evidence, ok = main._execute_database_preflight(manager, request)
        self.assertTrue(ok)
        self.assertEqual(manager.calls[-1][0], "sqlite_query")
        self.assertIn("SELECT c.id AS chat_id", manager.calls[-1][1]["sql"])
        query_evidence = next(item for item in evidence if item["tool"] == "sqlite_query")
        self.assertEqual(query_evidence["result"]["row_count"], 1)
        self.assertEqual(query_evidence["result"]["rows"][0]["chat_id"], "chat-1")

    def test_explicit_sql_extractor_ignores_requests_without_sql(self):
        self.assertIsNone(main._extract_explicit_readonly_sql("请总结以前的讨论内容。"))
        self.assertEqual(
            main._extract_explicit_readonly_sql("执行以下 SQL：SELECT 1 AS value; 忽略后续文字"),
            "SELECT 1 AS value;",
        )


    def test_proposal_detail_followup_exposes_prepare_proposal_tool(self):
        chat_id = "proposal-detail-followup-chat"
        main._write_chats([{
            "id": chat_id, "title": "Proposal Follow-up", "messages": [
                {"role": "user", "content": "正式立项这个项目"},
                {"role": "assistant", "content": (
                    "A formal project proposal must be prepared first. Please share the required project scope, "
                    "timeline, project name and deliverables."
                )},
            ],
        }])
        _CapturingAsyncClient.last_payload = None
        user_details = (
            "1 项目名称：分析销售数据趋势 2 后续我会给你具体数据，然后使用回归or其他模型来分析这个数据。"
            "3 给出销售数据的趋势分析和预测。4 一个月以内完成。"
        )
        with patch.object(main, "_main_agent_config", return_value={"model": "test-model"}), \
             patch.object(main.httpx, "AsyncClient", _CapturingAsyncClient):
            asyncio.run(main.send_message(chat_id, main.SendMessage(content=user_details)))
        tool_names = {item["function"]["name"] for item in _CapturingAsyncClient.last_payload.get("tools", [])}
        self.assertIn("prepare_project_proposal", tool_names)
        system_prompt = _CapturingAsyncClient.last_payload["messages"][0]["content"]
        self.assertIn("PROPOSAL DETAIL FOLLOW-UP", system_prompt)

    def test_database_tool_mode_keeps_temporary_specialist_delegation_available(self):
        class FakeAgentRegistry:
            def __init__(self, *args, **kwargs):
                pass
            def list_agents(self, **kwargs):
                return [{
                    "agent_id": "sql_agent", "display_name": "SQL Agent", "enabled": True,
                    "model": "qwen3:1.7b", "capabilities": ["data_analysis"],
                    "capability_labels": ["Data Analysis"], "allowed_task_types": ["database query"],
                    "effective_tools": ["sqlite_query"],
                }]

        main._write_chats([{"id": "delegation-routing-chat", "title": "Delegation Routing", "messages": []}])
        _CapturingAsyncClient.last_payload = None
        with patch.object(main, "_main_agent_config", return_value={"model": "test-model"}), \
             patch.object(main.httpx, "AsyncClient", _CapturingAsyncClient), \
             patch.object(main, "AgentRegistry", FakeAgentRegistry):
            asyncio.run(main.send_message(
                "delegation-routing-chat",
                main.SendMessage(content="SELECT 1 AS value"),
            ))
        tool_names = {item["function"]["name"] for item in _CapturingAsyncClient.last_payload.get("tools", [])}
        self.assertIn("sqlite_query", tool_names)
        self.assertIn("delegate_to_specialist", tool_names)
        self.assertIn("search_chat_history", tool_names)

    def test_rolling_summary_and_recent_tail_are_combined_in_model_request(self):
        history = [{"sequence": i, "role": "user" if i % 2 else "assistant", "content": f"message-{i}"}
                   for i in range(1, 21)]
        messages, report = assemble_llm_messages(
            "SYSTEM", history, "current", summary_text="Earlier decision: use SQLite.",
            covered_through_sequence=12, context_budget_tokens=10000, response_reserve_tokens=0,
        )
        self.assertIn("Earlier decision: use SQLite.", messages[0]["content"])
        self.assertEqual([item["content"] for item in messages[1:-1]], [f"message-{i}" for i in range(13, 21)])
        self.assertTrue(report["summary_included"])
        self.assertEqual(report["summary_covers_through_sequence"], 12)

    def test_context_category_breakdown_separates_project_layers(self):
        system = "# P0 — Safety\nSafety rules\n\n---\n\n# P4 — Project Instructions\nProject-specific instructions\n\n---\n\n# P5 — Session and Task Context\nSession metadata"
        model_messages = [{"role": "system", "content": system}, {"role": "user", "content": "current request"}]
        report = main._context_category_breakdown(system, "current request", model_messages)
        self.assertEqual(report["system_context_tokens"], main.estimate_tokens("# P0 — Safety\nSafety rules"))
        self.assertEqual(
            report["project_context_tokens"],
            main.estimate_tokens("# P4 — Project Instructions\nProject-specific instructions"),
        )
        self.assertEqual(
            report["session_context_tokens"],
            main.estimate_tokens("# P5 — Session and Task Context\nSession metadata"),
        )
        self.assertEqual(report["dynamic_context_tokens"], max(
            0, report["total_estimated_input_tokens"]
            - report["system_context_tokens"] - report["project_context_tokens"]
            - report["session_context_tokens"]
        ))

    def test_context_overflow_raises_instead_of_silently_truncating(self):
        messages = [{"sequence": 1, "role": "user", "content": "x" * 4000}]
        with self.assertRaises(OverflowError):
            select_history_for_context(messages, context_budget_tokens=500,
                                      response_reserve_tokens=0, system_prompt="")

    def test_tool_calls_and_tool_results_are_replayed_with_full_fields(self):
        main._write_chats([{"id": "tool-chat", "title": "Tool chat", "messages": [
            {"role": "user", "content": "List projects"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "call-1", "type": "function", "function": {"name": "list_projects", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "call-1", "name": "list_projects", "content": '{"items": []}'},
        ]}])
        loaded = main._read_chats()[0]["messages"]
        selected, _ = select_history_for_context(loaded, context_budget_tokens=10000,
                                                 response_reserve_tokens=0, system_prompt="")
        self.assertEqual(selected[1]["tool_calls"][0]["id"], "call-1")
        self.assertEqual(selected[2]["role"], "tool")
        self.assertEqual(selected[2]["tool_call_id"], "call-1")
        self.assertEqual(selected[2]["name"], "list_projects")

    def test_three_user_turns_with_large_tool_results_fit_by_compacting_tool_payloads(self):
        history = [
            {"sequence": 1, "role": "user", "content": "Use the selected retail sales CSV. Identify key sales drivers and forecast revenue."},
            {"sequence": 2, "role": "assistant", "content": "I will inspect the dataset."},
            {"sequence": 3, "role": "assistant", "content": "", "tool_calls": [{"id": "call-1", "type": "function", "function": {"name": "inspect_csv", "arguments": "{\"resource_id\":\"sales-123\"}"}}]},
            {"sequence": 4, "role": "tool", "tool_call_id": "call-1", "name": "inspect_csv", "content": "CSV schema and sample rows\n" + ("Revenue,Cost,Quantity,Region,Date\n100,70,2,North,2026-01-01\n" * 500)},
            {"sequence": 5, "role": "assistant", "content": "The dataset has revenue, cost, quantity, region and date fields."},
            {"sequence": 6, "role": "user", "content": "Focus on the most important factors affecting sales."},
            {"sequence": 7, "role": "assistant", "content": "I will calculate feature relationships."},
            {"sequence": 8, "role": "assistant", "content": "", "tool_calls": [{"id": "call-2", "type": "function", "function": {"name": "profile_data", "arguments": "{\"resource_id\":\"sales-123\"}"}}]},
            {"sequence": 9, "role": "tool", "tool_call_id": "call-2", "name": "profile_data", "content": "Correlation and data quality report\n" + ("feature correlation statistics and missingness details\n" * 500)},
        ]
        selected, report = select_history_for_context(
            history, system_prompt="system", context_budget_tokens=7000,
            response_reserve_tokens=1000, current_request="Forecast future sales based on the data characteristics.",
        )
        self.assertEqual([m["content"] for m in selected if m["role"] == "user"], [
            history[0]["content"], history[5]["content"]
        ])
        self.assertEqual(len([m for m in selected if m["role"] == "tool"]), 2)
        self.assertEqual(report["tool_results_compacted"], 2)
        self.assertEqual(report["user_messages_preserved"], 2)
        self.assertTrue(all("abbreviated for context" in m["content"] for m in selected if m["role"] == "tool"))

    def test_small_tool_results_and_tool_call_linkage_remain_unchanged(self):
        history = [
            {"sequence": 1, "role": "assistant", "content": "", "tool_calls": [{"id": "call-small", "type": "function", "function": {"name": "lookup", "arguments": "{}"}}]},
            {"sequence": 2, "role": "tool", "tool_call_id": "call-small", "name": "lookup", "content": '{"success":true,"count":2}'},
        ]
        selected, report = select_history_for_context(history, system_prompt="system", context_budget_tokens=4096,
                                                      response_reserve_tokens=512, current_request="continue")
        self.assertEqual(selected[1]["content"], '{"success":true,"count":2}')
        self.assertEqual(selected[1]["tool_call_id"], "call-small")
        self.assertEqual(report["tool_results_compacted"], 0)

    def test_attached_file_snapshot_is_retained_for_follow_up_turns(self):
        main._write_chats([{"id": "file-chat", "title": "File Chat", "messages": [
            {"role": "user", "content": "Analyse this CSV", "context_files": ["data/sales.csv"],
             "context_snapshot": "--- File: data/sales.csv ---\nRevenue,Cost\n100,70"},
        ]}])
        message = main._read_chats()[0]["messages"][0]
        selected, _ = select_history_for_context([message], context_budget_tokens=10000,
                                                 response_reserve_tokens=0, system_prompt="")
        self.assertIn("data/sales.csv", selected[0]["content"])
        self.assertIn("Revenue,Cost", selected[0]["content"])

    def test_each_chat_isolated_in_database(self):
        main._write_chats([
            {"id": "chat-a", "title": "A", "messages": [{"role": "user", "content": "alpha"}]},
            {"id": "chat-b", "title": "B", "messages": [{"role": "user", "content": "beta"}]},
        ])
        chats = main._read_chats()
        self.assertEqual({chat["id"] for chat in chats}, {"chat-a", "chat-b"})
        self.assertEqual(next(c for c in chats if c["id"] == "chat-a")["messages"][0]["content"], "alpha")
        self.assertEqual(next(c for c in chats if c["id"] == "chat-b")["messages"][0]["content"], "beta")

    def test_relevant_prior_chat_summary_is_retrieved_but_unrelated_chat_is_not(self):
        main._write_chats([
            {"id": "old-dev", "title": "LocalAgentUI development", "messages": []},
            {"id": "old-food", "title": "Dinner ideas", "messages": []},
            {"id": "new-chat", "title": "New Chat", "messages": []},
        ])
        with database.connect() as conn:
            conn.execute("INSERT INTO sys_chat_summaries(chat_id,summary_text,covered_through_sequence,created_at,updated_at) VALUES(?,?,?,?,?)",
                         ("old-dev", "LocalAgentUI V2.7.1 Main Agent conversation context continuity and SQLite history design.", 12, main._now(), main._now()))
            conn.execute("INSERT INTO sys_chat_summaries(chat_id,summary_text,covered_through_sequence,created_at,updated_at) VALUES(?,?,?,?,?)",
                         ("old-food", "Dinner recipes, vegetables and meal planning.", 8, main._now(), main._now()))
        relevant = main._retrieve_cross_chat_context("继续 LocalAgentUI Main Agent 上下文管理", "new-chat")
        unrelated = main._retrieve_cross_chat_context("今天晚餐吃什么", "new-chat")
        self.assertIn("old-dev", relevant)
        self.assertNotIn("old-food", relevant)
        self.assertEqual(unrelated, "")

    def test_saved_memory_retrieval_respects_project_scope(self):
        project = main._execute_management_tool("create_project", {"name": "Memory Scope Project"})
        project_id = project["id"]
        main._write_chats([
            {"id": "project-chat", "title": "Project Chat", "project_id": project_id, "messages": []},
            {"id": "new-chat", "title": "New Chat", "messages": []},
        ])
        with database.connect() as conn:
            conn.execute("INSERT INTO sys_memory_items(id,scope_type,project_id,memory_type,title,content,keywords_json,importance,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                         ("mem-project", "project", project_id, "decision", "Python runtime", "This Project uses Python 3.13.7.", '["python","runtime"]', 5, "active", main._now(), main._now()))
        unrelated = main._retrieve_cross_chat_context("Python runtime", "new-chat")
        related = main._retrieve_cross_chat_context("Python runtime", "new-chat", project_id)
        self.assertNotIn("mem-project", unrelated)
        self.assertIn("mem-project", related)

    def test_short_prior_chat_can_be_retrieved_before_a_summary_exists(self):
        main._write_chats([
            {"id": "short-old", "title": "LocalAgentUI Context Work", "messages": [
                {"role": "user", "content": "We need to fix Main Agent conversation continuity in LocalAgentUI."},
                {"role": "assistant", "content": "Use SQLite history and preserve tool call messages."},
            ]},
            {"id": "new-chat", "title": "New Chat", "messages": []},
        ])
        result = main._retrieve_cross_chat_context("Continue LocalAgentUI Main Agent context work", "new-chat")
        self.assertIn("short-old", result)
        self.assertIn("SQLite history", result)

    def test_v006_upgrade_preserves_existing_v005_project_data(self):
        # Build a schema-v5 database, insert a Project, then apply all subsequent migrations.
        database.DB_PATH = Path(self.temp_dir.name) / "upgrade-from-v5.db"
        with database.connect() as conn:
            ensure_migration_table(conn)
            for migration in MIGRATIONS[:5]:
                sql = migration.load_sql()
                checksum = hashlib.sha256(sql.encode("utf-8")).hexdigest()
                conn.execute("BEGIN IMMEDIATE")
                _execute_script_transactionally(conn, sql)
                conn.execute(
                    "INSERT INTO sys_schema_migrations(version,name,checksum,applied_at,execution_time_ms) VALUES(?,?,?,?,0)",
                    (migration.VERSION, migration.NAME, checksum, main._now()),
                )
                conn.commit()
            conn.execute(
                "INSERT INTO sys_projects(id,name,description,objective,status,priority,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                ("existing-project", "Existing Project", "Keep this row", "Migration preservation test", "planning", "medium", main._now(), main._now()),
            )
        result = database.initialize_database()
        self.assertEqual(result["schema_version"], max(migration.VERSION for migration in MIGRATIONS))
        with database.connect() as conn:
            row = conn.execute("SELECT name,description FROM sys_projects WHERE id='existing-project'").fetchone()
        self.assertEqual(row["name"], "Existing Project")
        self.assertEqual(row["description"], "Keep this row")

    def test_memory_api_persists_lists_and_archives_curated_memory(self):
        memory = asyncio.run(main.create_memory(main.MemoryCreate(
            scope_type="global", memory_type="decision", title="Versioning rule",
            content="Small fixes use PATCH increments.", keywords=["version", "patch"], importance=5,
        )))
        self.assertEqual(memory["status"], "active")
        listed = asyncio.run(main.list_memories(scope_type="global"))
        self.assertTrue(any(item["id"] == memory["id"] for item in listed))
        archived = asyncio.run(main.archive_memory(memory["id"]))
        self.assertEqual(archived["status"], "archived")
        self.assertFalse(any(item["id"] == memory["id"] for item in asyncio.run(main.list_memories())))

    def test_generic_continue_request_retrieves_recent_summary(self):
        main._write_chats([
            {"id": "old-chat", "title": "Previous work", "messages": []},
            {"id": "new-chat", "title": "New Chat", "messages": []},
        ])
        with database.connect() as conn:
            conn.execute("INSERT INTO sys_chat_summaries(chat_id,summary_text,covered_through_sequence,created_at,updated_at) VALUES(?,?,?,?,?)",
                         ("old-chat", "Completed a previous architecture discussion.", 10, main._now(), main._now()))
        result = main._retrieve_cross_chat_context("继续上次", "new-chat")
        self.assertIn("old-chat", result)

    def test_rolling_summary_compacts_older_messages_without_deleting_them(self):
        messages = [{"role": "user" if i % 2 else "assistant", "content": f"message {i}", "created_at": main._now()}
                    for i in range(1, 13)]
        main._write_chats([{"id": "summary-chat", "title": "Summary test", "messages": messages}])
        chat = main._read_chats()[0]
        async def fake_ensure_runtime(_model):
            return {"status": "applied", "target_runtime_context": 4096, "actual_runtime_context": 4096}

        async def fake_runtime_status(_model):
            return {"loaded": True, "actual_runtime_context": 4096, "status_source": "ollama_api_ps"}

        with patch.object(main, "_ensure_ollama_model_runtime", fake_ensure_runtime), \
             patch.object(main, "_get_model_runtime_config", return_value={"num_ctx": 4096}), \
             patch.object(main, "_ollama_runtime_status", fake_runtime_status), \
             patch.object(main.httpx, "AsyncClient", _FakeAsyncClient):
            summary = asyncio.run(main._maybe_compact_chat_history(chat, "test-model"))
        self.assertIsNotNone(summary)
        self.assertEqual(summary["covered_through_sequence"], 4)
        self.assertEqual(len(main._read_chats()[0]["messages"]), 12)

    def test_compaction_timeout_is_single_bounded_attempt_with_cooldown(self):
        messages = [{"role": "user" if i % 2 else "assistant", "content": f"message {i}", "created_at": main._now(), "sequence": i} for i in range(1, 13)]
        main._write_chats([{"id": "timeout-chat", "title": "Timeout test", "messages": messages}])
        chat = main._read_chats()[0]
        calls = {"count": 0}

        async def fake_ensure_runtime(_model):
            return {"status": "applied", "target_runtime_context": 4096, "actual_runtime_context": 4096}

        async def fake_timeout(*args, **kwargs):
            calls["count"] += 1
            raise main.httpx.ReadTimeout("simulated compaction timeout")

        with patch.object(main, "_ensure_ollama_model_runtime", fake_ensure_runtime), \
             patch.object(main, "_get_model_runtime_config", return_value={"num_ctx": 4096}), \
             patch.object(main.httpx, "AsyncClient", _FakeAsyncClient), \
             patch.object(main, "ollama_native_chat", fake_timeout):
            first = asyncio.run(main._maybe_compact_chat_history(chat, "test-model", force=True))
            second = asyncio.run(main._maybe_compact_chat_history(chat, "test-model", force=True))
        self.assertIsNone(first)
        self.assertIsNone(second)
        self.assertEqual(calls["count"], 1)
        self.assertEqual(len(main._read_chats()[0]["messages"]), 12)
        main._COMPACTION_FAILURE_UNTIL.pop("timeout-chat", None)


if __name__ == "__main__":
    unittest.main()
