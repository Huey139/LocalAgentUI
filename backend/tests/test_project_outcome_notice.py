"""Regression tests: malformed-but-explicit QA verdicts, re-running stuck QA, and
writing the project outcome (with deliverables) back into the bound Chat."""
from __future__ import annotations

import asyncio
import json

import pytest

from backend import database


PROJECT_ID = "notice-project-0001"
CHAT_ID = "notice-chat-0001"

# Real qwen3.5:4b QA reply from a user's run: the verdict is explicit, but a
# bracket inside the evidence array is wrong, so strict JSON parsing fails.
MALFORMED_PASS = """```json
{
  "decision": "pass",
  "summary": "Deliverable sales_report.xlsx successfully inspected.",
  "findings": [{"criterion": "File exists", "status": "pass"}],
  "evidence": [
    {"tool": "excel_inspect_workbook", "result": {"sheets": [{"name": "Sales Report", "sample_rows": [["日期", "地区"], ["2024-11-08", "华东"]}]}}
  ]
}
```"""


def test_malformed_json_with_explicit_pass_is_accepted():
    from backend.orchestration.project_orchestrator import _parse_qa_decision

    result = _parse_qa_decision(MALFORMED_PASS)
    assert result["decision"] == "pass"
    assert result["summary"].startswith("Deliverable sales_report.xlsx")
    assert result["parsed_leniently"] is True


def test_conflicting_or_missing_decision_stays_blocked():
    from backend.orchestration.project_orchestrator import _parse_qa_decision

    assert _parse_qa_decision('{"decision": "pass", oops "decision": "fail"}')["decision"] == "blocked"
    assert _parse_qa_decision("Looks good to me, pass.")["decision"] == "blocked"
    assert _parse_qa_decision("")["decision"] == "blocked"


def test_strict_json_still_parses_normally():
    from backend.orchestration.project_orchestrator import _parse_qa_decision

    result = _parse_qa_decision('{"decision": "fail", "summary": "Missing totals", "findings": ["no total row"], "evidence": []}')
    assert result["decision"] == "fail"
    assert "parsed_leniently" not in result


@pytest.fixture()
def env(tmp_path, monkeypatch):
    from backend.orchestration import project_orchestrator as orchestrator

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "notice.db")
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path / "ws"))
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,objective,status,created_at,updated_at) VALUES(?,?,?,'active',?,?)",
                     (PROJECT_ID, "销售报表分析", "生成销售数据并输出 sales_report.xlsx", stamp, stamp))
        conn.execute("INSERT INTO sys_chats(id,title,category,project_id,project_name,metadata_json,created_at,updated_at) VALUES(?,?,?,?,?,'{}',?,?)",
                     (CHAT_ID, "销售报表", "Project", PROJECT_ID, "销售报表分析", stamp, stamp))
        conn.execute("INSERT INTO sys_chat_messages(id,chat_id,sequence,role,content,metadata_json,created_at) VALUES('m1',?,1,'user','确认开始执行','{}',?)", (CHAT_ID, stamp))
        conn.execute("INSERT INTO sys_project_execution_runs(id,project_id,status,started_at,initiated_by) VALUES('run-1',?,'active',?,'main_agent')", (PROJECT_ID, stamp))
        conn.execute("INSERT INTO sys_workflow_runs(id,project_id,conversation_id,workflow_type,status,current_step,initiated_by,request_summary,state_json,created_at,updated_at) VALUES('wf-1',?,?,'project_execution','active','specialist_dispatch_queued','main_agent','go','{}',?,?)",
                     (PROJECT_ID, CHAT_ID, stamp, stamp))
        agent = conn.execute("SELECT id FROM sys_agents WHERE role='developer' LIMIT 1").fetchone()
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,description,status,completion_criteria,deliverables_json,qa_required,created_at,updated_at) VALUES('t1',?,?,?,'not_started','file exists',?,1,?,?)",
                     (PROJECT_ID, "生成销售数据并计算汇总", "生成 sales_report.xlsx", json.dumps(["sales_report.xlsx"]), stamp, stamp))
        conn.execute("INSERT INTO sys_task_assignments(id,task_id,agent_id,assignment_type,assigned_at) VALUES('asg-1','t1',?,'primary',?)", (agent["id"], stamp))

    art_dir = tmp_path / "ws" / "workspaces" / PROJECT_ID / "artifacts"
    art_dir.mkdir(parents=True)

    class RuntimeAgent:
        enabled = True
        model = "local-model"

    class Registry:
        def get(self, agent_id):
            return RuntimeAgent()

        def list_agents(self):
            return []

    state = {"qa_replies": [MALFORMED_PASS], "calls": []}

    class Dispatcher:
        async def dispatch(self, **kwargs):
            state["calls"].append(kwargs["agent_id"])
            if kwargs["agent_id"] == "qa_agent":
                return {"success": True, "content": state["qa_replies"].pop(0)}
            _real_xlsx(art_dir / "sales_report.xlsx", rows=200)
            (art_dir / "scripts").mkdir(exist_ok=True)
            (art_dir / "scripts" / "generate_report.py").write_text("print('ok')\n", encoding="utf-8")
            (art_dir / ".cache").write_text("hidden", encoding="utf-8")
            return {"success": True, "content": "已生成 sales_report.xlsx，总销售额 51,264.64 元。"}

    monkeypatch.setattr(orchestrator, "_require_authorized", lambda _pid: None)
    monkeypatch.setattr(orchestrator, "_agent_registry", lambda: Registry())
    monkeypatch.setattr(orchestrator, "AgentRuntime", lambda *_a, **_k: object())
    monkeypatch.setattr(orchestrator, "AgentDispatcher", lambda *_a, **_k: Dispatcher())
    return orchestrator, state


def _chat_messages():
    with database.connect() as conn:
        rows = conn.execute("SELECT role,content,metadata_json FROM sys_chat_messages WHERE chat_id=? ORDER BY sequence", (CHAT_ID,)).fetchall()
    return [{"role": r["role"], "content": r["content"], "metadata": json.loads(r["metadata_json"])} for r in rows]


@pytest.mark.zh_ui
def test_completed_project_posts_deliverables_to_chat(env):
    orchestrator, state = env
    asyncio.run(orchestrator._run_execution_worker(PROJECT_ID))

    with database.connect() as conn:
        task = conn.execute("SELECT status,qa_status FROM sys_tasks WHERE id='t1'").fetchone()
        project = conn.execute("SELECT status FROM sys_projects WHERE id=?", (PROJECT_ID,)).fetchone()
    assert (task["status"], task["qa_status"]) == ("completed", "passed")
    assert project["status"] == "completed"

    notices = [m for m in _chat_messages() if m["metadata"].get("notice_kind") == "completed"]
    assert len(notices) == 1
    notice = notices[0]
    assert notice["role"] == "assistant"
    assert "项目「销售报表分析」已完成" in notice["content"]
    assert "sales_report.xlsx" in notice["content"]
    assert "QA 通过" in notice["content"]
    artifact = notice["metadata"]["artifacts"][0]
    assert artifact["artifact_name"] == "sales_report.xlsx"
    assert artifact["download_url"].startswith("/api/artifacts/")

    # Non-registered outputs (code etc.) are listed too; hidden files are not.
    assert "scripts/generate_report.py" in notice["content"]
    assert ".cache" not in notice["content"]
    assert notice["metadata"]["project_folder"].endswith(f"workspaces/{PROJECT_ID}/artifacts")
    assert notice["metadata"]["project_folder"] in notice["content"]
    actions = notice["metadata"]["ui_actions"]
    assert actions[0] == {"type": "project.save_playbook", "project_id": PROJECT_ID, "label": "保存为 Playbook"}
    assert {"type": "project.download_zip", "project_id": PROJECT_ID, "label": "全部下载（ZIP）"} in actions
    folders = [a for a in actions[1:] if a["type"] != "project.download_zip"]
    assert [a["target"] for a in folders] == ["artifacts", "workspace"]
    assert all(a["type"] == "project.open_folder" and a["project_id"] == PROJECT_ID for a in folders)

    # Posting again for the same run is a no-op.
    assert orchestrator._post_project_chat_notice(PROJECT_ID, "completed") is False
    assert len([m for m in _chat_messages() if m["metadata"].get("notice_kind") == "completed"]) == 1


def test_blocked_qa_posts_pause_notice_and_resume_reruns_qa(env):
    orchestrator, state = env
    # QA without a verdict is retried once automatically; two in a row pause the run.
    state["qa_replies"] = ["I could not decide.", "Still undecided.", MALFORMED_PASS]
    asyncio.run(orchestrator._run_execution_worker(PROJECT_ID))

    with database.connect() as conn:
        task = conn.execute("SELECT status,qa_status FROM sys_tasks WHERE id='t1'").fetchone()
        workflow = conn.execute("SELECT status FROM sys_workflow_runs WHERE id='wf-1'").fetchone()
    assert (task["status"], task["qa_status"]) == ("under_review", "pending")
    assert workflow["status"] == "waiting_review"
    assert any(m["metadata"].get("notice_kind") == "qa_blocked" for m in _chat_messages())

    # The Specialist job is found as the QA target (not the QA job sharing its execution id).
    targets = orchestrator._pending_qa_targets(PROJECT_ID)
    assert [t["task_id"] for t in targets] == ["t1"]

    calls_before = list(state["calls"])
    asyncio.run(orchestrator._run_execution_worker(PROJECT_ID))  # run paused -> no-op
    assert state["calls"] == calls_before

    async def resume():
        result = await orchestrator.start_or_resume_project_workflow(PROJECT_ID, {"conversation_id": CHAT_ID})
        worker = orchestrator._execution_workers.get(PROJECT_ID)
        if worker:
            await worker
        return result

    result = asyncio.run(resume())
    assert result["next_action"] == "task_qa_retry_queued"
    # Only QA ran again; the Specialist was not re-dispatched.
    assert state["calls"][len(calls_before):] == ["qa_agent"]
    with database.connect() as conn:
        task = conn.execute("SELECT status,qa_status FROM sys_tasks WHERE id='t1'").fetchone()
    assert (task["status"], task["qa_status"]) == ("completed", "passed")
    assert any(m["metadata"].get("notice_kind") == "completed" for m in _chat_messages())


def test_chat_revision_endpoint(env):
    from backend import main

    revision = asyncio.run(main.chat_revision(CHAT_ID))
    assert revision == {"chat_id": CHAT_ID, "message_count": 1, "last_sequence": 1}


def test_open_folder_endpoint_uses_project_paths_only(env, monkeypatch):
    orchestrator, _ = env
    from fastapi import HTTPException

    monkeypatch.setenv("LOCAL_AGENT_DISABLE_OPEN_FOLDER", "1")
    result = orchestrator.open_project_folder(PROJECT_ID, orchestrator.OpenFolderPayload(target="artifacts"))
    assert result["path"].endswith(f"workspaces/{PROJECT_ID}/artifacts")
    result = orchestrator.open_project_folder(PROJECT_ID, orchestrator.OpenFolderPayload(target="workspace"))
    assert result["path"].endswith(f"workspaces/{PROJECT_ID}")
    # Unknown targets fall back to the deliverables folder rather than any other path.
    result = orchestrator.open_project_folder(PROJECT_ID, orchestrator.OpenFolderPayload(target="../../etc"))
    assert result["path"].endswith(f"workspaces/{PROJECT_ID}/artifacts")
    with pytest.raises(HTTPException):
        orchestrator.open_project_folder("no-such-project", None)


def test_context_reports_paused_qa_and_tells_main_agent_to_resume(env):
    orchestrator, state = env
    state["qa_replies"] = ["no verdict"]
    asyncio.run(orchestrator._run_execution_worker(PROJECT_ID))

    execution = orchestrator.get_project_orchestration_context(PROJECT_ID)["execution_state"]
    assert execution["state"] == "paused"
    assert execution["worker_running"] is False
    assert execution["tasks_waiting_for_qa"] == 1
    assert "start_or_resume_project_execution" in execution["next_step_for_main_agent"]


def test_context_reports_completed(env):
    orchestrator, _ = env
    asyncio.run(orchestrator._run_execution_worker(PROJECT_ID))
    execution = orchestrator.get_project_orchestration_context(PROJECT_ID)["execution_state"]
    assert execution["state"] == "completed"
    assert execution["tasks_completed"] == execution["tasks_total"] == 1


def test_notice_goes_to_most_recently_used_project_chat(env):
    orchestrator, _ = env
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_chats(id,title,category,project_id,project_name,metadata_json,created_at,updated_at) VALUES('newer-chat','新对话','Project',?,?,'{}',?,?)",
                     (PROJECT_ID, "销售报表分析", stamp, stamp))
        conn.execute("INSERT INTO sys_chat_messages(id,chat_id,sequence,role,content,metadata_json,created_at) VALUES('n1','newer-chat',1,'user','等待QA结果','{}',?)", ("9999-01-01T00:00:00+00:00",))
    asyncio.run(orchestrator._run_execution_worker(PROJECT_ID))
    with database.connect() as conn:
        rows = conn.execute("SELECT chat_id FROM sys_chat_messages WHERE json_extract(metadata_json,'$.notice_kind')='completed'").fetchall()
    assert [r["chat_id"] for r in rows] == ["newer-chat"]


@pytest.mark.zh_ui
def test_pause_notice_has_resume_button_and_button_resumes(env):
    orchestrator, state = env
    state["qa_replies"] = ["no verdict", "no verdict again", MALFORMED_PASS]
    asyncio.run(orchestrator._run_execution_worker(PROJECT_ID))
    pause = [m for m in _chat_messages() if m["metadata"].get("notice_kind") == "qa_blocked"][0]
    assert pause["metadata"]["ui_actions"][0] == {"type": "project.resume", "project_id": PROJECT_ID, "label": "继续执行"}

    async def click():
        result = await orchestrator.resume_project_from_chat(PROJECT_ID, orchestrator.ResumeFromChatPayload(conversation_id=CHAT_ID))
        worker = orchestrator._execution_workers.get(PROJECT_ID)
        if worker:
            await worker
        return result

    result = asyncio.run(click())
    assert result["success"] is True
    kinds = [m["metadata"].get("notice_kind") for m in _chat_messages()]
    assert "resumed" in kinds and kinds[-1] == "completed"
    resumed = [m for m in _chat_messages() if m["metadata"].get("notice_kind") == "resumed"][0]
    assert "重新运行 QA" in resumed["content"]

    # Clicking again after completion is a harmless no-op.
    again = asyncio.run(orchestrator.resume_project_from_chat(PROJECT_ID, None))
    assert again.get("already_completed") is True


def test_main_injects_live_execution_state():
    from pathlib import Path
    source = (Path(__file__).resolve().parents[1] / "main.py").read_text(encoding="utf-8")
    assert "LIVE PROJECT EXECUTION STATE" in source and "project_execution_state(" in source


def _real_xlsx(path, rows=3):
    from openpyxl import Workbook
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["region", "amount"])
    for index in range(rows):
        sheet.append([f"r{index}", index + 1])
    workbook.save(path)
