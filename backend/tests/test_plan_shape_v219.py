"""V2.19: plan size limit 8, concrete merges, phases, one-task over-merge, more file types."""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from backend import database
from backend.core import language
from backend.orchestration.project_orchestrator import normalize_capabilities


@pytest.fixture()
def plan_db(tmp_path, monkeypatch):
    from backend import project_api
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "plan.db")
    monkeypatch.delenv("LOCAL_AGENT_MAX_PLAN_TASKS", raising=False)
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,status,created_at,updated_at) VALUES('p1','P','planning',?,?)", (stamp, stamp))
    language.update_settings(language="en")
    return project_api


# The plan the Main Agent wrote for the retail regression project (2026-12-15).
REGRESSION_PLAN = [
    {"task_key": "TASK-001", "name": "Data Preprocessing and Exploratory Analysis", "deliverables": ["data_preprocessing_report.pdf"]},
    {"task_key": "TASK-002", "name": "Feature Engineering and Variable Selection", "deliverables": ["feature_engineering_script.py"]},
    {"task_key": "TASK-003", "name": "Multiple Regression Analysis for Revenue Drivers", "deliverables": ["regression_analysis_results.xlsx", "regression_coefficients_report.pdf"]},
    {"task_key": "TASK-004", "name": "November 2026 Revenue Prediction", "deliverables": ["sales_prediction_2026_11.xlsx"]},
    {"task_key": "TASK-005", "name": "Regression Model Code Implementation", "deliverables": ["regression_model_code.py"]},
    {"task_key": "TASK-006", "name": "QA Review and Validation", "deliverables": ["qa_validation_report.pdf"]},
    {"task_key": "TASK-007", "name": "Final Revenue Analysis Report", "deliverables": ["revenue_analysis_report.pdf"]},
]
REGRESSION_DEPS = [{"task_key": "TASK-002", "depends_on": "TASK-001"}, {"task_key": "TASK-003", "depends_on": "TASK-002"},
                   {"task_key": "TASK-004", "depends_on": "TASK-003"}, {"task_key": "TASK-005", "depends_on": "TASK-003"},
                   {"task_key": "TASK-006", "depends_on": "TASK-005"}, {"task_key": "TASK-007", "depends_on": "TASK-006"}]


def test_the_seven_task_regression_plan_is_accepted(plan_db):
    result = plan_db.create_project_task_plan("p1", [dict(item) for item in REGRESSION_PLAN], [dict(edge) for edge in REGRESSION_DEPS])
    assert result["task_count"] == 7


def test_nine_tasks_get_one_concrete_merge(plan_db):
    tasks = [{"task_key": f"t{i}", "name": f"Step {i}", "deliverables": [f"f{i}.csv"]} for i in range(8)]
    tasks.append({"task_key": "qa", "name": "QA final check", "deliverables": []})
    deps = [{"task_key": f"t{i + 1}", "depends_on": f"t{i}"} for i in range(7)]
    with pytest.raises(HTTPException) as error:
        plan_db.create_project_task_plan("p1", tasks, deps)
    detail = error.value.detail
    assert "remove only 1" in detail and detail.count('merge "') == 1 and 'QA final check' not in detail.split('merge')[1]
    assert "never merge everything into one task" in detail


def test_far_too_many_tasks_suggest_phases(plan_db):
    tasks = [{"task_key": f"t{i}", "name": f"Step {i}", "deliverables": [f"f{i}.csv"]} for i in range(13)]
    with pytest.raises(HTTPException) as error:
        plan_db.create_project_task_plan("p1", tasks)
    assert "phases" in error.value.detail and "phase 1" in error.value.detail


def test_everything_in_one_task_is_sent_back(plan_db):
    files = [file for item in REGRESSION_PLAN for file in item["deliverables"]]
    with pytest.raises(HTTPException) as error:
        plan_db.create_project_task_plan("p1", [{"task_key": "T1", "name": "Complete Revenue Analysis", "deliverables": files}])
    assert "Split it by deliverable" in error.value.detail
    # Two or three files in one task is normal.
    assert plan_db.create_project_task_plan("p1", [{"task_key": "T1", "name": "Report", "deliverables": ["a.csv", "b.xlsx"]}])["task_count"] == 1


def test_python_and_pdf_files_count_as_deliverables(plan_db):
    result = plan_db.create_project_task_plan("p1", [{"task_key": "code", "name": "Model code", "deliverables": ["regression_model_code.py"]},
                                                     {"task_key": "rep", "name": "Report", "deliverables": ["report.pdf", "chart.png"]}])
    assert result["task_count"] == 2


def test_invented_capability_names_become_one_real_capability():
    kept, corrected, unknown = normalize_capabilities(["pandas_data_loading", "regression_analysis", "forecasting", "report_generation"])
    assert kept == ["data_analysis"] and corrected == {"regression_analysis": "data_analysis", "forecasting": "data_analysis"}
    assert normalize_capabilities(["regression_validation", "code_review"])[0] == ["quality_assurance"]
    assert normalize_capabilities(["excel_processing", "regression_analysis"]) == (["excel_processing"], {}, ["regression_analysis"])
    assert normalize_capabilities(["sqlite3"])[2] == ["sqlite3"]
