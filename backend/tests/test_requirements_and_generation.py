"""Unit checks for the requirement checklist, generation profiles and QA consistency."""
from __future__ import annotations

import pytest

from backend.core import generation_profiles as gp
from backend.orchestration.project_orchestrator import _parse_qa_decision
from backend.services import requirements as req
from backend.services import quick_project as qp


def test_numbered_request_becomes_one_item_per_point():
    assert req.split_requirements("目标是：1. 生成数据 2. 清洗数据；3、输出报表") == ["生成数据", "清洗数据", "输出报表"]
    assert req.split_requirements("Generate 200 rows. Remove duplicates.\nWrite README.md") == [
        "Generate 200 rows", "Remove duplicates", "Write README.md"]


def test_checklist_edits_delete_change_and_add():
    items = ["生成数据", "清洗数据", "输出报表"]
    assert req.apply_edit(items, "删除 R2") == (["生成数据", "输出报表"], "deleted")
    assert req.apply_edit(items, "R3 改为 输出 sales_report.xlsx")[0][2] == "输出 sales_report.xlsx"
    assert req.apply_edit(items, "change R1 to generate 300 rows")[0][0] == "generate 300 rows"
    assert req.apply_edit(items, "再加一个按月份汇总") == (items + ["再加一个按月份汇总"], "added")
    assert req.apply_edit(items, "删除 R9")[1] == "added"  # out of range is not silently ignored


@pytest.mark.zh_ui
def test_card_shows_checklist_and_edits_keep_it_in_sync():
    chat: dict = {}
    first = qp.handle_turn(chat, "启动一个新项目：报表。目标是 1. 生成 20 条数据 2. 输出 a.xlsx")
    assert "**R1** 生成 20 条数据" in first.message and "**R2** 输出 a.xlsx" in first.message
    second = qp.handle_turn(chat, "删除 R1")
    checklist = second.message.split("需求清单")[1].split("本次修改")[0]
    assert "**R1** 输出 a.xlsx" in second.message and "生成 20 条数据" not in checklist
    assert "删除原 R2：输出 a.xlsx" in second.message or "修改 R1：输出 a.xlsx" in second.message
    assert qp.handle_turn(chat, "确认").draft["requirements"] == ["输出 a.xlsx"]


def test_planning_instruction_lists_the_checklist():
    text = qp.planning_instruction({"objective": "x", "requirements": ["生成 200 行", "输出 a.csv"]})
    assert "R1. 生成 200 行\nR2. 输出 a.csv" in text and "requirements 字段" in text


def test_requirement_block_is_replaceable():
    description = "做法" + req._requirement_block([{"code": "R1", "text": "生成 200 行"}], True)
    assert req.strip_requirement_block(description) == "做法"
    assert req.strip_requirement_block(description + "\n更多") == "做法"


def test_generation_profiles_per_step(monkeypatch):
    monkeypatch.delenv("LOCAL_AGENT_SEED", raising=False)
    body = gp.apply_step({}, "qwen3.5:4b", "specialist_first")
    assert body["think"] is True and body["num_predict"] == 6144
    assert body["options"] == {"temperature": 0.6, "top_p": 0.95, "top_k": 20, "presence_penalty": 0.0, "seed": 42}
    plain = gp.apply_step({}, "qwen3.5:4b", "specialist")
    assert plain["think"] is False and plain["options"]["presence_penalty"] == 1.5 and "num_predict" not in plain
    assert gp.apply_step({}, "llama3.2:3b", "qa_inspect")["options"] == {"seed": 42}  # sampling only for Qwen3
    monkeypatch.setenv("LOCAL_AGENT_THINK_SPECIALIST", "off")
    monkeypatch.setenv("LOCAL_AGENT_SEED", "off")
    body = gp.apply_step({}, "qwen3.5:4b", "specialist_first")
    assert body["think"] is False and "seed" not in body["options"]


def test_qa_pass_that_fails_a_requirement_is_a_fail():
    verdict = _parse_qa_decision('{"decision":"pass","summary":"ok","requirement_results":[{"code":"R2","result":"fail","note":"缺少按月汇总"}],"findings":[],"evidence":[]}')
    assert verdict["decision"] == "fail" and verdict["findings"][0] == "R2: 缺少按月汇总"
    clean = _parse_qa_decision('{"decision":"pass","summary":"ok","requirement_results":[{"code":"R1","result":"pass"}]}')
    assert clean["decision"] == "pass"


def test_card_editor_replaces_the_whole_checklist():
    chat: dict = {}
    first = qp.handle_turn(chat, "启动一个新项目：报表。目标是 1. 生成 20 条数据 2. 输出 a.xlsx")
    edit = next(a for a in qp.card_actions(first.draft) if a["type"] == "quick_project.edit_requirements")
    assert edit["requirements"] == ["生成 20 条数据", "输出 a.xlsx"]
    replaced = qp.handle_turn(chat, "需求清单：\nR1. 生成 50 条数据\nR2. 输出 a.xlsx\nR3. 写 README.md")
    assert replaced.draft["requirements"] == ["生成 50 条数据", "输出 a.xlsx", "写 README.md"]
    assert "**R3** 写 README.md" in replaced.message
    assert qp.handle_turn(chat, "需求清单：\n").draft["requirements"] == ["生成 50 条数据", "输出 a.xlsx", "写 README.md"]


def test_a_new_project_request_replaces_a_pending_card():
    chat: dict = {}
    qp.handle_turn(chat, "启动一个新项目：报表。目标是 1. 生成 20 条数据 2. 输出 a.xlsx")
    second = qp.handle_turn(chat, "帮我启动一个新项目：库存。目标是 1. 统计库存 2. 输出 stock.csv")
    assert second.draft["name"] == "库存" and second.draft["requirements"] == ["统计库存", "输出 stock.csv"]
    # Ordinary follow-ups go to the Main Agent (V2.22.2.0); the marked fallback still edits the card.
    assert qp.handle_turn(chat, "再加一个按仓库汇总").kind == "revise"
    assert qp.fallback_revision(chat, "再加一个按仓库汇总")["requirements"][-1] == "再加一个按仓库汇总"


def test_a_continuation_sentence_stays_with_its_task_block():
    from backend.services import requirements as req

    items = [
        {"code": "R1", "text": "生成 190 条销售记录"},
        {"code": "R2", "text": "脚本里用 assert 检查 200 和 190"},
        {"code": "R3", "text": "任务2（Excel Specialist，依赖任务1）：用 excel_report_from_csv 工具从 sales_clean.csv 生成 sales_report.xlsx"},
        {"code": "R4", "text": "不要写 Python"},
        {"code": "R5", "text": "任务4（Developer，依赖任务2和任务3）：写 README.md"},
        {"code": "R6", "text": "只写文件里实际存在的内容"},
    ]
    assert req.block_owners(items) == {"R4": "R3", "R6": "R5"}
    tasks = [{"name": "Data Analyst: 生成销售数据", "assigned_agent": "data_analyst", "description": "用 Python 脚本生成"},
             {"name": "Excel Specialist: 生成 Excel 报告", "assigned_agent": "excel_specialist"},
             {"name": "Developer: 创建 README.md", "assigned_agent": "developer"}]
    assert req.named_task(items[2]["text"], tasks) == 1 and req.named_task(items[4]["text"], tasks) == 2
    assert req.named_task(items[3]["text"], tasks) is None


def test_playbook_mapping_keeps_no_python_on_the_excel_task(monkeypatch):
    import json as _json

    from backend.services import playbooks

    plan = {"tasks": [
        {"task_key": "a", "name": "Data Analyst: 生成销售数据", "description": "用 Python 脚本生成 sales_clean.csv", "assigned_agent": "data_analyst", "requirements": ["生成 190 条记录 Python"]},
        {"task_key": "b", "name": "Excel Specialist: 生成 Excel 报告", "description": "excel_report_from_csv", "assigned_agent": "excel_specialist"},
    ]}

    class Conn:
        def __enter__(self):
            return self
        def __exit__(self, *_):
            return False
        def execute(self, *_):
            class Cursor:
                def fetchone(self_inner):
                    return {"name": "PB", "plan_json": _json.dumps(plan)}
            return Cursor()

    monkeypatch.setattr(playbooks, "connect", lambda: Conn())
    tasks, _deps, _info = playbooks.plan_payload("pb", [
        {"code": "R1", "text": "用 Python 生成 190 条记录"},
        {"code": "R2", "text": "任务2（Excel Specialist，依赖任务1）：用 excel_report_from_csv 生成 sales_report.xlsx"},
        {"code": "R3", "text": "不要写 Python"},
    ])
    assert tasks[0]["requirements"] == ["R1"] and tasks[1]["requirements"] == ["R2", "R3"]
