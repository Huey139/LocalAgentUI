"""V2.22.11.2: the Workspace page showed Project folders by their ids (workspaces/<uuid>). Each one now carries
its Project's name, status and creation time, newest first; folders of no Project are marked."""
from __future__ import annotations

import backend.database as database
from backend import main


def test_project_folders_get_their_project_and_are_listed_newest_first(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "db.sqlite")
    database.initialize_database()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,status,created_at,updated_at) VALUES('p-old','销售报表分析','completed','2026-12-11T00:00:00Z','x')")
        conn.execute("INSERT INTO sys_projects(id,name,status,created_at,updated_at) VALUES('p-new','咖啡预测','active','2026-12-20T00:00:00Z','x')")
    children = [
        {"name": "chat_attachments", "path": "chat_attachments", "kind": "folder", "children": []},
        {"name": "workspaces", "path": "workspaces", "kind": "folder", "children": [
            {"name": "job-project", "path": "workspaces/job-project", "kind": "folder", "children": []},
            {"name": "p-old", "path": "workspaces/p-old", "kind": "folder", "children": []},
            {"name": "notes.txt", "path": "workspaces/notes.txt", "kind": "file"},
            {"name": "p-new", "path": "workspaces/p-new", "kind": "folder", "children": []},
        ]},
    ]
    main._annotate_project_folders(children)
    listed = children[1]["children"]
    assert [item["name"] for item in listed] == ["p-new", "p-old", "job-project", "notes.txt"]
    assert listed[0]["project"] == {"id": "p-new", "name": "咖啡预测", "status": "active", "created_at": "2026-12-20T00:00:00Z",
                                    "short_id": ""}
    assert listed[2]["project"] is None and "project" not in listed[3]


def test_frontend_shows_project_names_and_protects_system_folders():
    source = (main.Path(main.__file__).resolve().parents[1] / "frontend" / "src" / "App.jsx").read_text(encoding="utf-8")
    assert "function workspaceEntryDisplay(entry, parent)" in source
    assert "{!shown.fixed && <button" in source and 'tx("未关联项目", "No project")' in source


def test_projects_with_the_same_name_get_a_short_id(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "db.sqlite")
    database.initialize_database()
    with database.connect() as conn:
        for pid in ("aaaaaa-1", "bbbbbb-2"):
            conn.execute("INSERT INTO sys_projects(id,name,status,created_at,updated_at) VALUES(?,'销售数据分析交付包','completed','2026-12-14T00:00:00Z','x')", (pid,))
    children = [{"name": "workspaces", "path": "workspaces", "kind": "folder", "children": [
        {"name": "aaaaaa-1", "path": "workspaces/aaaaaa-1", "kind": "folder", "children": []},
        {"name": "bbbbbb-2", "path": "workspaces/bbbbbb-2", "kind": "folder", "children": []}]}]
    main._annotate_project_folders(children)
    assert sorted(item["project"]["short_id"] for item in children[0]["children"]) == ["aaaaaa", "bbbbbb"]
