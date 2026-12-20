"""End-to-end project runs with a scripted model (V2.16.0.2 stabilisation).

Everything except the model is real: the chat turn, the confirmation card, the
Main Agent tool loop, the Task Plan, requirement coverage, the background
worker, Specialist tool execution (python_run, excel_report_from_csv write real
files), system deliverable checks, independent QA, notices and Playbooks.

The scripted model reproduces the failure patterns seen in real test runs with
qwen3.5:4b: a plan that forgets a requirement and a dependency, a workbook with
a blank sheet, QA that says "pass" while marking a requirement failed, Thinking
that uses its whole output budget, a project that runs too long, a backend
restart in the middle of a task, and a stuck task repaired by the Main Agent.
"""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from unittest.mock import patch

import pytest

from backend import database

REQUEST = (
    "帮我启动一个新项目：销售数据处理。目标是："
    "1. 生成 200 行模拟销售数据 raw_sales.csv，字段 id、region、amount，其中 5 行完全重复 "
    "2. 去重后输出 sales_clean.csv "
    "3. 用 excel_report_from_csv 生成 sales_report.xlsx，含按地区汇总 "
    "4. 写 README.md 说明 sales_report.xlsx 的内容"
)

GEN_CODE = """
import csv, random
random.seed(1)
rows = [[i, random.choice(['North','South','East','West']), round(random.uniform(10, 500), 2)] for i in range(1, 196)]
rows += rows[:5]
with open('raw_sales.csv', 'w', newline='', encoding='utf-8') as f:
    w = csv.writer(f); w.writerow(['id', 'region', 'amount']); w.writerows(rows)
print(len(rows))
"""
CLEAN_CODE = """
import csv
with open('raw_sales.csv', encoding='utf-8') as f:
    rows = list(csv.reader(f))
header, seen, out = rows[0], set(), []
for row in rows[1:]:
    if tuple(row) not in seen:
        seen.add(tuple(row)); out.append(row)
with open('sales_clean.csv', 'w', newline='', encoding='utf-8') as f:
    w = csv.writer(f); w.writerow(header); w.writerows(out)
print(len(out))
"""
README_CODE = """
open('README.md', 'w', encoding='utf-8').write('# 销售报表\\n\\nsales_report.xlsx 包含明细表和按地区汇总表，数据来自 sales_clean.csv（195 行）。\\n')
print('ok')
"""
BLANK_SHEET_CODE = """
from openpyxl import Workbook
wb = Workbook(); wb.active.title = 'Sheet'; wb.create_sheet('按地区汇总').append(['region', 'amount'])
wb.save('sales_report.xlsx')
print('saved')
"""


def _call(name: str, arguments: dict, call_id: str = "c1") -> dict:
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": arguments}}


def _plan_call() -> dict:
    """The plan a 4B model typically writes: R4 not mapped, README dependencies missing."""
    tasks = [
        {"task_key": "gen", "name": "生成模拟数据", "description": "用 python_run 生成数据", "deliverables": ["raw_sales.csv"],
         "assigned_agent": "data_analyst", "requirements": ["R1"]},
        {"task_key": "clean", "name": "清洗去重", "description": "读取 raw_sales.csv 去重", "deliverables": ["sales_clean.csv"],
         "assigned_agent": "data_analyst", "requirements": ["R2"]},
        {"task_key": "excel", "name": "生成 Excel 报表", "description": "从 sales_clean.csv 生成报表", "deliverables": ["sales_report.xlsx"],
         "assigned_agent": "excel_specialist", "requirements": "R3"},
        {"task_key": "readme", "name": "编写 README", "description": "说明 sales_report.xlsx 和 sales_clean.csv", "deliverables": ["README.md"],
         "assigned_agent": "data_analyst"},
    ]
    # V2.21.0.0: every Task carries a specification. README lists no inputs, so the
    # file-name inference (README mentions sales_report.xlsx) still has work to do.
    specs = {
        "gen": ("生成 200 行模拟销售数据", [], ["用 python_run 生成 200 行 id, region, amount 数据并写入 raw_sales.csv", "在其中加入 5 行完全重复的记录用于后续去重测试"],
                [{"file": "raw_sales.csv", "must_contain": "id, region, amount 三列，200 行"}]),
        "clean": ("去掉重复行", [{"file": "raw_sales.csv", "source": "gen"}], ["读取 raw_sales.csv，用 pandas drop_duplicates 去掉完全重复的行", "把结果写入 sales_clean.csv 并打印剩余行数"],
                  [{"file": "sales_clean.csv", "must_contain": "去重后的 id, region, amount 三列"}]),
        "excel": ("生成 Excel 报表", [{"file": "sales_clean.csv", "source": "clean"}], ["读取 sales_clean.csv，用 openpyxl 写入明细工作表", "按 region 汇总 amount，写入按地区汇总工作表"],
                  [{"file": "sales_report.xlsx", "must_contain": "明细表和按地区汇总表两个工作表"}]),
        "readme": ("说明交付物", [], ["说明 sales_report.xlsx 每个工作表的内容和来源", "说明 sales_clean.csv 的行数和列，写入 README.md"],
                   [{"file": "README.md", "must_contain": "两个交付物的说明和数据行数"}]),
    }
    # V2.22.0.0: data Tasks carry structured checks the system runs; prose checks become review points.
    planned_checks = {
        "gen": [{"type": "row_count", "file": "raw_sales.csv", "equals": 200}],
        "clean": [{"type": "row_count", "file": "sales_clean.csv", "equals": 195}],
        "excel": [{"type": "row_count", "file": "sales_report.xlsx", "min": 1}],
    }
    for task in tasks:
        goal, inputs, method, outputs = specs[task["task_key"]]
        task.update(goal=goal, inputs=inputs, method=method, outputs=outputs,
                    checks=[f"{outputs[0]['file']} exists and matches its description", *planned_checks.get(task["task_key"], [])])
    dependencies = [{"task_key": "clean", "depends_on": "gen"}, {"task_key": "excel", "depends_on": "clean"}]
    return {"content": "", "tool_calls": [_call("create_project_task_plan", {"tasks": tasks, "dependencies": dependencies})]}


class Model:
    """Routes each request to the scripted Main Agent, Specialist or QA behaviour."""

    def __init__(self) -> None:
        self.main_replies: list[dict] = []
        self.main_bodies: list[dict] = []
        self.native_bodies: list[dict] = []
        self.specialist_scripts: dict[str, list] = {}
        self.qa_scripts: list[dict] = []
        self.thinking_blackout = 0  # Thinking calls that return nothing (budget exhausted)
        self.attempts: dict[str, int] = {}

    async def main_stream(self, _client, body, on_delta=None):
        self.main_bodies.append(body)
        if not self.main_replies:
            raise AssertionError("unexpected Main Agent model call")
        message = self.main_replies.pop(0)
        return {"choices": [{"message": {"role": "assistant", **message}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1}}

    async def native(self, _client, _url, body, num_ctx):
        self.native_bodies.append(body)
        if body.get("think") and self.thinking_blackout:
            self.thinking_blackout -= 1
            return {"choices": [{"message": {"role": "assistant", "content": ""}, "finish_reason": "length"}]}
        instruction = next(m["content"] for m in body["messages"] if m["role"] == "user")
        tool_results = [m for m in body["messages"] if m["role"] == "tool"]
        if "independent QA Agent" in instruction:
            return {"choices": [{"message": self._qa(body, tool_results)}]}
        # The Task's own name comes first; the SCOPE note further down names the other Tasks.
        found = [(instruction.index(name), name) for name in self.specialist_scripts if name in instruction]
        task = min(found)[1] if found else None
        if task is None:
            raise AssertionError(f"no script for Specialist instruction: {instruction[:200]}")
        script = self.specialist_scripts[task]
        if not tool_results:
            # A first round = a new attempt: use the next scripted attempt (the last one repeats).
            attempt = self.attempts.get(task, 0)
            self.attempts[task] = attempt + 1
            step = script[min(attempt, len(script) - 1)]
            return {"choices": [{"message": {"role": "assistant", "content": "", "tool_calls": [_call(step["tool"], step["args"])]}}]}
        return {"choices": [{"message": {"role": "assistant", "content": f"{task} 已完成"}}]}

    def _qa(self, body, tool_results):
        if not tool_results:
            names = [tool["function"]["name"] for tool in body.get("tools") or []]
            tool = next(name for name in ("workspace_list", "workspace_list_files", "list_files") if name in names) if any(
                name in names for name in ("workspace_list", "workspace_list_files", "list_files")) else names[0]
            calls = [_call(tool, {"directory": "."} if tool == "workspace_list" else {})]
            # V2.21.1.0: a pass needs every deliverable opened (tables measured by the
            # system count), so the scripted QA reads the text files it is given.
            instruction = next(m["content"] for m in body["messages"] if m["role"] == "user")
            match = re.search(r'"files_to_check": (\[[^\]]*\])', instruction)
            for index, name in enumerate(json.loads(match.group(1)) if match else []):
                if not name.endswith((".csv", ".xlsx")) and "workspace_read" in names:
                    calls.append(_call("workspace_read", {"path": name}, f"r{index}"))
            return {"role": "assistant", "content": "", "tool_calls": calls}
        verdict = self.qa_scripts.pop(0) if self.qa_scripts else {
            "decision": "pass", "summary": "全部满足", "requirement_results": [], "findings": [], "evidence": ["checked"]}
        return {"role": "assistant", "content": json.dumps(verdict, ensure_ascii=False)}


def _specialist(code: str) -> list[dict]:
    return [{"tool": "python_run", "args": {"code": code}}]


def _standard_scripts() -> dict[str, list]:
    return {
        "生成模拟数据": _specialist(GEN_CODE),
        "清洗去重": _specialist(CLEAN_CODE),
        "生成 Excel 报表": [{"tool": "excel_report_from_csv", "args": {
            "csv": "sales_clean.csv", "filename": "sales_report.xlsx", "money_columns": ["amount"],
            "summaries": [{"name": "按地区汇总", "group_by": "region", "metrics": [{"column": "amount", "agg": "sum"}]}]}}],
        "编写 README": _specialist(README_CODE),
    }


@pytest.fixture()
def env(tmp_path, monkeypatch):
    from backend import main
    from backend.orchestration import project_orchestrator as orch
    from backend.agents import agent_runtime as rt

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "e2e.db")
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setenv("OLLAMA_MODEL", "qwen3.5:4b")
    monkeypatch.setattr(main, "SPECIALIST_AGENTS_FILE", tmp_path / "ws" / ".agent_state" / "specialist_agents.json")
    database.initialize_database()
    main._write_chats([{"id": "c1", "title": "t", "category": "Work", "project_id": None, "project_name": None,
                        "created_at": main._now(), "updated_at": main._now(), "messages": []}])
    model = Model()

    async def runtime_ok(*_a, **_k):
        return {"status": "applied", "num_ctx": 8192, "actual_num_ctx": 8192}

    scheduled: list[str] = []
    recoveries: list[dict] = []
    patches = [
        patch.object(main, "_stream_ollama_chat_completion", model.main_stream),
        patch.object(main, "_ensure_ollama_model_runtime", runtime_ok),
        patch.object(main, "_unload_ollama_model_runtime", runtime_ok),
        patch.object(main, "_verify_post_inference_runtime_context", runtime_ok),
        patch.object(rt, "ollama_native_chat", model.native),
        patch.object(orch, "_schedule_execution_worker", lambda pid: scheduled.append(pid) or True),
        patch.object(orch, "_recovery_handler", lambda **kwargs: recoveries.append(kwargs) or asyncio.sleep(0)),
    ]
    for item in patches:
        item.start()
    yield {"main": main, "orch": orch, "model": model, "scheduled": scheduled, "recoveries": recoveries, "tmp": tmp_path}
    for item in patches:
        item.stop()


def _send(env, text, chat_id="c1"):
    main = env["main"]
    return asyncio.run(main._send_message_impl(chat_id, main.SendMessage(content=text)))


def _run_worker(env, project_id):
    asyncio.run(env["orch"]._run_execution_worker(project_id))


def _project(chat_id="c1"):
    from backend import main
    chat = next(item for item in main._read_chats() if item["id"] == chat_id)
    return chat["project_id"]


def _last_reply(env, chat_id="c1"):
    chat = next(item for item in env["main"]._read_chats() if item["id"] == chat_id)
    return [m for m in chat["messages"] if m["role"] == "assistant"][-1]["content"]


def _tasks(project_id):
    with database.connect() as conn:
        return {row["name"]: dict(row) for row in conn.execute("SELECT * FROM sys_tasks WHERE project_id=? AND status!='cancelled'", (project_id,))}


def _notices(project_id):
    with database.connect() as conn:
        rows = conn.execute(
            "SELECT content,metadata_json FROM sys_chat_messages WHERE json_extract(metadata_json,'$.project_id')=? ORDER BY sequence",
            (project_id,),
        ).fetchall()
    return [(row["content"], json.loads(row["metadata_json"])) for row in rows]


def _start_project(env):
    """Card → confirm → Main Agent plans → execution queued."""
    _send(env, REQUEST)
    card = [m for m in env["main"]._read_chats()[0]["messages"] if m["role"] == "assistant"][-1]["content"]
    assert "**R4** 写 README.md 说明 sales_report.xlsx 的内容" in card
    env["model"].main_replies = [_plan_call(), {"content": "", "tool_calls": [_call("start_or_resume_project_execution", {}, "c2")]},
                                 {"content": "已开始执行。"}]
    _send(env, "确认")
    project_id = _project()
    assert env["scheduled"] == [project_id]
    return project_id


@pytest.mark.zh_ui
def test_full_project_runs_to_completion_and_playbook_replays_it(env):
    model = env["model"]
    model.specialist_scripts = _standard_scripts()
    project_id = _start_project(env)

    # Planning ran with Thinking and the model-card sampling + fixed seed.
    planning = env["model"].main_bodies[0]
    assert planning["think"] is True and planning["options"]["seed"] == 42 and planning["options"]["temperature"] == 0.6
    planning_text = [m for m in planning["messages"] if m["role"] == "user"][-1]["content"]
    assert "R4. 写 README.md 说明 sales_report.xlsx 的内容" in planning_text

    # Coverage: R4 was attached to the README task with its verbatim text,
    # and the README task now waits for the tasks producing the files it names.
    tasks = _tasks(project_id)
    assert "【必须满足的需求（用户确认的原文）】" in tasks["编写 README"]["description"]
    assert "R4. 写 README.md 说明 sales_report.xlsx 的内容" in tasks["编写 README"]["description"]
    assert "R1. 生成 200 行模拟销售数据" in tasks["生成模拟数据"]["description"]
    with database.connect() as conn:
        waits = {row[0] for row in conn.execute(
            "SELECT dep.name FROM sys_task_dependencies d JOIN sys_tasks t ON t.id=d.task_id JOIN sys_tasks dep ON dep.id=d.depends_on_task_id "
            "WHERE t.name='编写 README' AND t.project_id=?", (project_id,))}
    assert waits == {"生成 Excel 报表", "清洗去重"}

    _run_worker(env, project_id)

    tasks = _tasks(project_id)
    assert {task["status"] for task in tasks.values()} == {"completed"}
    assert {task["qa_status"] for task in tasks.values()} == {"passed"}
    artifacts = env["tmp"] / "ws" / "workspaces" / project_id / "artifacts"
    assert (artifacts / "sales_report.xlsx").is_file() and (artifacts / "README.md").is_file()
    # Specialists: Thinking on the first round only, sampling + seed on every call.
    specialist = [b for b in model.native_bodies if "independent QA Agent" not in next(m["content"] for m in b["messages"] if m["role"] == "user")]
    assert [b["think"] for b in specialist[:2]] == [True, False]
    assert all(b["options"]["seed"] == 42 for b in model.native_bodies)
    # QA received the requirement checklist and the system's own measurements.
    qa_bodies = [b for b in model.native_bodies if "independent QA Agent" in next(m["content"] for m in b["messages"] if m["role"] == "user")]
    readme_qa = next(m["content"] for m in qa_bodies[-1]["messages"] if m["role"] == "user")
    assert '"code": "R4"' in readme_qa and "system_checks" in readme_qa

    content, metadata = [item for item in _notices(project_id) if item[1].get("notice_kind") == "completed"][-1]
    assert "已完成" in content and metadata["ui_actions"][0]["type"] == "project.save_playbook"

    # Save as Playbook from the chat (deterministic, no model call).
    _send(env, "保存为 Playbook")
    reply = [m for m in env["main"]._read_chats()[0]["messages"] if m["role"] == "assistant"][-1]["content"]
    assert "已保存 Playbook「销售数据处理」：4 个任务" in reply

    # Second run of the same goal in a new chat: the card offers the Playbook and
    # confirming it plans and starts WITHOUT any Main Agent model call.
    main = env["main"]
    chats = main._read_chats()
    chats.append({"id": "c2", "title": "t2", "category": "Work", "project_id": None, "project_name": None,
                  "created_at": main._now(), "updated_at": main._now(), "messages": []})
    main._write_chats(chats)
    _send(env, REQUEST, "c2")
    card = _last_reply(env, "c2")
    assert "找到相似的 Playbook「销售数据处理」" in card
    model.main_replies = []  # any Main Agent call now fails the test
    model.specialist_scripts = _standard_scripts()
    _send(env, "确认", "c2")
    second = _project("c2")
    reply = _last_reply(env, "c2")
    assert "已按 Playbook「销售数据处理」建立任务" in reply
    second_tasks = _tasks(second)
    assert set(second_tasks) == set(tasks)
    assert "R4. 写 README.md" in second_tasks["编写 README"]["description"]
    before = len(model.native_bodies)
    _run_worker(env, second)
    assert {task["status"] for task in _tasks(second).values()} == {"completed"}
    first_gen_call = next(b for b in model.native_bodies[before:] if "生成模拟数据" in next(m["content"] for m in b["messages"] if m["role"] == "user"))
    gen_instruction = next(m["content"] for m in first_gen_call["messages"] if m["role"] == "user")
    assert "PROVEN METHOD" in gen_instruction and "random.seed(1)" in gen_instruction
    with database.connect() as conn:
        playbook = conn.execute("SELECT use_count,success_count FROM sys_playbooks WHERE status='active'").fetchone()
    assert (playbook["use_count"], playbook["success_count"]) == (1, 2)


def test_bad_deliverables_and_inconsistent_qa_are_caught_and_retried(env):
    model = env["model"]
    scripts = _standard_scripts()
    good_excel = scripts["生成 Excel 报表"][0]
    # Attempt 1 writes a workbook with a blank default sheet; attempt 2 uses the tool.
    scripts["生成 Excel 报表"] = [{"tool": "python_run", "args": {"code": BLANK_SHEET_CODE}}, good_excel]
    model.specialist_scripts = scripts
    # QA for the first three tasks passes; for the README it says "pass" but marks R4 failed, then passes.
    passing = {"decision": "pass", "summary": "ok", "requirement_results": [], "findings": [], "evidence": ["x"]}
    model.qa_scripts = [passing, passing, passing,
                        {"decision": "pass", "summary": "看起来不错", "evidence": ["x"],
                         "requirement_results": [{"code": "R4", "result": "fail", "note": "README 没有说明汇总表"}]},
                        passing]
    project_id = _start_project(env)
    _run_worker(env, project_id)
    tasks = _tasks(project_id)
    assert {task["status"] for task in tasks.values()} == {"completed"}
    with database.connect() as conn:
        excel_errors = [row[0] for row in conn.execute(
            "SELECT e.error_message FROM sys_task_executions e JOIN sys_tasks t ON t.id=e.task_id WHERE t.name='生成 Excel 报表' "
            "AND t.project_id=? ORDER BY e.attempt_number", (project_id,))]
        reviews = [row[0] for row in conn.execute(
            "SELECT q.status FROM sys_task_quality_reviews q JOIN sys_tasks t ON t.id=q.task_id WHERE t.name='编写 README' "
            "AND t.project_id=? ORDER BY q.rowid", (project_id,))]
    assert "交付物检查未通过" in excel_errors[0] and "is blank" in excel_errors[0] and excel_errors[1] == ""
    assert reviews == ["failed", "passed"]


def test_thinking_that_exhausts_its_budget_is_retried_without_thinking(env):
    model = env["model"]
    model.specialist_scripts = _standard_scripts()
    project_id = _start_project(env)
    model.thinking_blackout = 1  # the first Specialist call (Thinking on) returns nothing
    _run_worker(env, project_id)
    assert {task["status"] for task in _tasks(project_id).values()} == {"completed"}
    first, second = model.native_bodies[0], model.native_bodies[1]
    assert first["think"] is True and first["num_predict"] == 6144
    assert second["think"] is False and len(second["messages"]) == len(first["messages"])


@pytest.mark.zh_ui
def test_time_budget_pauses_with_a_notice_and_resume_finishes(env, monkeypatch):
    model = env["model"]
    model.specialist_scripts = _standard_scripts()
    project_id = _start_project(env)
    monkeypatch.setattr(env["orch"], "_project_time_budget_seconds", lambda: -1)
    _run_worker(env, project_id)
    notice = [item for item in _notices(project_id) if item[1].get("notice_kind") == "time_budget"]
    assert notice and "总时长上限" in notice[0][0] and notice[0][1]["ui_actions"][0]["type"] == "project.resume"
    assert env["recoveries"] == []  # a time cap is not something the Main Agent should "fix"
    monkeypatch.setattr(env["orch"], "_project_time_budget_seconds", lambda: 10800)
    asyncio.run(env["orch"].start_or_resume_project_workflow(project_id, {"conversation_id": "c1", "request_summary": "继续"}))
    _run_worker(env, project_id)
    assert {task["status"] for task in _tasks(project_id).values()} == {"completed"}


def test_restart_in_the_middle_of_a_task_resumes_and_finishes(env):
    model = env["model"]
    model.specialist_scripts = _standard_scripts()
    project_id = _start_project(env)
    # Simulate a backend killed while "清洗去重" was running.
    with database.connect() as conn:
        task_id = conn.execute("SELECT id FROM sys_tasks WHERE name='生成模拟数据' AND project_id=?", (project_id,)).fetchone()[0]
    asyncio.run(env["orch"].execute_project_task(task_id))
    with database.connect() as conn:
        conn.execute("UPDATE sys_tasks SET status='in_progress' WHERE id=?", (task_id,))
        conn.execute("UPDATE sys_task_execution_jobs SET status='running' WHERE task_id=?", (task_id,))
        conn.execute("UPDATE sys_task_executions SET execution_status='running' WHERE task_id=?", (task_id,))
    env["orch"].recover_interrupted_executions()
    _run_worker(env, project_id)
    assert {task["status"] for task in _tasks(project_id).values()} == {"completed"}


def test_stuck_task_goes_to_main_agent_with_requirements_and_repair_finishes(env):
    model = env["model"]
    scripts = _standard_scripts()
    # The Excel Specialist keeps calling a read tool and never writes the file.
    loop = [{"tool": "python_run", "args": {"code": "print('thinking about it')"}}]
    scripts["生成 Excel 报表"] = loop
    model.specialist_scripts = scripts
    project_id = _start_project(env)
    _run_worker(env, project_id)
    assert env["recoveries"], "the worker must hand the stuck task to the Main Agent"
    recovery = env["recoveries"][-1]
    text = env["main"]._recovery_instruction(project_id, recovery["kind"], recovery["reason"], recovery["details"], 1)
    assert "用户确认的需求清单" in text and "R3. 用 excel_report_from_csv 生成 sales_report.xlsx" in text
    # The Main Agent rewrites the task (shorter description, block must survive) and resumes.
    excel_id = _tasks(project_id)["生成 Excel 报表"]["id"]
    scripts["生成 Excel 报表"] = _standard_scripts()["生成 Excel 报表"]
    env["main"]._execute_management_tool("update_project_task", {
        "task_id": excel_id, "status": "not_started", "description": "只调用 excel_report_from_csv 工具，不要写 Python。"})
    description = _tasks(project_id)["生成 Excel 报表"]["description"]
    assert description.startswith("只调用 excel_report_from_csv") and "R3. 用 excel_report_from_csv" in description
    asyncio.run(env["orch"].start_or_resume_project_workflow(project_id, {"conversation_id": "c1", "request_summary": "继续"}))
    _run_worker(env, project_id)
    assert {task["status"] for task in _tasks(project_id).values()} == {"completed"}


@pytest.mark.zh_ui
def test_save_playbook_button_answers_in_chat_and_disappears(env):
    from backend.services import playbooks
    env["model"].specialist_scripts = _standard_scripts()
    project_id = _start_project(env)
    _run_worker(env, project_id)
    result = playbooks.save_project_playbook(project_id)
    assert result["playbook"]["task_count"] == 4 and "✅ 已保存 Playbook「销售数据处理」" in result["message"]
    notices = _notices(project_id)
    completed = [meta for _, meta in notices if meta.get("notice_kind") == "completed"][-1]
    assert all(action["type"] != "project.save_playbook" for action in completed.get("ui_actions") or [])
    assert notices[-1][1]["notice_kind"] == "playbook_saved" and "✅ 已保存" in notices[-1][0]
    assert "✅ 已保存 Playbook" in _last_reply(env)  # what the chat page shows after its refresh
    again = playbooks.save_project_playbook(project_id)
    assert again["playbook"]["already_saved"] is True and "之前已经保存为" in again["message"]
    with database.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM sys_playbooks WHERE status='active'").fetchone()[0] == 1
