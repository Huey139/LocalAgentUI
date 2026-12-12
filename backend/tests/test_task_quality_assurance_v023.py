from __future__ import annotations

import pytest
from fastapi import HTTPException

from backend import database
from backend import project_api


def _seed_task_with_job(tmp_path, monkeypatch, job_status="succeeded"):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / f"qa-{job_status}.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('p','QA Project',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_agents(id,name,role,status,created_at,updated_at) VALUES('owner','Test Data Analyst','data_analyst','available',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_agents(id,name,role,status,created_at,updated_at) VALUES('qa','Test QA Agent','qa_agent','available',?,?)", (stamp, stamp))
    task = project_api.create_task(project_api.TaskCreate(project_id="p", name="Generate workbook", completion_criteria="Workbook exists and content is valid"))
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_task_execution_contexts(id,project_id,task_id,context_version,context_payload_json,created_at,updated_at) VALUES('ctx','p',?,1,'{}',?,?)", (task["id"], stamp, stamp))
        conn.execute("INSERT INTO sys_task_execution_jobs(id,project_id,task_id,context_id,assigned_agent_id,status,attempt_number,created_at,started_at,completed_at) VALUES('job','p',?,'ctx','owner',?,1,?,?,?)", (task["id"], job_status, stamp, stamp, stamp))
        conn.execute("INSERT INTO sys_task_executions(id,task_id,agent_id,attempt_number,execution_status,started_at,completed_at,execution_job_id,context_id) VALUES('exec',?,'owner',1,?,?,?,'job','ctx')", (task["id"], job_status, stamp, stamp))
        conn.execute("UPDATE sys_tasks SET status='under_review',qa_status='pending' WHERE id=?", (task["id"],))
    return task


def test_interrupted_latest_job_cannot_be_marked_completed(tmp_path, monkeypatch):
    task = _seed_task_with_job(tmp_path, monkeypatch, "interrupted")
    with pytest.raises(HTTPException) as exc:
        project_api.update_task(task["id"], project_api.TaskUpdate(status="completed"))
    assert exc.value.status_code == 409
    with database.connect() as conn:
        row = conn.execute("SELECT status,qa_status FROM sys_tasks WHERE id=?", (task["id"],)).fetchone()
    assert row["status"] == "under_review"
    assert row["qa_status"] == "pending"


def test_task_requires_qa_pass_before_completion(tmp_path, monkeypatch):
    task = _seed_task_with_job(tmp_path, monkeypatch, "succeeded")
    with pytest.raises(HTTPException) as exc:
        project_api.update_task(task["id"], project_api.TaskUpdate(status="completed"))
    assert exc.value.status_code == 409


def test_qa_agent_review_pass_completes_task_and_persists_evidence(tmp_path, monkeypatch):
    task = _seed_task_with_job(tmp_path, monkeypatch, "succeeded")
    result = project_api.create_task_quality_review(task["id"], project_api.TaskQualityReviewPayload(
        decision="pass", test_level="task", reviewer_agent_id="qa",
        summary="Workbook structure and row counts verified.",
        findings=["All required sheets are present."], evidence=["artifact:workbook.xlsx"],
    ))
    assert result["qa_status"] == "passed"
    assert result["task_status"] == "completed"
    detail = project_api.get_task(task["id"])
    assert detail["qa_status"] == "passed"
    assert detail["qa_reviews"][0]["status"] == "passed"


def test_project_delivery_qa_is_blocked_until_all_required_tasks_pass(tmp_path, monkeypatch):
    task = _seed_task_with_job(tmp_path, monkeypatch, "succeeded")
    with pytest.raises(HTTPException) as exc:
        project_api.create_project_quality_review("p", project_api.ProjectQualityReviewPayload(
            decision="pass", test_level="delivery", reviewer_agent_id="qa",
            summary="Final delivery review",
        ))
    assert exc.value.status_code == 409
    project_api.create_task_quality_review(task["id"], project_api.TaskQualityReviewPayload(
        decision="pass", test_level="task", reviewer_agent_id="qa", summary="Task output verified",
    ))
    result = project_api.create_project_quality_review("p", project_api.ProjectQualityReviewPayload(
        decision="pass", test_level="delivery", reviewer_agent_id="qa",
        summary="All project outputs verified",
    ))
    assert result["status"] == "passed"
