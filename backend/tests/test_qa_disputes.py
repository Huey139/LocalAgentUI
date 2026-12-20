"""QA disputes: system facts, a Specialist objection, one Main Agent ruling, then the user."""
from __future__ import annotations

import asyncio
import json

import pytest

from backend import database
from backend.core import language

PROJECT_ID = "dispute-project-0001"
CHAT_ID = "dispute-chat-0001"
CSV = "订单号,地区,数量,金额\n" + "\n".join(
    f"O{i:03d},{region},{qty},{amount}" for i, (region, qty, amount) in enumerate(
        [("华东", 5, "100.00"), ("华南", 7, "300.50"), ("华东", 2, "50.25"), ("华南", 9, "10.00")])) + "\n"
QA_FAIL = json.dumps({"decision": "fail", "summary": "总订单数应为数量之和 23",
                      "findings": ["R1: 总订单数 4 不对，应为 23"], "evidence": ["数量合计 23"]}, ensure_ascii=False)
QA_PASS = json.dumps({"decision": "pass", "summary": "ok", "findings": [], "evidence": ["checked"]})
DISPUTE = "README.md 已生成。\nDISPUTE: R1 is wrong — system_facts: sales.csv has 4 data rows; 23 is the 数量 total, not the order count"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    from backend.orchestration import project_orchestrator as orchestrator

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "dispute.db")
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path / "ws"))
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,objective,status,created_at,updated_at) VALUES(?,?,?,'active',?,?)",
                     (PROJECT_ID, "销售说明", "写 README.md", stamp, stamp))
        conn.execute("INSERT INTO sys_chats(id,title,category,project_id,project_name,metadata_json,created_at,updated_at) VALUES(?,?,?,?,?,'{}',?,?)",
                     (CHAT_ID, "销售说明", "Project", PROJECT_ID, "销售说明", stamp, stamp))
        conn.execute("INSERT INTO sys_project_execution_runs(id,project_id,status,started_at,initiated_by) VALUES('run-1',?,'active',?,'main_agent')", (PROJECT_ID, stamp))
        conn.execute("INSERT INTO sys_workflow_runs(id,project_id,conversation_id,workflow_type,status,current_step,initiated_by,request_summary,state_json,created_at,updated_at) VALUES('wf-1',?,?,'project_execution','active','x','main_agent','go','{}',?,?)",
                     (PROJECT_ID, CHAT_ID, stamp, stamp))
        agent = conn.execute("SELECT id FROM sys_agents WHERE role='developer' LIMIT 1").fetchone()
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,description,status,completion_criteria,deliverables_json,qa_required,created_at,updated_at) VALUES('t1',?,?,?,'not_started','README 写总订单数',?,1,?,?)",
                     (PROJECT_ID, "写 README", "读取 sales.csv 写 README.md，写总订单数", json.dumps(["README.md"]), stamp, stamp))
        conn.execute("INSERT INTO sys_task_assignments(id,task_id,agent_id,assignment_type,assigned_at) VALUES('asg-1','t1',?,'primary',?)", (agent["id"], stamp))

    artifacts = tmp_path / "ws" / "workspaces" / PROJECT_ID / "artifacts"
    artifacts.mkdir(parents=True)
    (artifacts / "sales.csv").write_text(CSV, encoding="utf-8")
    state = {"specialist": [], "qa": [], "calls": [], "contexts": [], "arbiter": [], "arbiter_prompts": []}

    class RuntimeAgent:
        enabled = True
        model = "local-model"

    class Registry:
        def get(self, agent_id):
            return RuntimeAgent()

        def list_agents(self):
            return []

    class Dispatcher:
        async def dispatch(self, **kwargs):
            state["calls"].append(kwargs["agent_id"])
            if kwargs["agent_id"] == "qa_agent":
                state["contexts"].append(("qa", kwargs["task"]))
                return {"success": True, "content": state["qa"].pop(0)}
            state["contexts"].append(("specialist", kwargs["context"]))
            (artifacts / "README.md").write_text("# README\n\n总订单数：4\n总金额：460.75\n", encoding="utf-8")
            return {"success": True, "content": state["specialist"].pop(0) if state["specialist"] else "README.md 已生成"}

    async def arbiter(prompt):
        state["arbiter_prompts"].append(prompt)
        return state["arbiter"].pop(0)

    monkeypatch.setattr(orchestrator, "_require_authorized", lambda _pid: None)
    monkeypatch.setattr(orchestrator, "_agent_registry", lambda: Registry())
    monkeypatch.setattr(orchestrator, "AgentRuntime", lambda *_a, **_k: object())
    monkeypatch.setattr(orchestrator, "AgentDispatcher", lambda *_a, **_k: Dispatcher())
    monkeypatch.setattr(orchestrator, "_call_arbitrator", arbiter)
    # V2.21.1.0: verdicts are checked against QA's tool trace; the scripted QA read README.md.
    monkeypatch.setattr(orchestrator, "load_qa_trace", lambda _conn, _job: [
        {"name": "workspace_read", "arguments": '{"path": "README.md"}', "result": (artifacts / "README.md").read_text(encoding="utf-8"), "success": True}])
    return orchestrator, state


def _messages():
    with database.connect() as conn:
        rows = conn.execute("SELECT content,metadata_json FROM sys_chat_messages WHERE chat_id=? ORDER BY sequence", (CHAT_ID,)).fetchall()
    return [{"content": r["content"], "metadata": json.loads(r["metadata_json"])} for r in rows]


def _kinds():
    return [m["metadata"].get("notice_kind") for m in _messages() if m["metadata"].get("notice_kind")]


def _task():
    with database.connect() as conn:
        return dict(conn.execute("SELECT status,qa_status,retry_count FROM sys_tasks WHERE id='t1'").fetchone())


def _run(orchestrator):
    asyncio.run(orchestrator._run_execution_worker(PROJECT_ID))


def test_data_facts_give_the_numbers_both_sides_need(tmp_path):
    from backend.orchestration.deliverable_checks import data_facts

    path = tmp_path / "sales.csv"
    path.write_text(CSV, encoding="utf-8")
    facts = "\n".join(data_facts([path]))
    assert "sales.csv: 4 data rows (each row is one record" in facts
    assert "column 金额: sum 460.75" in facts and "column 数量: sum 23" in facts
    assert "by 地区, 金额 total: 华东 2 rows / 150.25; 华南 2 rows / 310.50. Highest 金额: 华南 (310.50)" in facts


def test_specialist_and_qa_receive_system_facts_and_the_rework_invites_a_checked_objection(env):
    orchestrator, state = env
    state["qa"] = [QA_FAIL, QA_PASS]
    _run(orchestrator)
    specialist_contexts = [text for kind, text in state["contexts"] if kind == "specialist"]
    qa_prompts = [text for kind, text in state["contexts"] if kind == "qa"]
    assert "sales.csv: 4 data rows" in specialist_contexts[0] and "do not re-compute" in specialist_contexts[0]
    assert "README.md" not in json.loads(specialist_contexts[0].split("\n", 1)[1]).get("system_facts", [""])[0]
    assert "system_facts" in qa_prompts[0] and "sales.csv: 4 data rows" in qa_prompts[0]
    assert "QA can be wrong" in specialist_contexts[1] and "DISPUTE:" in specialist_contexts[1]
    assert _task()["status"] == "completed"


@pytest.mark.zh_ui
def test_main_agent_upholds_the_specialist(env):
    orchestrator, state = env
    state["qa"] = [QA_FAIL, QA_FAIL]
    state["specialist"] = ["README.md 已生成", DISPUTE]
    state["arbiter"] = [json.dumps({"decision": "specialist", "reason": "订单数是行数", "evidence": ["sales.csv: 4 data rows"]}, ensure_ascii=False)]
    _run(orchestrator)
    assert _task() ["status"] == "completed" and _task()["qa_status"] == "passed"
    assert "qa_arbitrated" in _kinds() and _kinds()[-1] == "completed"
    notice = next(m for m in _messages() if m["metadata"].get("notice_kind") == "qa_arbitrated")
    assert "保留 Specialist 的结果" in notice["content"] and "sales.csv: 4 data rows" in notice["content"]
    prompt = json.loads(state["arbiter_prompts"][0])
    assert prompt["specialist_objection"].startswith("R1 is wrong") and prompt["qa_findings"] == ["R1: 总订单数 4 不对，应为 23"]
    assert any("4 data rows" in line for line in prompt["system_facts"]) and "README.md" in prompt["deliverable_excerpts"]


@pytest.mark.zh_ui
def test_main_agent_upholds_qa_and_the_rework_reads_the_ruling(env):
    orchestrator, state = env
    state["qa"] = [QA_FAIL, QA_FAIL, QA_PASS]
    state["specialist"] = ["first", DISPUTE, "fixed"]
    state["arbiter"] = [json.dumps({"decision": "qa", "reason": "需求要求按数量", "evidence": ["R1"]}, ensure_ascii=False)]
    _run(orchestrator)
    third = [text for kind, text in state["contexts"] if kind == "specialist"][2]
    assert "Main Agent 裁决：QA 的意见成立" in third
    assert _task()["status"] == "completed"


@pytest.mark.parametrize("ruling", [
    json.dumps({"decision": "unsure", "reason": "取决于用户的意思", "evidence": []}, ensure_ascii=False),
    json.dumps({"decision": "specialist", "reason": "我觉得对", "evidence": []}, ensure_ascii=False),  # no evidence
    "I think the Specialist is right.",  # no JSON
])
@pytest.mark.zh_ui
def test_without_a_ruling_the_user_decides(env, ruling):
    orchestrator, state = env
    state["qa"] = [QA_FAIL, QA_FAIL, QA_PASS]
    state["specialist"] = ["first", DISPUTE]
    state["arbiter"] = [ruling]
    _run(orchestrator)
    assert _task()["status"] == "under_review" and _task()["qa_status"] == "failed"
    assert _kinds()[-1] == "qa_dispute"
    notice = _messages()[-1]
    assert "需要你决定" in notice["content"] and "R1 is wrong" in notice["content"] and "sales.csv: 4 data rows" in notice["content"]
    choices = [a.get("choice") for a in notice["metadata"]["ui_actions"] if a["type"] == "project.qa_dispute"]
    assert choices == ["accept", "rework"]

    # "Continue execution" meanwhile: nothing re-runs, the buttons stay, a reminder is posted.
    calls = len(state["calls"])
    asyncio.run(orchestrator.resume_project_from_chat(PROJECT_ID))
    assert len(state["calls"]) == calls and _kinds()[-1] == "dispute_waiting"
    assert any(a["type"] == "project.qa_dispute" for m in _messages() for a in m["metadata"].get("ui_actions") or [])


def test_user_accepts(env, monkeypatch):
    orchestrator, state = env
    state["qa"] = [QA_FAIL, QA_FAIL]
    state["specialist"] = ["first", DISPUTE]
    state["arbiter"] = ['{"decision": "unsure", "reason": "?", "evidence": []}']
    _run(orchestrator)

    async def start(project_id, payload):
        return {"success": True, "next_action": "x"}
    monkeypatch.setattr(orchestrator, "start_or_resume_project_workflow", start)
    asyncio.run(orchestrator.decide_qa_dispute(PROJECT_ID, "t1", "accept"))
    assert _task()["status"] == "completed" and _task()["qa_status"] == "passed"
    assert not any(a["type"] == "project.qa_dispute" for m in _messages() for a in m["metadata"].get("ui_actions") or [])
    with pytest.raises(Exception):
        asyncio.run(orchestrator.decide_qa_dispute(PROJECT_ID, "t1", "accept"))


@pytest.mark.zh_ui
def test_user_chooses_rework_and_no_further_objection_is_invited(env, monkeypatch):
    orchestrator, state = env
    state["qa"] = [QA_FAIL, QA_FAIL, QA_PASS]
    state["specialist"] = ["first", DISPUTE, "按 QA 改好了 DISPUTE: still think so"]
    state["arbiter"] = ['{"decision": "unsure", "reason": "?", "evidence": []}']
    _run(orchestrator)

    async def start(project_id, payload):
        with database.connect() as conn:
            conn.execute("UPDATE sys_project_execution_runs SET status='active' WHERE project_id=?", (project_id,))
        return {"success": True, "next_action": "x"}
    monkeypatch.setattr(orchestrator, "start_or_resume_project_workflow", start)
    asyncio.run(orchestrator.decide_qa_dispute(PROJECT_ID, "t1", "rework"))
    assert _task()["status"] == "rework_required" and _task()["retry_count"] == 0
    _run(orchestrator)
    assert _task()["status"] == "completed"
    last = [text for kind, text in state["contexts"] if kind == "specialist"][-1]
    assert "用户决定：按 QA 意见返工" in last and "QA can be wrong" not in last


@pytest.mark.zh_ui
def test_ask_me_mode_skips_the_main_agent(env):
    orchestrator, state = env
    language.update_settings(qa_dispute_mode="ask_me")
    state["qa"] = [QA_FAIL, QA_FAIL]
    state["specialist"] = ["first", DISPUTE]
    _run(orchestrator)
    assert state["arbiter_prompts"] == [] and _kinds()[-1] == "qa_dispute"
    assert "QA 分歧都问我" in _messages()[-1]["content"]


def test_a_second_dispute_after_a_ruling_goes_to_the_user(env):
    orchestrator, state = env
    state["qa"] = [QA_FAIL, QA_FAIL, QA_FAIL]
    state["specialist"] = ["first", DISPUTE, DISPUTE]
    state["arbiter"] = [json.dumps({"decision": "qa", "reason": "x", "evidence": ["R1"]})]
    _run(orchestrator)
    assert len(state["arbiter_prompts"]) == 1
    assert _kinds()[-1] == "qa_dispute" and _task()["status"] == "under_review"


def test_a_fail_that_only_says_it_could_not_verify_is_not_a_defect():
    from backend.orchestration.project_orchestrator import _only_unverified

    assert _only_unverified({"summary": "x", "findings": ["R14: 无法验证 README 中的统计数据", "R13: 统计数据未经过实际验证"]})
    assert not _only_unverified({"summary": "x", "findings": ["R14: 无法验证", "R13: 总金额写错了"]})


def test_dispute_mode_setting_and_id_columns_are_not_groups(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from backend import main
    from backend.orchestration.deliverable_checks import data_facts

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "s.db")
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path / "ws"))
    database.initialize_database()
    client = TestClient(main.app)
    assert client.get("/api/ui-settings").json()["qa_dispute_mode"] == "main_agent"
    assert client.patch("/api/ui-settings", json={"qa_dispute_mode": "ask_me"}).json()["qa_dispute_mode"] == "ask_me"
    assert client.patch("/api/ui-settings", json={"qa_dispute_mode": "random"}).status_code == 400

    path = tmp_path / "s.csv"
    path.write_text(CSV, encoding="utf-8")
    assert not any("by 订单号" in line for line in data_facts([path]))
