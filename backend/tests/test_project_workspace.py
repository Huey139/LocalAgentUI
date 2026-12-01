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
