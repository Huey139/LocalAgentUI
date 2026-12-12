"""Project start in an unbound chat.

The Main Agent understands the intent (any wording/language, with chat context)
and calls propose_project; the backend renders a confirmation card with buttons;
one confirmation creates the Project and hands off to planning + execution.
A conservative keyword fast path covers explicit one-message requests only.
"""
from __future__ import annotations

import asyncio
import json
from unittest.mock import patch

import pytest

from backend import database
from backend.services import quick_project as qp


# --- keyword fast path: conservative ------------------------------------------

@pytest.mark.parametrize("text", [
    "帮我启动一个新项目：销售报表测试。目标是生成 20 条模拟销售数据，计算总销售额和按地区汇总，输出 sales_report.xlsx。",
    "启动一个新项目：销售报表测试。目标是生成 20 条模拟销售数据，输出 sales_report.xlsx",
    "项目名称：销售报表测试\n目标：生成 20 条模拟销售数据，输出 sales_report.xlsx",
    "Please start a new project: Sales report test. The goal is to generate 20 rows of sample sales data, output sales_report.xlsx.",
    "Start a new project to build a monthly revenue dashboard, output dashboard.xlsx",
])
def test_fast_path_takes_explicit_requests_with_a_clear_requirement(text):
    assert qp.is_fast_path_request(text)


@pytest.mark.parametrize("text", [
    "需要按照项目方式完成，成立项目",      # intent but no requirement -> model decides
    "直接开始创建项目",                    # relies on earlier context -> model
    "Let's run this as a project",
    "怎么创建一个新项目？",                 # a question, not a request
    "How do I start a new project for sales reporting?",
    "帮我整理正式立项方案",                 # explicit Proposal workflow
    "今天天气怎么样",
])
def test_everything_else_goes_to_the_main_agent(text):
    assert not qp.is_fast_path_request(text)
    assert qp.handle_turn({}, text).kind == "none"


def test_draft_extraction_zh_and_en():
    zh = qp.extract_draft("帮我启动一个新项目：销售报表测试。目标是生成 20 条模拟销售数据，输出 sales_report.xlsx。")
    assert (zh["name"], zh["deliverables"], zh["lang"]) == ("销售报表测试", ["sales_report.xlsx"], "zh")
    en = qp.extract_draft("Please start a new project: Sales report test. The goal is to generate 20 rows of sample sales data, output sales_report.xlsx.")
    assert (en["name"], en["deliverables"], en["lang"]) == ("Sales report test", ["sales_report.xlsx"], "en")
    assert en["objective"].startswith("generate 20 rows")


@pytest.mark.parametrize("text,ok", [
    ("确认", True), ("确认，开始", True), ("好的", True), ("开始吧", True), ("确认一下需求再说", False),
    ("yes", True), ("Yes!", True), ("ok", True), ("confirm", True), ("go ahead", True), ("LGTM", True),
    ("yes but change the file name", False),
])
def test_affirmative_detection(text, ok):
    assert qp.is_affirmative(text) is ok


@pytest.mark.parametrize("text", ["取消", "算了", "cancel", "never mind", "stop"])
def test_cancel_detection(text):
    assert qp.is_cancel(text)


def test_pending_draft_revise_confirm_and_cancel():
    chat: dict = {}
    first = qp.handle_turn(chat, "启动一个新项目：销售报表测试。目标是生成 20 条模拟销售数据，输出 sales_report.xlsx")
    assert first.kind == "reply" and first.draft["status"] == "awaiting_confirmation"
    revised = qp.handle_turn(chat, "再加一个按月份汇总")
    assert "补充要求：再加一个按月份汇总" in revised.message
    assert qp.handle_turn(chat, "确认").kind == "create" and qp.DRAFT_KEY not in chat
    qp.handle_turn(chat, "Start a new project to build a revenue dashboard, output dashboard.xlsx")
    assert qp.handle_turn(chat, "cancel").message.startswith("Cancelled")


# --- Main Agent tool -----------------------------------------------------------

class _Manager:
    def __init__(self):
        self.tools = {}

    def register(self, name, description, schema, handler):
        self.tools[name] = (description, schema, handler)


def test_propose_tool_stores_draft_and_does_not_create_anything():
    manager, chat, persisted = _Manager(), {}, []
    qp.register_propose_tool(manager, chat, user_text="直接开始创建项目", on_draft=persisted.append)
    description, schema, handler = manager.tools["propose_project"]
    assert "does NOT create the project" in description and schema["required"] == ["name", "objective"]
    result = handler({"name": "销售报表测试", "objective": "生成 20 条随机销售数据，按地区汇总，输出 sales_report.xlsx"})
    assert result["status"] == "awaiting_user_confirmation"
    draft = chat[qp.DRAFT_KEY]
    assert draft["deliverables"] == ["sales_report.xlsx"] and draft["lang"] == "zh" and draft["source"] == "main_agent"
    assert persisted == [draft]
    with pytest.raises(ValueError):
        handler({"name": "x", "objective": ""})


def test_card_actions_follow_language():
    assert [a["message"] for a in qp.card_actions({"lang": "zh"})] == ["确认", "取消"]
    assert [a["label"] for a in qp.card_actions({"lang": "en"})] == ["Confirm and start", "Cancel"]
    assert all(qp.is_affirmative(a["message"]) or qp.is_cancel(a["message"]) for lang in ("zh", "en") for a in qp.card_actions({"lang": lang}))


def test_planning_instruction_routes_to_bound_project_planning():
    from backend.intent_router import classify_conversation_intent
    instruction = qp.planning_instruction({"objective": "生成 20 条模拟销售数据", "deliverables": ["sales_report.xlsx"]})
    assert classify_conversation_intent(instruction, active_project_id="p1").intent == "existing_project_operation"
    assert "Write task names and descriptions in English" in qp.planning_instruction({"objective": "x", "lang": "en"})


# --- end-to-end through the real chat turn ------------------------------------

@pytest.fixture()
def chat_env(tmp_path, monkeypatch):
    from backend import main

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "quick.db")
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path / "ws"))
    database.initialize_database()
    main._write_chats([{"id": "c1", "title": "t", "category": "Work", "project_id": None, "project_name": None,
                        "created_at": main._now(), "updated_at": main._now(), "messages": []}])
    return main


def _send(main, text):
    return asyncio.run(main._send_message_impl("c1", main.SendMessage(content=text)))


async def _noop(*_a, **_k):
    return {"status": "applied", "num_ctx": 4096, "actual_num_ctx": 4096}


def _model(replies, seen):
    queue = list(replies)

    async def fake(client, body, on_delta=None):
        seen.append(body)
        message = queue.pop(0)
        return {"choices": [{"message": {"role": "assistant", **message}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1}}
    return fake


def _patched(main, fake):
    return [patch.object(main, "_stream_ollama_chat_completion", fake), patch.object(main, "_ensure_ollama_model_runtime", _noop),
            patch.object(main, "_unload_ollama_model_runtime", _noop), patch.object(main, "_verify_post_inference_runtime_context", _noop)]


def _run(main, text, replies, seen):
    patches = _patched(main, _model(replies, seen))
    for p in patches:
        p.start()
    try:
        return _send(main, text)
    finally:
        for p in patches:
            p.stop()


def _last_assistant(main):
    return [m for m in main._read_chats()[0]["messages"] if m["role"] == "assistant" and not m.get("tool_calls")][-1]


def test_fast_path_card_has_buttons_and_uses_no_model(chat_env):
    main = chat_env
    with patch.object(main, "_stream_ollama_chat_completion", side_effect=AssertionError("no model call")):
        _send(main, "帮我启动一个新项目：销售报表测试。目标是生成 20 条模拟销售数据，输出 sales_report.xlsx。")
    message = _last_assistant(main)
    assert "**项目名称**：销售报表测试" in message["content"]
    assert [a["type"] for a in message["ui_actions"]] == ["quick_project.confirm", "quick_project.cancel"]
    with database.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM sys_projects").fetchone()[0] == 0


def test_main_agent_understands_context_and_proposes_via_tool(chat_env):
    """The user-reported conversation: requirement first, 'just create it' later."""
    main = chat_env
    seen: list = []
    _run(main, "我想做个销售报表：随机生成 20 条销售数据，算总销售额和按地区汇总，最后给我 sales_report.xlsx", [{"content": "明白了，还有别的要求吗？"}], seen)
    assert "propose_project" in {t["function"]["name"] for t in seen[-1]["tools"]}
    assert "PROJECT START" in seen[-1]["messages"][0]["content"]
    call = {"id": "c1", "type": "function", "function": {"name": "propose_project", "arguments": json.dumps({
        "name": "销售报表测试", "objective": "随机生成 20 条销售数据，计算总销售额并按地区汇总", "deliverables": ["sales_report.xlsx"]},
        ensure_ascii=False)}}
    _run(main, "直接开始创建项目吧", [{"content": "", "tool_calls": [call]}, {"content": "请确认卡片。"}], seen)
    message = _last_assistant(main)
    assert "**项目名称**：销售报表测试" in message["content"] and "sales_report.xlsx" in message["content"]
    assert "请确认卡片" not in message["content"]  # card text is backend-rendered, not model prose
    assert message["ui_actions"][0]["message"] == "确认"
    with database.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM sys_projects").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM sys_project_discoveries").fetchone()[0] == 0


def test_no_discovery_record_for_unbound_project_talk(chat_env):
    main = chat_env
    _run(main, "需要按照项目方式完成，成立项目", [{"content": "要做什么、输出什么文件？"}], [])
    with database.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM sys_project_discoveries").fetchone()[0] == 0


@pytest.mark.parametrize("request_text,confirm_text,name,notice", [
    ("帮我启动一个新项目：销售报表测试。目标是生成 20 条模拟销售数据，输出 sales_report.xlsx。", "确认", "销售报表测试", "已创建项目 **销售报表测试**"),
    ("Please start a new project: Sales report test. The goal is to generate 20 rows of sample sales data, output sales_report.xlsx.",
     "confirm", "Sales report test", "Created project **Sales report test**"),
])
def test_confirm_creates_binds_and_hands_off_to_planning(chat_env, request_text, confirm_text, name, notice):
    main = chat_env
    _send(main, request_text)
    seen: list = []
    result = _run(main, confirm_text, [{"content": "任务计划已提交。"}], seen)
    chat = main._read_chats()[0]
    with database.connect() as conn:
        project = conn.execute("SELECT id,name FROM sys_projects").fetchone()
    assert project["name"] == name and chat["project_id"] == project["id"]
    assert notice in str(result)
    # Confirming the card authorises the start: P4 active + lifecycle authorised, so execution is not blocked.
    from backend.project_api import is_project_execution_authorized
    assert is_project_execution_authorized(project["id"])
    last_user = [m for m in seen[-1]["messages"] if m.get("role") == "user"][-1]["content"]
    assert "为本项目制定任务计划并开始执行本项目" in last_user
    tool_names = {t["function"]["name"] for t in seen[-1].get("tools", [])}
    assert {"create_project_task_plan", "start_or_resume_project_execution"} <= tool_names
    assert "propose_project" not in tool_names


def test_start_from_chat_activates_initial_p4_without_opening_execution_page(chat_env, monkeypatch):
    """Regression: P4 activation used to happen only in execution_overview (Execution page poll)."""
    from backend.orchestration import project_orchestrator as orch
    from backend.project_api import create_project, ProjectCreate, is_project_execution_authorized
    from backend.project_prompts import get_project_prompt

    project = create_project(ProjectCreate(name="P4 test", objective="Generate data, output a.csv"))
    assert get_project_prompt(project["id"]).get("status") == "pending_review"
    assert not is_project_execution_authorized(project["id"])
    monkeypatch.setattr(orch, "_dispatch_ready_tasks_in_background", lambda *_a, **_k: None, raising=False)
    try:
        asyncio.run(orch.start_project_execution(project["id"]))
    except Exception as exc:  # later steps may need a worker/model; the P4 gate must not be the failure
        assert "Project Prompt (P4) is required" not in str(getattr(exc, "detail", exc))
    assert get_project_prompt(project["id"]).get("active_version")
    assert is_project_execution_authorized(project["id"])
