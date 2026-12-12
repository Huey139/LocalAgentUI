from __future__ import annotations

from pathlib import Path

from backend import database
from backend import project_api


def test_project_workspace_chat_state_and_project_scoped_validation(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "workspace.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute(
            "INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES(?,?,?,?)",
            ("project-a", "Project A", stamp, stamp),
        )
        conn.execute(
            "INSERT INTO sys_chats(id,title,category,project_id,project_name,metadata_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
            ("chat-a", "Analysis", "Work", "project-a", "Project A", '{"is_pinned":true}', stamp, stamp),
        )
        conn.execute(
            "INSERT INTO sys_chat_messages(id,chat_id,sequence,role,content,created_at) VALUES(?,?,?,?,?,?)",
            ("message-a", "chat-a", 1, "user", "Hello", stamp),
        )

    result = project_api.list_project_chats("project-a")
    assert result["last_opened_chat_id"] is None
    assert result["chats"][0]["id"] == "chat-a"
    assert result["chats"][0]["message_count"] == 1
    assert result["chats"][0]["is_pinned"] is True

    updated = project_api.update_project_last_opened_chat(
        "project-a", project_api.ProjectLastChatUpdate(chat_id="chat-a")
    )
    assert updated["last_opened_chat_id"] == "chat-a"
    assert project_api.list_project_chats("project-a")["last_opened_chat_id"] == "chat-a"

    try:
        project_api.update_project_last_opened_chat(
            "project-a", project_api.ProjectLastChatUpdate(chat_id="chat-other")
        )
    except Exception as exc:
        assert getattr(exc, "status_code", None) == 400
    else:
        raise AssertionError("A Chat outside the Project must not be accepted as last-opened.")


def test_project_overview_aggregates_persisted_workspace_state(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "overview.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute(
            "INSERT INTO sys_projects(id,name,objective,status,created_at,updated_at) VALUES(?,?,?,?,?,?)",
            ("overview-project", "Overview Project", "Test objective", "planning", stamp, stamp),
        )
        conn.execute(
            "INSERT INTO sys_project_lifecycle(id,proposal_id,project_id,lifecycle_status,transition_comment,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
            ("lifecycle-overview", None, "overview-project", "formal_project_approved", "Created for test", stamp, stamp),
        )
        conn.execute(
            "INSERT INTO sys_tasks(id,project_id,name,status,priority,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
            ("task-complete", "overview-project", "Completed task", "completed", "medium", stamp, stamp),
        )
        conn.execute(
            "INSERT INTO sys_tasks(id,project_id,name,status,priority,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
            ("task-blocked", "overview-project", "Blocked task", "blocked", "high", stamp, stamp),
        )
        conn.execute(
            "INSERT INTO sys_activity_logs(id,project_id,actor_type,action,details_json,created_at) VALUES(?,?,?,?,?,?)",
            ("event-overview", "overview-project", "main_agent", "task.reviewed", "{}", stamp),
        )
        conn.execute(
            "INSERT INTO sys_project_execution_runs(id,project_id,status,started_at,initiated_by,summary,metadata_json) VALUES(?,?,?,?,?,?,?)",
            ("run-overview", "overview-project", "active", stamp, "main_agent", "Test run", "{}"),
        )

    result = project_api.get_project_overview("overview-project")
    assert result["project"]["name"] == "Overview Project"
    assert result["lifecycle"]["lifecycle_status"] == "formal_project_approved"
    assert result["tasks"] == {"total": 2, "by_status": {"completed": 1, "blocked": 1}}
    assert result["project"]["task_progress"] == 50.0
    assert result["execution_runs"] == {"active": 1}
    assert result["recent_events"][0]["action"] == "task.reviewed"
