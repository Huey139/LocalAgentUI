"""V2.19.2.1: fix the saved script instead of rewriting it; keep Specialists in scope."""
from __future__ import annotations

import json

import pytest

from backend import database
from backend.tools import python_tools
from backend.tools.tool_manager import ToolManager

PROJECT = "project-0001"
TASK = "task-eda-0001"

BROKEN = """import csv
rows = [{"date": "2023-01-01", "revenue": "10"}, {"date": "2023-02-01", "revenue": "15"}]
total = 0
for row in rows:
    total += float(row["date"])
with open("summary.txt", "w") as handle:
    handle.write(str(total))
print("wrote summary.txt")
"""


def _run(manager, name, args):
    raw = json.loads(manager.execute(name, args))
    return raw.get("result", raw) if isinstance(raw.get("result"), dict) else raw


def _manager(tmp_path, task_id=TASK):
    manager = ToolManager()
    python_tools.register_python_tools(manager, tmp_path, PROJECT, task_id)
    return manager


def test_a_failed_script_is_saved_and_fixed_with_a_small_edit(tmp_path):
    manager = _manager(tmp_path)
    first = _run(manager, "python_run", {"code": BROKEN})
    assert first["success"] is False
    assert first["error_line"] == 5 and 'total += float(row["date"])' in first["code_near_error"]
    assert "python_patch_run" in first["next_step"]
    saved = python_tools.load_saved_script(tmp_path, PROJECT, TASK)
    assert saved["code"] == BROKEN and "could not convert string to float" in saved["error"]

    fixed = _run(manager, "python_patch_run", {"edits": [{"old": 'float(row["date"])', "new": 'float(row["revenue"])'}]})
    assert fixed["success"] is True and fixed["edits_applied"] == 1
    artifacts = tmp_path / "workspaces" / PROJECT / "artifacts"
    assert (artifacts / "summary.txt").read_text() == "25.0"
    saved = python_tools.load_saved_script(tmp_path, PROJECT, TASK)
    assert 'float(row["revenue"])' in saved["code"] and saved["error"] == ""
    # The saved scripts are not deliverables and stay out of files_written.
    assert ".scripts" not in " ".join(fixed["files_written"])


def test_edits_must_match_the_saved_script_exactly_once():
    code = "a = 1\nb = a + 1\nprint(b)\nprint(b)\n"
    assert python_tools.apply_script_edits(code, [{"old": "b = a + 1", "new": "b = a + 2"}]) == "a = 1\nb = a + 2\nprint(b)\nprint(b)\n"
    # Surrounding whitespace copied by the model is tolerated.
    assert "b = a + 3" in python_tools.apply_script_edits(code, [{"old": "  b = a + 1\n", "new": "b = a + 3"}])
    with pytest.raises(ValueError, match="not in the saved script"):
        python_tools.apply_script_edits(code, [{"old": "c = 3", "new": "c = 4"}])
    with pytest.raises(ValueError, match="occurs 2 times"):
        python_tools.apply_script_edits(code, [{"old": "print(b)", "new": "print(a)"}])
    with pytest.raises(ValueError, match="non-empty list"):
        python_tools.apply_script_edits(code, [])


def test_patch_without_a_saved_script_says_what_to_do(tmp_path):
    result = _run(_manager(tmp_path), "python_patch_run", {"edits": [{"old": "x", "new": "y"}]})
    assert result["success"] is False and "python_run" in result["error"]


def test_each_task_and_qa_keep_their_own_script(tmp_path):
    _run(_manager(tmp_path, "task-a-0001"), "python_run", {"code": "print('a')"})
    _run(_manager(tmp_path, "task-a-0001-qa"), "python_run", {"code": "print('qa check')"})
    _run(_manager(tmp_path, "task-b-0001"), "python_run", {"code": "print('b')"})
    assert python_tools.load_saved_script(tmp_path, PROJECT, "task-a-0001")["code"] == "print('a')"
    assert python_tools.load_saved_script(tmp_path, PROJECT, "task-b-0001")["code"] == "print('b')"


def _seed_project(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "scope.db")
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path / "ws"))
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES(?,?,?,?)", (PROJECT, "Sales", stamp, stamp))
        for index, (task_id, name, files) in enumerate([
            (TASK, "Data Loading and Exploratory Analysis", ["eda_report.pdf"]),
            ("task-model-0001", "Train-Test Split and Linear Regression Modeling", ["regression_results.csv"]),
            ("task-pdf-0001", "PDF Report Generation", ["sales_analysis_report.pdf"]),
        ]):
            conn.execute("INSERT INTO sys_tasks(id,project_id,name,description,status,completion_criteria,deliverables_json,created_at,updated_at) "
                         "VALUES(?,?,?,?,'not_started','x',?,?,?)", (task_id, PROJECT, name, "x", json.dumps(files), f"2026-12-15T09:00:0{index}+00:00", stamp))


def test_scope_note_names_the_other_tasks_and_their_files(tmp_path, monkeypatch):
    from backend.orchestration.project_orchestrator import _task_scope_note
    _seed_project(tmp_path, monkeypatch)
    note = _task_scope_note(PROJECT, TASK)
    assert note.startswith("SCOPE:")
    assert "Train-Test Split and Linear Regression Modeling (regression_results.csv)" in note
    assert "PDF Report Generation (sales_analysis_report.pdf)" in note
    assert "Data Loading and Exploratory Analysis" not in note


def test_retry_instruction_carries_the_saved_script_and_its_error(tmp_path, monkeypatch):
    from backend.orchestration.project_orchestrator import _previous_script_note
    from backend.agents.agent_runtime import _next_attempt_hint
    _seed_project(tmp_path, monkeypatch)
    assert _previous_script_note(PROJECT, TASK) == ""
    assert "one complete python_run script" in _next_attempt_hint(PROJECT, TASK)

    _run(_manager(tmp_path / "ws"), "python_run", {"code": BROKEN})
    note = _previous_script_note(PROJECT, TASK)
    assert note.startswith("PREVIOUS SCRIPT") and "python_patch_run" in note
    assert "could not convert string to float" in note and 'total += float(row["date"])' in note
    assert "python_patch_run" in _next_attempt_hint(PROJECT, TASK)


def test_playbook_records_the_final_script_not_the_edits(tmp_path, monkeypatch):
    from backend.services.playbooks import _fold_script_patches
    _seed_project(tmp_path, monkeypatch)
    manager = _manager(tmp_path / "ws")
    _run(manager, "python_run", {"code": BROKEN})
    _run(manager, "python_patch_run", {"edits": [{"old": 'float(row["date"])', "new": 'float(row["revenue"])'}]})
    calls = [{"tool": "workspace_inspect_csv", "arguments": {"path": "a.csv"}},
             {"tool": "python_patch_run", "arguments": {"edits": [{"old": "x", "new": "y"}]}}]
    with database.connect() as conn:
        folded = _fold_script_patches(conn, TASK, calls)
    assert [call["tool"] for call in folded] == ["workspace_inspect_csv", "python_run"]
    assert 'float(row["revenue"])' in folded[-1]["arguments"]["code"]


def test_pdf_and_notebook_deliverables_are_checked():
    from backend.orchestration.project_orchestrator import _deliverable_file_names
    names = _deliverable_file_names(json.dumps(["eda_report.pdf", "sales_analysis_notebook.ipynb", "chart.png", "model.py"]))
    assert names == ["eda_report.pdf", "sales_analysis_notebook.ipynb", "chart.png", "model.py"]


# --- shared requirements and the user's input files ------------------------------

def test_a_requirement_planned_on_two_work_tasks_stays_only_where_it_fits():
    from backend.services.requirements import _prune_shared_plan_links
    tasks = [
        {"id": "t1", "name": "Data Loading and Exploratory Analysis", "description": "Load the CSV, monthly aggregates, EDA charts",
         "completion_criteria": "eda_report.pdf", "deliverables_json": '["eda_report.pdf"]', "required_capabilities_json": '["data_analysis"]'},
        {"id": "t2", "name": "Train-Test Split and Linear Regression Modeling", "description": "Fit a linear regression on revenue drivers",
         "completion_criteria": "regression results", "deliverables_json": '["regression_results.csv"]', "required_capabilities_json": '["data_analysis"]'},
        {"id": "qa", "name": "QA: Deliverable Verification", "description": "check everything", "completion_criteria": "",
         "deliverables_json": "[]", "required_capabilities_json": '["quality_assurance"]'},
    ]
    by_code = {"R1": {"text": "使用线性回归（Linear Regression）分析影响销售额的因素"}, "R9": {"text": "所有金额保留两位小数"}}
    planned = {"t1": ["R1", "R9"], "t2": ["R1", "R9"], "qa": ["R1"]}
    moved = _prune_shared_plan_links(planned, by_code, tasks)
    assert planned == {"t1": ["R9"], "t2": ["R1", "R9"], "qa": ["R1"]}
    assert moved == ["R1 removed from Data Loading and Exploratory Analysis (it belongs to another Task)"]


def test_requirement_block_wins_only_for_the_tasks_own_part():
    from backend.services.requirements import _requirement_block
    assert "only for the part this Task delivers" in _requirement_block([{"code": "R1", "text": "x"}], False)
    assert "只针对本任务自己负责的部分" in _requirement_block([{"code": "R1", "text": "x"}], True)


def test_files_attached_in_the_project_chat_are_copied_in_and_named(tmp_path, monkeypatch):
    from backend.orchestration import project_orchestrator as orch
    _seed_project(tmp_path, monkeypatch)
    attachments = tmp_path / "ws" / "chat_attachments"
    attachments.mkdir(parents=True)
    (attachments / "Test_Retail_Sales_1200.csv").write_text("order_id,order_date,revenue_nzd\nA1,2025-01-01,10\n")
    (attachments / "notes.exe").write_text("not data")
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_chats(id,title,category,project_id,metadata_json,created_at,updated_at) VALUES('c1','Sales','Chat',?,'{}',?,?)",
                     (PROJECT, stamp, stamp))
        conn.execute("INSERT INTO sys_chat_messages(id,chat_id,sequence,role,content,metadata_json,created_at) VALUES('m1','c1',1,'user','use this file',?,?)",
                     (json.dumps({"context_files": ["chat_attachments/Test_Retail_Sales_1200.csv", "chat_attachments/notes.exe",
                                                    "chat_attachments/../e2e.db"]}), stamp))
    names = orch._sync_project_input_files(PROJECT)
    assert names == ["Test_Retail_Sales_1200.csv"]
    copied = tmp_path / "ws" / "workspaces" / PROJECT / "artifacts" / "Test_Retail_Sales_1200.csv"
    assert copied.read_text().startswith("order_id,order_date")
    note = orch._input_files_note(names)
    assert "Test_Retail_Sales_1200.csv" in note and "Never generate, simulate or invent data" in note
    # Running again keeps one copy and the same answer.
    assert orch._sync_project_input_files(PROJECT) == ["Test_Retail_Sales_1200.csv"]


def test_a_project_without_attachments_gets_no_input_note(tmp_path, monkeypatch):
    from backend.orchestration import project_orchestrator as orch
    _seed_project(tmp_path, monkeypatch)
    assert orch._sync_project_input_files(PROJECT) == []
