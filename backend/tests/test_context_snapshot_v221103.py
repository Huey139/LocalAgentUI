"""V2.22.11.3: the Context panel of a Chat whose recent turns were system notices or buttons showed "—"
everywhere; the backend now works out the context the next request would carry, without a model call."""
from __future__ import annotations

import asyncio
import json

from backend import database, main


def test_a_chat_without_a_model_record_still_has_a_context_size(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "db.sqlite")
    database.initialize_database()
    monkeypatch.setattr(main, "CHATS_FILE", tmp_path / "chats.json")
    monkeypatch.setattr(main, "CATEGORIES_FILE", tmp_path / "categories.json")
    (tmp_path / "categories.json").write_text(json.dumps([]), encoding="utf-8")
    messages = [{"role": "user", "content": "分析一下这份销售数据，给出月度趋势。" * 20},
                {"role": "assistant", "content": "⏸️ **Nothing can run yet** — a system notice, no model call." * 10}]
    main._write_chats([{"id": "chat-1", "title": "New Chat", "category": "Chat", "messages": messages}])
    from fastapi.testclient import TestClient
    # Through HTTP, not the function: /api/chats/{id}/context already belongs to the business-context API,
    # which answered instead of this endpoint in the first version.
    response = TestClient(main.app).get("/api/chats/chat-1/context-size")
    assert response.status_code == 200
    report = response.json()
    categories = report["context_categories"]
    assert report["snapshot"] is True and report["estimated_request_tokens"] > 0
    assert categories["system_context_tokens"] > 0 and categories["current_chat_context_tokens"] > 0
    assert report["available_input_budget_tokens"] > 0 and report["summary_included"] is False


def test_the_frontend_falls_back_to_the_snapshot_and_drops_the_provider_badge():
    source = (main.Path(main.__file__).resolve().parents[1] / "frontend" / "src" / "App.jsx").read_text(encoding="utf-8")
    assert "function useContextSnapshot(chat)" in source and "/context-size`" in source
    assert "const lastContextReport = useContextSnapshot(activeChat);" in source
    assert "const projectContextReport = useContextSnapshot(selectedProjectChat);" in source
    assert '"Ollama local"' not in source


def test_a_project_chat_counts_the_project_prompt(tmp_path, monkeypatch):
    """The user's question: is the Project prompt (P4) included? It is, as in an ordinary turn."""
    from fastapi.testclient import TestClient
    from backend import project_prompts
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "db.sqlite")
    database.initialize_database()
    monkeypatch.setattr(main, "CHATS_FILE", tmp_path / "chats.json")
    monkeypatch.setattr(main, "CATEGORIES_FILE", tmp_path / "categories.json")
    (tmp_path / "categories.json").write_text(json.dumps([]), encoding="utf-8")
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,objective,status,created_at,updated_at) VALUES('proj-ctx-0001',"
                     "'咖啡连锁店销售分析与下月预测3','Monthly trend and next-month forecast from coffee_sales.csv','completed',?,?)", (stamp, stamp))
        row = dict(conn.execute("SELECT * FROM sys_projects WHERE id='proj-ctx-0001'").fetchone())
    project_prompts.initialise_project_prompt("proj-ctx-0001", row, {})
    project_prompts.activate_initial_project_prompt("proj-ctx-0001")
    main._write_chats([{"id": "chat-p", "title": "Project chat", "category": "Project", "project_id": "proj-ctx-0001",
                        "project_name": row["name"], "messages": [{"role": "user", "content": "重新规划，然后执行"}]}])
    response = TestClient(main.app).get("/api/chats/chat-p/context-size")
    assert response.status_code == 200, response.text
    categories = response.json()["context_categories"]
    assert categories["project_context_tokens"] > 0 and categories["system_context_tokens"] > 0
