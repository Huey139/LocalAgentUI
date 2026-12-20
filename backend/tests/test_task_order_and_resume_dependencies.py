"""Tasks created in the same second keep plan order; resume adds missing file dependencies."""
from __future__ import annotations

import json

from backend import database
from backend.services.requirements import infer_file_dependencies


def _seed(tmp_path, monkeypatch, names_and_files):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "order.db")
    database.initialize_database()
    stamp = "2026-12-14T01:28:33+00:00"  # one plan = one second
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,objective,status,created_at,updated_at) VALUES('p','p','o','active',?,?)", (stamp, stamp))
        # Random-looking ids that sort differently from the plan order.
        for task_id, name, files, description in names_and_files:
            conn.execute(
                "INSERT INTO sys_tasks(id,project_id,name,description,completion_criteria,deliverables_json,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?)", (task_id, "p", name, description, "done", json.dumps(files), stamp, stamp))


PLAN = [("z-gen", "生成数据", ["sales_clean.csv"], "生成并清洗"),
        ("a-excel", "Excel 报表", ["sales_report.xlsx"], "读取 sales_clean.csv"),
        ("m-readme", "README", ["README.md"], "说明 sales_report.xlsx 和 sales_clean.csv")]


def test_same_second_tasks_are_listed_and_dispatched_in_plan_order(tmp_path, monkeypatch):
    _seed(tmp_path, monkeypatch, PLAN)
    from backend.project_api import list_project_tasks
    from backend.orchestration.project_orchestrator import _ready_tasks
    assert [t["name"] for t in list_project_tasks("p")] == ["生成数据", "Excel 报表", "README"]
    with database.connect() as conn:
        assert [t["name"] for t in _ready_tasks(conn, "p")] == ["生成数据", "Excel 报表", "README"]


def test_missing_file_dependencies_are_added_without_cycles(tmp_path, monkeypatch):
    _seed(tmp_path, monkeypatch, PLAN)
    with database.connect() as conn:
        added = infer_file_dependencies(conn, "p")
        again = infer_file_dependencies(conn, "p")
        edges = {(r[0], r[1]) for r in conn.execute("SELECT task_id,depends_on_task_id FROM sys_task_dependencies")}
    assert edges == {("a-excel", "z-gen"), ("m-readme", "z-gen"), ("m-readme", "a-excel")}
    assert len(added) == 3 and again == []


# --- V2.19.2.4: plan order, and the final QA Task last -------------------------

QA_PLAN = [("t1", "Data Loading and Exploratory Analysis", ["eda_report.pdf"], "EDA"),
           ("t2", "Train-Test Split and Linear Regression Modeling", ["regression_results.csv"], "model"),
           ("t3", "PDF Report Generation", ["sales_analysis_report.pdf"], "report"),
           ("qa", "QA: Deliverable Verification", [], "check everything")]


def _qa_seed(tmp_path, monkeypatch):
    _seed(tmp_path, monkeypatch, QA_PLAN)
    with database.connect() as conn:
        conn.execute("UPDATE sys_tasks SET priority='critical', required_capabilities_json='[\"quality_assurance\"]' WHERE id='qa'")
        conn.execute("UPDATE sys_tasks SET priority='medium' WHERE id='t3'")
        conn.execute("INSERT INTO sys_task_dependencies(id,task_id,depends_on_task_id,created_at) VALUES('d1','qa','t1','x')")
        conn.execute("UPDATE sys_tasks SET status='completed' WHERE id='t1'")


def test_a_critical_final_qa_task_waits_for_every_other_task(tmp_path, monkeypatch):
    from backend.orchestration.project_orchestrator import _ready_tasks
    _qa_seed(tmp_path, monkeypatch)
    with database.connect() as conn:
        assert [t["id"] for t in _ready_tasks(conn, "p")] == ["t2", "t3"]
        conn.execute("UPDATE sys_tasks SET status='completed' WHERE id IN ('t2','t3')")
        assert [t["id"] for t in _ready_tasks(conn, "p")] == ["qa"]


def test_final_qa_gets_dependencies_on_every_work_task(tmp_path, monkeypatch):
    from backend.services.requirements import final_qa_dependencies
    _qa_seed(tmp_path, monkeypatch)
    with database.connect() as conn:
        added = final_qa_dependencies(conn, "p")
        again = final_qa_dependencies(conn, "p")
        edges = {(r[0], r[1]) for r in conn.execute("SELECT task_id,depends_on_task_id FROM sys_task_dependencies")}
    assert {("qa", "t1"), ("qa", "t2"), ("qa", "t3")} <= edges
    assert len(added) == 2 and again == []


def test_a_split_task_named_test_is_not_mistaken_for_qa_and_nothing_deadlocks(tmp_path, monkeypatch):
    from backend.orchestration.project_orchestrator import _ready_tasks
    from backend.services.requirements import _is_qa_task
    assert not _is_qa_task({"name": "测试集划分与回归建模"}) and not _is_qa_task({"name": "Train-Test Split"})
    assert _is_qa_task({"name": "QA: Deliverable Verification"}) and _is_qa_task({"name": "验收：交付物检查"})
    _qa_seed(tmp_path, monkeypatch)
    with database.connect() as conn:
        # A (bad) plan where a work Task waits for the QA Task: the QA Task may still run.
        conn.execute("UPDATE sys_tasks SET status='completed' WHERE id='t2'")
        conn.execute("INSERT INTO sys_task_dependencies(id,task_id,depends_on_task_id,created_at) VALUES('d2','t3','qa','x')")
        assert [t["id"] for t in _ready_tasks(conn, "p")] == ["qa"]


def test_tasks_with_declared_inputs_are_not_reordered_by_file_names_in_their_text_v22702(tmp_path, monkeypatch):
    """V2.22.7.2: the cleaning Task's appended requirement named drivers.csv, and it was made to wait for
    the driver analysis. A Task that lists its inputs gets its dependencies from them only."""
    from backend.services.requirements import _requirement_block
    plan = [("t1", "Data cleaning", ["monthly_sales.csv"], "Clean the upload and aggregate by month."),
            ("t2", "Forecast", ["forecast.csv"], "Fit the trend on monthly_sales.csv."),
            ("t3", "Drivers", ["drivers.csv"], "Regress net_sales on the drivers."),
            ("t4", "Legacy report", ["report.pdf"], "Summarise forecast.csv and drivers.csv in a PDF.")]
    _seed(tmp_path, monkeypatch, plan)
    requirement = [{"code": "R1", "text": "Write monthly_sales.csv, forecast.csv and drivers.csv, then a report."}]
    with database.connect() as conn:
        for task_id, inputs in (("t1", ["coffee.csv"]), ("t2", ["monthly_sales.csv"]), ("t3", ["coffee.csv"])):
            description = conn.execute("SELECT description FROM sys_tasks WHERE id=?", (task_id,)).fetchone()[0]
            conn.execute("UPDATE sys_tasks SET spec_json=?, description=? WHERE id=?",
                         (json.dumps({"inputs": [{"file": name} for name in inputs]}),
                          description + _requirement_block(requirement, False), task_id))
        infer_file_dependencies(conn, "p")
        edges = {(r[0], r[1]) for r in conn.execute("SELECT task_id,depends_on_task_id FROM sys_task_dependencies")}
    assert ("t1", "t3") not in edges and ("t1", "t2") not in edges and ("t3", "t1") not in edges
    assert {("t4", "t2"), ("t4", "t3")} <= edges   # a Task without declared inputs still gets them from its text
