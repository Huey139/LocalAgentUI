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
    # V2.22.7.0: the card's language is the setting (English by default), not the request's language.
    assert (zh["name"], zh["deliverables"], zh["lang"]) == ("销售报表测试", ["sales_report.xlsx"], "en")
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


@pytest.mark.zh_ui
def test_pending_draft_revise_confirm_and_cancel():
    chat: dict = {}
    first = qp.handle_turn(chat, "启动一个新项目：销售报表测试。目标是生成 20 条模拟销售数据，输出 sales_report.xlsx")
    assert first.kind == "reply" and first.draft["status"] == "awaiting_confirmation"
    # V2.22.2.0: a change goes to the Main Agent; without its draft the marked fallback applies.
    revised = qp.handle_turn(chat, "再加一个按月份汇总")
    assert revised.kind == "revise" and chat[qp.DRAFT_KEY]["requirements"] == first.draft["requirements"]
    fallback = qp.fallback_revision(chat, "再加一个按月份汇总")
    assert fallback["requirements"][-1] == "再加一个按月份汇总" and "模型没有给出修改后的草稿" in fallback["changes"][-1]
    assert qp.handle_turn(chat, "确认").kind == "create" and qp.DRAFT_KEY not in chat
    qp.handle_turn(chat, "Start a new project to build a revenue dashboard, output dashboard.xlsx")
    # V2.22.7.0: replies follow Settings → Language (Chinese here), whatever language the message is in.
    assert qp.handle_turn(chat, "cancel").message.startswith("已取消")


# --- Main Agent tool -----------------------------------------------------------

class _Manager:
    def __init__(self):
        self.tools = {}

    def register(self, name, description, schema, handler):
        self.tools[name] = (description, schema, handler)


@pytest.mark.zh_ui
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
    assert [a.get("message") for a in qp.card_actions({"lang": "zh"})] == ["确认", None, "取消"]
    assert [a["label"] for a in qp.card_actions({"lang": "en"})] == ["Confirm and start", "Edit checklist", "Discard draft"]
    assert qp.card_actions({"lang": "en"})[2]["confirm_text"].startswith("Discard this project draft?")
    sent = [a for lang in ("zh", "en") for a in qp.card_actions({"lang": lang}) if "message" in a]
    assert all(qp.is_affirmative(a["message"]) or qp.is_cancel(a["message"]) for a in sent)
    edit = qp.card_actions({"lang": "zh", "requirements": ["a", "b"]})[1]
    assert edit["type"] == "quick_project.edit_requirements" and edit["requirements"] == ["a", "b"]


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


async def _no_drafter(*_a, **_k):
    # Tests must never reach a real Ollama (on a developer's machine one is running).
    raise ConnectionError("no model server in tests")


def _patched(main, fake):
    return [patch.object(main, "_stream_ollama_chat_completion", fake), patch.object(main, "_ensure_ollama_model_runtime", _noop),
            patch.object(main, "_unload_ollama_model_runtime", _noop), patch.object(main, "_verify_post_inference_runtime_context", _noop),
            patch.object(main, "ollama_native_chat", _no_drafter)]


def _run(main, text, replies, seen):
    patches = _patched(main, _model(replies, seen))
    for p in patches:
        p.start()
    try:
        return _send(main, text)
    finally:
        for p in reversed(patches):
            p.stop()


def _last_assistant(main):
    return [m for m in main._read_chats()[0]["messages"] if m["role"] == "assistant" and not m.get("tool_calls")][-1]


@pytest.mark.zh_ui
def test_fast_path_card_has_buttons_and_uses_no_model(chat_env):
    main = chat_env
    with patch.object(main, "_stream_ollama_chat_completion", side_effect=AssertionError("no model call")):
        _send(main, "帮我启动一个新项目：销售报表测试。目标是生成 20 条模拟销售数据，输出 sales_report.xlsx。")
    message = _last_assistant(main)
    assert "**项目名称**：销售报表测试" in message["content"]
    assert [a["type"] for a in message["ui_actions"]] == ["quick_project.confirm", "quick_project.edit_requirements", "quick_project.cancel"]
    with database.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM sys_projects").fetchone()[0] == 0


@pytest.mark.zh_ui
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
    pytest.param("帮我启动一个新项目：销售报表测试。目标是生成 20 条模拟销售数据，输出 sales_report.xlsx。", "确认", "销售报表测试",
                 "已创建项目 **销售报表测试**", marks=pytest.mark.zh_ui),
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


# --- V2.22.2.0: the Main Agent understands the request and every change to the draft ---------

COFFEE = ("帮我启动一个新项目：咖啡连锁店销售分析与下月预测2。数据是附件 coffee_sales_2024-11_2026-10.csv（订单级明细，每行一笔订单，"
          "net_sales 是这笔订单的净销售额）。要求：数据检查：行数、列、日期范围、缺失值、重复行，写成 data_quality.md "
          "按月汇总：输出 monthly_sales.csv 趋势预测：用 t 对月销售额做线性回归，预测 2026-11（t=25），输出 forecast_2026_11.csv 和 trend_model.json "
          "报告：生成 sales_report.pdf 最后做一次整体 QA")
FIRST_DRAFT = {
    "name": "咖啡连锁店销售分析与下月预测2",
    "objective": "分析咖啡连锁店订单数据并预测 2026-11 销售额",
    "deliverables": ["coffee_sales_2024-11_2026-10.csv", "data_quality.md", "monthly_sales.csv", "forecast_2026_11.csv",
                     "trend_model.json", "sales_report.pdf"],
    "requirements": ["数据检查写成 data_quality.md", "按月汇总输出 monthly_sales.csv",
                     "用 t 对月销售额做线性回归，预测 2026-11（t=25），输出 forecast_2026_11.csv 和 trend_model.json",
                     "生成 sales_report.pdf，含趋势图和预测结论", "最后做一次整体 QA"],
}
REVISED = {
    **FIRST_DRAFT,
    "deliverables": [*FIRST_DRAFT["deliverables"], "model_comparison.csv"],
    "requirements": ["数据检查写成 data_quality.md", "按月汇总输出 monthly_sales.csv",
                     "用 t 对月销售额分别做线性回归和随机森林，预测 2026-11（t=25），输出两个模型的 forecast_2026_11.csv、trend_model.json 和 model_comparison.csv",
                     "生成 sales_report.pdf，含两个模型的趋势图、预测结论和对比分析", "最后做一次整体 QA，核对两个模型的结果"],
}


def _call(args: dict) -> dict:
    return {"id": "p1", "type": "function", "function": {"name": "propose_project", "arguments": json.dumps(args, ensure_ascii=False)}}


@pytest.mark.zh_ui
@pytest.mark.model_first
def test_a_project_request_is_understood_by_the_main_agent(chat_env):
    main, seen = chat_env, []
    _run(main, COFFEE, [{"content": "", "tool_calls": [_call(FIRST_DRAFT)]}, {"content": "请确认。"}], seen)
    assert seen, "the request must reach the model"
    message = _last_assistant(main)["content"]
    assert "**项目名称**：咖啡连锁店销售分析与下月预测2" in message
    files = message.split("**交付文件**")[1].split("\n")[0]
    assert "coffee_sales_2024-11_2026-10.csv" not in files and "`data_quality.md`" in files  # the input data is not a deliverable


@pytest.mark.zh_ui
@pytest.mark.model_first
def test_a_change_to_the_draft_is_revised_by_the_main_agent_and_marked(chat_env):
    main, seen = chat_env, []
    _run(main, COFFEE, [{"content": "", "tool_calls": [_call(FIRST_DRAFT)]}, {"content": "请确认。"}], seen)
    change = "R5 做趋势预测模型时，调整为使用线性回归和随机森林两种方法，然后后续相关任务和输出包含这两个模型的结果和分析。"
    _run(main, change, [{"content": "", "tool_calls": [_call(REVISED)]}, {"content": "已修改，请确认。"}], seen)
    prompt = seen[-1]["messages"][0]["content"]
    assert "PROJECT DRAFT PENDING CONFIRMATION" in prompt and "数据检查写成 data_quality.md" in prompt
    message = _last_assistant(main)["content"]
    checklist = message.split("需求清单")[1].split("本次修改")[0]
    assert "随机森林" in checklist and "补充要求" not in message and "调整为使用线性回归和随机森林两种方法，然后" not in checklist
    changes = message.split("本次修改")[1]
    assert "修改 R3" in changes and "修改 R4" in changes and "修改 R5" in changes and "新增交付文件：model_comparison.csv" in changes
    assert _last_assistant(main)["ui_actions"][0]["message"] == "确认"


@pytest.mark.model_first
def test_a_question_about_the_draft_is_answered_and_the_card_kept(chat_env):
    main, seen = chat_env, []
    _run(main, COFFEE, [{"content": "", "tool_calls": [_call(FIRST_DRAFT)]}, {"content": "请确认。"}], seen)
    _run(main, "随机森林需要设置随机种子吗？", [{"content": "需要，建议固定 random_state=42。要我加进 R3 吗？"}], seen)
    message = _last_assistant(main)
    assert "random_state=42" in message["content"]
    from backend.services import quick_project as qp_mod
    chat = next(iter(main._read_chats().values())) if isinstance(main._read_chats(), dict) else main._read_chats()[0]
    assert chat[qp_mod.DRAFT_KEY]["requirements"] == FIRST_DRAFT["requirements"]


@pytest.mark.zh_ui
@pytest.mark.model_first
def test_when_the_model_gives_no_draft_the_marked_fallback_keeps_the_flow_going(chat_env):
    main, seen = chat_env, []
    _run(main, COFFEE, [{"content": "好的。"}], seen)  # no tool call: keyword draft as fallback
    first = _last_assistant(main)
    assert "**需求清单" in first["content"] and first["ui_actions"]
    _run(main, "再加一个按门店类型汇总", [{"content": "好的，已经记下。"}], seen)  # prose, no revised draft
    message = _last_assistant(main)["content"]
    assert "再加一个按门店类型汇总" in message and "模型没有给出修改后的草稿" in message


def test_input_files_are_not_deliverables():
    text = "数据是附件 coffee_sales.csv，输出 monthly_sales.csv 和 report.pdf"
    assert qp.output_files(["coffee_sales.csv", "monthly_sales.csv", "report.pdf"], text) == ["monthly_sales.csv", "report.pdf"]
    assert qp.output_files(["a.csv", "b.md"], "", attachments=["chat_attachments/x/a.csv"]) == ["b.md"]
    assert qp.extract_draft(COFFEE)["deliverables"][0] == "data_quality.md"


# --- V2.22.2.1: the focused drafting call ------------------------------------------------------

REAL_REQUEST = (
    "帮我启动一个新项目：咖啡连锁店销售分析与下月预测2。数据是附件 coffee_sales_2024-11_2026-10.csv（订单级明细，每行一笔订单，"
    "net_sales 是这笔订单的净销售额）。要求：\n\n数据检查：行数、列、日期范围、缺失值、重复行，写成 data_quality.md 按月汇总：输出 "
    "monthly_sales.csv，列为 month、t、orders、net_sales，t 是月份序号 1 到 24（不是天数） 趋势预测：用 t 对月销售额做线性回归，预测 "
    "2026-11（t=25）的月销售额，输出 forecast_2026_11.csv 和 trend_model.json（slope、intercept、r2） 影响因素：在订单级数据上，用 net_sales "
    "对门店类型（基准：社区）、渠道（基准：堂食）、是否促销、气温做多元线性回归。分类变量用 one-hot；气温缺失的行删除并说明删了几行；"
    "不要用 quantity、unit_price、discount，因为 net_sales 是用它们算出来的。输出 drivers.csv（变量、系数、p 值） 报告：生成 sales_report.pdf，"
    "包含月度销售趋势图（带预测点）、预测结论、主要影响因素的解释 最后做一次整体 QA，逐条核对以上要求")
DRAFTED = {
    "action": "propose", "name": "咖啡连锁店销售分析与下月预测2",
    "objective": "基于订单级数据 coffee_sales_2024-11_2026-10.csv（net_sales 为每笔订单净销售额）做数据检查、月度汇总、趋势预测和影响因素分析，并生成报告。",
    "deliverables": ["coffee_sales_2024-11_2026-10.csv", "data_quality.md", "monthly_sales.csv", "forecast_2026_11.csv",
                     "trend_model.json", "drivers.csv", "sales_report.pdf"],
    "requirements": [
        "数据检查：行数、列、日期范围、缺失值、重复行，写成 data_quality.md",
        "按月汇总：输出 monthly_sales.csv，列为 month、t、orders、net_sales，t 是月份序号 1 到 24（不是天数）",
        "趋势预测：用 t 对月销售额做线性回归，预测 2026-11（t=25），输出 forecast_2026_11.csv 和 trend_model.json（slope、intercept、r2）",
        "影响因素：订单级数据上用 net_sales 对门店类型（基准：社区）、渠道（基准：堂食）、是否促销、气温做多元线性回归",
        "分类变量用 one-hot", "气温缺失的行删除并说明删了几行", "不要用 quantity、unit_price、discount",
        "输出 drivers.csv（变量、系数、p 值）",
        "报告：生成 sales_report.pdf，包含月度销售趋势图（带预测点）、预测结论、主要影响因素的解释",
        "最后做一次整体 QA，逐条核对以上要求"],
}
DRAFTED_RF = {**DRAFTED,
              "deliverables": [*DRAFTED["deliverables"], "model_comparison.csv"],
              "requirements": [*DRAFTED["requirements"][:2],
                               "趋势预测：用 t 对月销售额分别做线性回归和随机森林，预测 2026-11（t=25），输出两个模型的 forecast_2026_11.csv、trend_model.json 和 model_comparison.csv",
                               *DRAFTED["requirements"][3:8],
                               "报告：生成 sales_report.pdf，包含两个模型的月度销售趋势图（带预测点）、预测结论与对比、主要影响因素的解释",
                               "最后做一次整体 QA，逐条核对以上要求，包括两个模型的结果"]}


def _drafter(replies, calls):
    queue = list(replies)

    async def fake(client, base_url, body, *, num_ctx, on_delta=None):
        calls.append(body)
        reply = queue.pop(0)
        return {"choices": [{"message": {"role": "assistant", "content": reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False)}}]}
    return fake


def _run_drafter(main, text, replies, calls, general=None):
    general_seen: list = []
    patches = [*_patched(main, _model(general or [], general_seen)), patch.object(main, "ollama_native_chat", _drafter(replies, calls))]
    for p in patches:
        p.start()
    try:
        _send(main, text)
    finally:
        for p in reversed(patches):
            p.stop()
    return general_seen


@pytest.mark.zh_ui
@pytest.mark.model_first
def test_the_real_request_is_drafted_by_one_focused_call(chat_env):
    main, calls = chat_env, []
    general = _run_drafter(main, REAL_REQUEST, [DRAFTED], calls)
    assert general == [], "the general Main Agent turn is not needed"
    body = calls[0]
    assert body["response_format"]["type"] == "json_schema" and "tools" not in body and len(body["messages"][0]["content"]) < 3000
    message = _last_assistant(main)
    checklist = message["content"].split("需求清单")[1]
    assert "**R1** 数据检查" in checklist and "**R10** 最后做一次整体 QA" in checklist
    assert "**R1** 咖啡连锁店销售分析与下月预测2" not in checklist
    files = message["content"].split("**交付文件**")[1].split("\n")[0]
    assert "coffee_sales" not in files
    assert message["ui_actions"][0]["message"] == "确认"


@pytest.mark.zh_ui
@pytest.mark.model_first
def test_the_r5_change_is_applied_by_the_focused_call(chat_env):
    main, calls = chat_env, []
    _run_drafter(main, REAL_REQUEST, [DRAFTED], calls)
    change = "R5 做趋势预测模型时，调整为使用线性回归和随机森林两种方法，然后后续相关任务和输出包含这两个模型的结果和分析。"
    general = _run_drafter(main, change, [DRAFTED_RF], calls)
    assert general == [] and "CURRENT DRAFT" in calls[-1]["messages"][1]["content"]
    content = _last_assistant(main)["content"]
    checklist = content.split("需求清单")[1].split("本次修改")[0]
    assert "随机森林" in checklist and "补充要求" not in content and "**R11**" not in checklist
    changes = content.split("本次修改")[1]
    assert "修改 R3" in changes and "修改 R9" in changes and "修改 R10" in changes
    assert "新增交付文件：model_comparison.csv" in changes and "coffee_sales" not in changes


@pytest.mark.model_first
def test_a_question_is_answered_and_the_draft_kept(chat_env):
    main, calls = chat_env, []
    _run_drafter(main, REAL_REQUEST, [DRAFTED], calls)
    _run_drafter(main, "随机森林要固定随机种子吗", [{"action": "reply", "reply": "建议固定 random_state=42，要我加进 R3 吗？"}], calls)
    content = _last_assistant(main)["content"]
    assert content.startswith("建议固定 random_state=42") and "**R3** 趋势预测：用 t 对月销售额做线性回归" in content


@pytest.mark.zh_ui
@pytest.mark.model_first
def test_an_unusable_drafting_answer_falls_back_to_the_general_turn(chat_env):
    main, calls = chat_env, []
    general = _run_drafter(main, REAL_REQUEST, ["请问您是否授权创建正式 Project？"], calls,
                           general=[{"content": "", "tool_calls": [_call(FIRST_DRAFT)]}, {"content": "请确认。"}])
    assert len(general) >= 1 and "**项目名称**：咖啡连锁店销售分析与下月预测2" in _last_assistant(main)["content"]


def test_drafter_reply_parsing():
    assert qp.parse_drafter_reply('```json\n{"action":"propose","objective":"x","requirements":["输出 a.csv"]}\n```')["requirements"] == ["输出 a.csv"]
    assert qp.parse_drafter_reply('{"action":"propose","objective":"","requirements":["a"]}') is None
    assert qp.parse_drafter_reply('{"action":"reply","reply":""}') is None
    assert qp.parse_drafter_reply("不是 JSON") is None



def test_project_text_is_english_by_default(monkeypatch):
    monkeypatch.delenv("LOCAL_AGENT_PROJECT_TEXT_LANGUAGE", raising=False)
    system = qp.drafter_messages("帮我启动一个新项目：咖啡")[0]["content"]
    assert "write name, objective, requirements and reply in English" in system and "社区" in system
    assert "Write task names and descriptions in English." in qp.planning_instruction({"objective": "x", "lang": "zh"})
    monkeypatch.setenv("LOCAL_AGENT_PROJECT_TEXT_LANGUAGE", "user")
    assert "in English" not in qp.drafter_messages("x")[0]["content"]
    assert "in English" not in qp.planning_instruction({"objective": "x", "lang": "zh"})


@pytest.mark.zh_ui
@pytest.mark.model_first
def test_a_change_request_must_come_back_as_a_draft(chat_env):
    """Real run on 2.22.2.2: the model answered a change with 'I will revise the draft …' and
    changed nothing. A request (not a question) now gets a schema with action=propose only, and
    a reply is not accepted."""
    main, calls = chat_env, []
    _run_drafter(main, REAL_REQUEST, [DRAFTED], calls)
    change = "做趋势预测模型时，调整为使用线性回归和随机森林两种方法，然后后续相关任务和输出包含这两个模型的结果和分析。"
    _run_drafter(main, change, [DRAFTED_RF], calls)
    body = calls[-1]
    schema = body["response_format"]["json_schema"]["schema"]
    assert schema["properties"]["action"]["enum"] == ["propose"] and "reply" not in schema["properties"]
    assert "MODE: this message is a request, not a question" in body["messages"][1]["content"]
    assert "随机森林" in _last_assistant(main)["content"].split("需求清单")[1]
    # The same reply that the real model gave is refused for a request …
    assert qp.parse_drafter_reply('{"action":"reply","reply":"I will revise the draft to include both models."}', allow_reply=False) is None
    # … and still allowed for a question.
    assert qp.parse_drafter_reply('{"action":"reply","reply":"Yes, fix random_state=42."}', allow_reply=True)["action"] == "reply"
