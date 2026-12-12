from __future__ import annotations

import pytest
from fastapi import HTTPException

from backend import database, project_api


def _seed_project_and_agent():
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES(?,?,?,?)", ("p1", "Planning Test", stamp, stamp))
        conn.execute("INSERT INTO sys_agents(id,name,role,status,created_at,updated_at) VALUES(?,?,?,?,?,?)", ("a1", "Analyst", "data_analyst", "available", stamp, stamp))


def test_task_plan_approval_gates_team_formation_and_team_member_assignment(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "task-first.db")
    database.initialize_database()
    _seed_project_and_agent()

    task = project_api.create_task(project_api.TaskCreate(
        project_id="p1", name="Explore data", completion_criteria="EDA report",
        deliverables=["EDA report"], required_capabilities=["data_analysis"],
        required_tools=["python"], estimated_duration_minutes=240,
    ))
    analysis = project_api.analyze_task_plan("p1")
    assert analysis["resource_analysis_ready"] is True
    assert analysis["unassigned_task_ids"] == [task["id"]]

    version = project_api.create_task_plan_version("p1", project_api.PlanVersionCreate(status="pending_approval"))
    with pytest.raises(HTTPException) as exc:
        project_api.create_or_update_project_team("p1", project_api.TeamCreate(name="Project Team"))
    assert exc.value.status_code == 409

    approved = project_api.approve_task_plan_version("p1", version["id"])
    assert approved["status"] == "approved"
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_team_plans(id,project_id,version,status,plan_json,created_at,updated_at,approved_at) VALUES(?,?,?,?,?,?,?,?)", ("tp1", "p1", 1, "owner_approved", '{"source_summary":{"approved_task_plan_version":1}}', stamp, stamp, stamp))
    team = project_api.create_or_update_project_team("p1", project_api.TeamCreate(name="Project Team", team_lead_agent_id="a1", source_team_plan_id="tp1"))
    member = project_api.add_project_team_member("p1", project_api.TeamMemberCreate(agent_id="a1", role="Analyst"))
    assignment = project_api.assign_task(task["id"], project_api.AssignmentCreate(team_member_id=member["id"]))
    assert team["project_id"] == "p1"
    assert assignment[0]["agent_id"] == "a1"


def test_rolling_plan_revision_preserves_completed_task_history_and_logs_impact(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "rolling.db")
    database.initialize_database()
    _seed_project_and_agent()
    task = project_api.create_task(project_api.TaskCreate(project_id="p1", name="Task A", completion_criteria="Done", qa_required=False))
    updated = project_api.update_task(task["id"], project_api.TaskUpdate(priority="high", change_reason="Increase risk priority"))
    assert updated["priority"] == "high"
    with database.connect() as conn:
        version = conn.execute("SELECT status FROM sys_project_plan_versions WHERE project_id='p1' ORDER BY version DESC LIMIT 1").fetchone()
        log = conn.execute("SELECT change_type,reason,approval_status FROM sys_plan_change_logs WHERE project_id='p1'").fetchone()
    assert version["status"] == "pending_approval"
    assert log["change_type"] == "rolling_task_revision"
    assert log["approval_status"] == "pending"

    project_api.update_task(task["id"], project_api.TaskUpdate(status="completed"))
    with pytest.raises(HTTPException) as exc:
        project_api.update_task(task["id"], project_api.TaskUpdate(priority="low"))
    assert exc.value.status_code == 409


def test_team_plan_versions_receive_distinct_persistent_ids(tmp_path, monkeypatch):
    from backend.team_orchestration_api import _persist_team_plan

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "team-plan-versions.db")
    database.initialize_database()
    _seed_project_and_agent()
    with database.connect() as conn:
        first = _persist_team_plan(conn, {"project_id": "p1", "version": 1, "status": "draft"}, project_id="p1")
        second = _persist_team_plan(conn, {**first, "version": 2, "status": "owner_approved"}, project_id="p1")
        rows = conn.execute("SELECT id,version,status FROM sys_team_plans WHERE project_id='p1' ORDER BY version").fetchall()
    assert first["team_plan_id"] != second["team_plan_id"]
    assert [(row["version"], row["status"]) for row in rows] == [(1, "superseded"), (2, "owner_approved")]


def test_batch_task_plan_creates_tasks_dependencies_and_pending_snapshot(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "batch-plan.db")
    database.initialize_database()
    _seed_project_and_agent()
    result = project_api.create_project_task_plan("p1", [
        {"task_key": "data", "name": "Data preparation", "completion_criteria": "Clean dataset", "deliverables": ["clean_dataset.csv"]},
        {"task_key": "eda", "name": "Exploratory analysis", "completion_criteria": "EDA report", "deliverables": ["eda_report.md"]},
        {"task_key": "model", "name": "Revenue model", "completion_criteria": "Validated model", "deliverables": ["revenue_model.xlsx"]},
    ], [{"task_key": "eda", "depends_on": "data"}, {"task_key": "model", "depends_on": "eda"}])
    assert result["task_count"] == 3
    assert result["dependency_count"] == 2
    assert result["status"] == "pending_approval"
    tasks = project_api.list_project_tasks("p1")
    assert {task["name"] for task in tasks} == {"Data preparation", "Exploratory analysis", "Revenue model"}
    with database.connect() as conn:
        version = conn.execute("SELECT status,snapshot_json FROM sys_project_plan_versions WHERE project_id='p1' AND plan_type='task_plan'").fetchone()
        dependencies = conn.execute("SELECT COUNT(*) FROM sys_task_dependencies").fetchone()[0]
    assert version["status"] == "pending_approval"
    assert len(__import__("json").loads(version["snapshot_json"])["tasks"]) == 3
    assert dependencies == 2


def test_batch_task_plan_rejects_dependency_cycles(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "batch-cycle.db")
    database.initialize_database()
    _seed_project_and_agent()
    with pytest.raises(HTTPException) as exc:
        project_api.create_project_task_plan("p1", [
            {"task_key": "a", "name": "A", "completion_criteria": "Done"},
            {"task_key": "b", "name": "B", "completion_criteria": "Done"},
        ], [{"task_key": "a", "depends_on": "b"}, {"task_key": "b", "depends_on": "a"}])
    assert exc.value.status_code == 409
    assert project_api.list_project_tasks("p1") == []


def test_batch_plan_normalizes_sparse_model_arguments_and_skips_existing_tasks(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "sparse-incremental-plan.db")
    database.initialize_database()
    _seed_project_and_agent()
    project_api.create_task(project_api.TaskCreate(project_id="p1", name="需求分析", completion_criteria="需求文档"))
    project_api.create_task(project_api.TaskCreate(project_id="p1", name="系统开发", completion_criteria="开发完成"))

    # Reproduce the local-model tool call: project_id is extra and task name/criteria are omitted.
    result = project_api.create_project_task_plan("p1", [
        {"task_key": "需求分析", "estimated_duration_minutes": 120},
        {"task_key": "系统开发", "estimated_duration_minutes": 240},
        {"task_key": "测试环节", "estimated_duration_minutes": 180},
    ], change_summary="Add testing phase")

    tasks = project_api.list_project_tasks("p1")
    assert {task["name"] for task in tasks} == {"需求分析", "系统开发", "测试环节"}
    assert result["task_count"] == 1
    assert result["existing_task_count"] == 2
    test_task = next(task for task in tasks if task["name"] == "测试环节")
    assert test_task["estimated_duration_minutes"] == 180
    assert test_task["completion_criteria"]
    assert result["status"] == "pending_approval"


def test_batch_plan_duplicate_only_request_is_idempotent(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "duplicate-plan.db")
    database.initialize_database()
    _seed_project_and_agent()
    project_api.create_task(project_api.TaskCreate(project_id="p1", name="测试环节", completion_criteria="测试报告"))
    result = project_api.create_project_task_plan("p1", [
        {"task_key": "测试环节", "estimated_duration_minutes": 180},
    ])
    assert result["status"] == "unchanged"
    assert result["task_count"] == 0
    assert len(project_api.list_project_tasks("p1")) == 1


def test_task_plan_version_detail_returns_immutable_historical_snapshot(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "task-plan-history.db")
    database.initialize_database()
    _seed_project_and_agent()
    first_task = project_api.create_task(project_api.TaskCreate(
        project_id="p1", name="Requirements analysis", completion_criteria="Approved requirements"
    ))
    version = project_api.create_task_plan_version(
        "p1", project_api.PlanVersionCreate(change_summary="Initial approved scope", status="pending_approval")
    )
    project_api.approve_task_plan_version("p1", version["id"])
    project_api.create_task(project_api.TaskCreate(
        project_id="p1", name="Testing phase", completion_criteria="Test report"
    ))

    historical = project_api.get_task_plan_version("p1", version["id"])
    assert historical["version"] == 1
    assert historical["status"] == "approved"
    assert [task["name"] for task in historical["snapshot"]["tasks"]] == ["Requirements analysis"]
    assert historical["snapshot"]["tasks"][0]["id"] == first_task["id"]

    with pytest.raises(HTTPException) as exc:
        project_api.get_task_plan_version("other-project", version["id"])
    assert exc.value.status_code == 404


def test_execution_authorization_auto_approves_only_initial_task_plan(tmp_path, monkeypatch):
    from backend.orchestration.project_orchestrator import _auto_approve_initial_task_plan

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "auto-approve-initial-plan.db")
    database.initialize_database()
    _seed_project_and_agent()
    with database.connect() as conn:
        conn.execute(
            "INSERT INTO sys_project_lifecycle(id,project_id,lifecycle_status,created_at,updated_at) VALUES(?,?,?,?,?)",
            ("life-p1", "p1", "formal_project_approved", database.now_iso(), database.now_iso()),
        )
    project_api.create_project_task_plan("p1", [
        {"task_key": "t1", "name": "Initial task", "completion_criteria": "Deliver result", "deliverables": ["result.md"]},
    ])
    with database.connect() as conn:
        conn.execute("UPDATE sys_project_lifecycle SET lifecycle_status='in_progress' WHERE project_id='p1'")
        before = conn.execute("SELECT status FROM sys_project_plan_versions WHERE project_id='p1'").fetchone()["status"]
        assert before == "pending_approval"
        approved = _auto_approve_initial_task_plan(conn, "p1")
        after = conn.execute("SELECT status FROM sys_project_plan_versions WHERE project_id='p1'").fetchone()["status"]
    assert approved["status"] == "approved"
    assert after == "approved"


def test_execution_authorization_does_not_auto_approve_later_plan_revisions(tmp_path, monkeypatch):
    from backend.orchestration.project_orchestrator import _auto_approve_initial_task_plan

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "no-auto-approve-revision.db")
    database.initialize_database()
    _seed_project_and_agent()
    with database.connect() as conn:
        conn.execute(
            "INSERT INTO sys_project_lifecycle(id,project_id,lifecycle_status,created_at,updated_at) VALUES(?,?,?,?,?)",
            ("life-p1", "p1", "formal_project_approved", database.now_iso(), database.now_iso()),
        )
    project_api.create_project_task_plan("p1", [
        {"task_key": "t1", "name": "Initial task", "completion_criteria": "Deliver result", "deliverables": ["result.md"]},
    ])
    project_api.create_project_task_plan("p1", [
        {"task_key": "t2", "name": "Material scope addition", "completion_criteria": "Deliver revised result", "deliverables": ["revised_result.md"]},
    ], change_summary="Material scope revision")
    with database.connect() as conn:
        conn.execute("UPDATE sys_project_lifecycle SET lifecycle_status='in_progress' WHERE project_id='p1'")
        approved = _auto_approve_initial_task_plan(conn, "p1")
        latest = conn.execute("SELECT status FROM sys_project_plan_versions WHERE project_id='p1' ORDER BY version DESC LIMIT 1").fetchone()["status"]
    assert approved is None
    assert latest == "pending_approval"


def test_parent_task_keys_are_materialized_as_execution_dependencies_when_edges_omitted(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "parent-dependencies.db")
    database.initialize_database()
    _seed_project_and_agent()
    result = project_api.create_project_task_plan("p1", [
        {"task_key": "setup", "name": "Environment setup", "completion_criteria": "Ready", "deliverables": ["setup_notes.md"]},
        {"task_key": "data", "name": "Generate data", "parent_task_key": "setup", "completion_criteria": "Data generated", "deliverables": ["data.csv"]},
        {"task_key": "report", "name": "Build report", "parent_task_key": "data", "completion_criteria": "Report built", "deliverables": ["report.xlsx"]},
    ])
    assert result["dependency_count"] == 2
    with database.connect() as conn:
        edges = conn.execute("SELECT t.name,dep.name FROM sys_task_dependencies d JOIN sys_tasks t ON t.id=d.task_id JOIN sys_tasks dep ON dep.id=d.depends_on_task_id ORDER BY t.name").fetchall()
    assert {(row[0], row[1]) for row in edges} == {("Generate data", "Environment setup"), ("Build report", "Generate data")}


def test_project_team_exposes_primary_assignment_roster_without_formal_team(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "assigned-roster.db")
    database.initialize_database()
    _seed_project_and_agent()
    with database.connect() as conn:
        agent = conn.execute("SELECT id,name,role FROM sys_agents WHERE role='developer'").fetchone()
        stamp = database.now_iso()
        conn.execute("INSERT INTO sys_tasks(id,project_id,name,completion_criteria,created_at,updated_at) VALUES('roster-task','p1','Build workbook','Workbook generated',?,?)", (stamp, stamp))
        conn.execute("INSERT INTO sys_task_assignments(id,task_id,agent_id,assignment_type,assigned_at) VALUES('roster-assignment','roster-task',?,'primary',?)", (agent['id'], stamp))
    roster = project_api.get_project_team('p1')
    assert roster['team'] is None
    assert roster['members'] == []
    assert roster['available_specialists']
    assert {item['agent_id'] for item in roster['available_specialists']} >= {'data_analyst', 'excel_specialist', 'qa_agent'}
    assert len(roster['assigned_specialists']) == 1
    assert roster['assigned_specialists'][0]['agent_role'] == 'developer'
    assert roster['assigned_specialists'][0]['assigned_task_count'] == 1


def test_explicit_full_replan_creates_new_task_ids_and_preserves_old_history(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "full-replan.db")
    database.initialize_database()
    _seed_project_and_agent()
    old = project_api.create_project_task_plan("p1", [
        {"task_key": "old_a", "name": "Old Task A", "completion_criteria": "Old result", "deliverables": ["old_a.md"]},
        {"task_key": "old_b", "name": "Old Task B", "completion_criteria": "Old result", "deliverables": ["old_b.md"]},
    ], [{"task_key": "old_b", "depends_on": "old_a"}])
    old_ids = {item["task_id"] for item in old["tasks"]}
    revised = project_api.create_project_task_plan("p1", [
        {"task_key": "new_a", "name": "New Task A", "completion_criteria": "New result", "deliverables": ["new_a.md"]},
        {"task_key": "new_b", "name": "New Task B", "completion_criteria": "New result", "deliverables": ["new_b.md"]},
    ], [{"task_key": "new_b", "depends_on": "new_a"}], change_summary="Full replan", replace_existing=True)
    new_ids = {item["task_id"] for item in revised["tasks"]}
    assert old_ids.isdisjoint(new_ids)
    with database.connect() as conn:
        old_statuses = {row["status"] for row in conn.execute("SELECT status FROM sys_tasks WHERE id IN (?,?)", tuple(old_ids))}
        versions = [row["status"] for row in conn.execute("SELECT status FROM sys_project_plan_versions WHERE project_id='p1' ORDER BY version")]
        dependency_count = conn.execute("SELECT COUNT(*) FROM sys_task_dependencies").fetchone()[0]
    assert old_statuses == {"cancelled"}
    assert versions == ["superseded", "pending_approval"]
    assert dependency_count == 2  # old dependency remains as immutable history; new dependency is separate
