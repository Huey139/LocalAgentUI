from backend import database, project_api


def test_project_knowledge_is_project_scoped_and_archivable(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "knowledge.db")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES(?,?,?,?)", ("p1", "Project One", stamp, stamp))
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES(?,?,?,?)", ("p2", "Project Two", stamp, stamp))
    item = project_api.create_project_knowledge("p1", project_api.ProjectKnowledgeCreate(
        knowledge_type="decision", title="Forecast horizon", content="Use a one-month-ahead forecast.", status="active"
    ))
    assert item["project_id"] == "p1"
    assert [row["id"] for row in project_api.list_project_knowledge("p1")] == [item["id"]]
    assert project_api.list_project_knowledge("p2") == []
    archived = project_api.archive_project_knowledge("p1", item["id"])
    assert archived["status"] == "archived"
    assert project_api.list_project_knowledge("p1") == []
    assert len(project_api.list_project_knowledge("p1", status="all")) == 1


def test_project_prompt_edits_create_candidate_and_rollback_is_new_candidate(tmp_path, monkeypatch):
    from backend import project_prompts
    monkeypatch.setattr(project_prompts, "PROMPT_ROOT", tmp_path / "prompts")
    first = project_prompts.initialise_project_prompt("p1", {"name": "P1", "objective": "Initial"})
    assert first["status"] == "pending_review"
    active = project_prompts.activate_project_prompt("p1")
    assert active["active_version"] == 1
    candidate = project_prompts.update_project_prompt("p1", "# Updated\nObjective revised", "Owner requested objective revision")
    assert candidate["version"] == 2
    assert candidate["active_version"] == 1
    assert "Objective revised" in candidate["diff"]
    rollback = project_prompts.rollback_project_prompt("p1", 1)
    assert rollback["version"] == 3
    assert rollback["active_version"] == 1
    assert rollback["status"] == "pending_review"


def test_runtime_uses_active_prompt_not_newer_pending_candidate(tmp_path, monkeypatch):
    from backend import project_prompts
    monkeypatch.setattr(project_prompts, "PROMPT_ROOT", tmp_path / "prompts")
    initial = project_prompts.initialise_project_prompt("p-active", {"name": "P", "objective": "Initial"})
    project_prompts.activate_project_prompt("p-active")
    candidate = project_prompts.update_project_prompt("p-active", "# Candidate v2\nChanged objective", "Proposed change")
    assert candidate["version"] == 2
    loaded, meta = project_prompts.load_project_prompt("p-active")
    assert meta["active_version"] == 1
    assert meta["version"] == 1
    assert "Initial" in loaded
    assert "Candidate v2" not in loaded


def test_initial_unapproved_prompt_is_loaded_only_as_draft_baseline(tmp_path, monkeypatch):
    from backend import project_prompts
    monkeypatch.setattr(project_prompts, "PROMPT_ROOT", tmp_path / "prompts")
    project_prompts.initialise_project_prompt("p-draft", {"name": "P", "objective": "Draft objective"})
    loaded, meta = project_prompts.load_project_prompt("p-draft")
    assert meta["active_version"] is None
    assert meta["status"] == "pending_review"
    assert "treat it as a draft baseline" in loaded
    assert "Draft objective" in loaded
