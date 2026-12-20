"""V2.22.3.0: the input files a user names are found by name, checked by content, shown on the
project card, and confirmed before the project starts. Not found means: ask the user to upload."""
from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from unittest.mock import patch

import pytest

from backend import database
from backend.services import input_resolver as ir
from backend.services import quick_project as qp

CSV = "order_id,order_date,store_type,net_sales\n1,2024-11-01,社区,30.5\n2,2024-11-02,商场,41.0\n"
OTHER = "order_id,order_date,net_sales\n1,2025-01-01,10\n"


@pytest.fixture()
def ws(tmp_path, monkeypatch):
    workspace = tmp_path / "AgentWorkspace"
    (workspace / "chat_attachments").mkdir(parents=True)
    monkeypatch.setenv("AGENT_WORKSPACE", str(workspace))
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "inputs.db")
    monkeypatch.delenv("LOCAL_AGENT_INPUT_SEARCH_ROOTS", raising=False)
    database.initialize_database()
    return workspace


def _chat(*files: str) -> dict:
    return {"id": "c1", "messages": [{"role": "user", "content": "x", "context_files": list(files)}]}


# --- Finding ----------------------------------------------------------------------------------

def test_an_earlier_upload_is_found_by_name_and_described(ws):
    (ws / "chat_attachments" / "coffee_sales.csv").write_text(CSV, encoding="utf-8")
    result = ir.resolve("coffee_sales.csv", chat={"messages": []})
    assert result["status"] == "found" and result["chosen"]["source"] == "uploads"
    assert result["chosen"]["rows"] == 2 and result["chosen"]["columns"][:2] == ["order_id", "order_date"]
    assert "之前上传" in ir.describe_file(result["chosen"], True) and "2 行" in ir.describe_file(result["chosen"], True)


def test_the_systems_own_rename_is_the_same_name_and_copies_are_one_file(ws):
    (ws / "chat_attachments" / "coffee_sales (2).csv").write_text(CSV, encoding="utf-8")
    other = ws / "workspaces" / "old-project-0001" / "artifacts"
    other.mkdir(parents=True)
    (other / "coffee_sales.csv").write_text(CSV, encoding="utf-8")
    result = ir.resolve("coffee_sales.csv", chat={"messages": []})
    assert result["status"] == "found" and result["chosen"]["copies"] == 2
    assert "存为 coffee_sales (2).csv" in ir.describe_file(result["chosen"], True)


def test_different_files_with_one_name_are_offered_unless_one_is_in_this_chat(ws):
    (ws / "chat_attachments" / "coffee_sales.csv").write_text(CSV, encoding="utf-8")
    (ws / "chat_attachments" / "coffee_sales (2).csv").write_text(OTHER, encoding="utf-8")
    assert ir.resolve("coffee_sales.csv", chat={"messages": []})["status"] == "choose"
    in_chat = ir.resolve("coffee_sales.csv", chat=_chat("chat_attachments/coffee_sales (2).csv"))
    assert in_chat["status"] == "found" and in_chat["chosen"]["source"] == "chat" and in_chat["chosen"]["rows"] == 1


def test_a_similar_name_needs_confirmation_and_nothing_means_missing(ws):
    (ws / "chat_attachments" / "coffee_sales_2024.csv").write_text(CSV, encoding="utf-8")
    assert ir.resolve("coffee_sales_2025.csv", chat={})["status"] == "confirm"
    assert ir.resolve("inventory.csv", chat={})["status"] == "missing"


def test_an_authorised_folder_is_searched(ws, tmp_path, monkeypatch):
    folder = tmp_path / "MyData" / "2026"
    folder.mkdir(parents=True)
    (folder / "coffee_sales.csv").write_text(CSV, encoding="utf-8")
    assert ir.resolve("coffee_sales.csv", chat={})["status"] == "missing"
    monkeypatch.setenv("LOCAL_AGENT_INPUT_SEARCH_ROOTS", str(tmp_path / "MyData"))
    result = ir.resolve("coffee_sales.csv", chat={})
    assert result["status"] == "found" and result["chosen"]["source"] == "workspace"


def test_the_resource_registry_is_searched(ws):
    from backend.services.resource_registry import register_file
    stored = ws / "datasets" / "kept.csv"
    stored.parent.mkdir()
    stored.write_text(CSV, encoding="utf-8")
    register_file(stored, "datasets/kept.csv")
    with database.connect() as conn:
        conn.execute("UPDATE sys_resources SET resource_name='coffee_sales.csv'")
    os.rename(stored, stored)  # still at its registered location
    found = ir.find_candidates("coffee_sales.csv", chat={})
    assert any(item["source"] == "registry" for item in found["exact"])


# --- On the card --------------------------------------------------------------------------------

def _pending(chat: dict, inputs: list[str]) -> dict:
    draft = {"name": "Coffee", "objective": "Analyse coffee sales", "deliverables": ["monthly_sales.csv"],
             "requirements": ["Monthly totals in monthly_sales.csv"], "lang": "zh", "status": "awaiting_confirmation",
             "inputs": inputs}
    chat[qp.DRAFT_KEY] = qp.attach_inputs(draft, chat)
    return chat[qp.DRAFT_KEY]


@pytest.mark.zh_ui
def test_a_missing_file_blocks_the_start_until_it_is_uploaded(ws):
    chat = {"id": "c1", "messages": []}
    draft = _pending(chat, ["coffee_sales.csv"])
    card = qp.render_draft(draft)
    assert "✗ `coffee_sales.csv` — 未找到：请把这个文件上传到当前对话" in card
    blocked = qp.handle_turn(chat, "确认")
    assert blocked.kind == "reply" and blocked.message.startswith("还不能开始") and qp.DRAFT_KEY in chat
    # The user uploads the file with a short note.
    (ws / "chat_attachments" / "coffee_sales.csv").write_text(CSV, encoding="utf-8")
    chat["messages"].append({"role": "user", "content": "数据文件", "context_files": ["chat_attachments/coffee_sales.csv"]})
    received = qp.handle_turn(chat, "数据文件")
    assert received.message.startswith("收到文件") and "✓ `coffee_sales.csv` — 已找到（本对话上传" in received.message
    assert qp.handle_turn(chat, "确认").kind == "create"


@pytest.mark.zh_ui
def test_the_user_picks_one_of_several_files_by_number(ws):
    (ws / "chat_attachments" / "coffee_sales.csv").write_text(CSV, encoding="utf-8")
    time.sleep(0.01)
    (ws / "chat_attachments" / "coffee_sales (2).csv").write_text(OTHER, encoding="utf-8")
    chat = {"id": "c1", "messages": []}
    draft = _pending(chat, ["coffee_sales.csv"])
    card = qp.render_draft(draft)
    assert "找到多份内容不同的同名文件" in card and "  1. `" in card and "  2. `" in card
    assert qp.handle_turn(chat, "确认").message.startswith("还不能开始")
    two_rows = next(n for n, _item, c in ir.numbered_choices(draft["input_files"]) if c["rows"] == 2)
    picked = qp.handle_turn(chat, f"用第 {two_rows} 个")
    assert picked.message.startswith("好的，使用这份文件") and "✓ `coffee_sales.csv`" in picked.message
    # The choice survives the next turn's fresh lookup.
    assert qp.handle_turn(chat, "确认").kind == "create"
    assert chat.get(qp.DRAFT_KEY) is None


def test_inputs_named_by_the_drafter_and_attachments_are_both_checked(ws):
    (ws / "chat_attachments" / "stores.csv").write_text("store_id,city\n1,A\n", encoding="utf-8")
    chat = _chat("chat_attachments/stores.csv")
    draft = qp.draft_from_tool_args({"name": "x", "objective": "use coffee_sales.csv and stores.csv", "requirements": ["Monthly totals"],
                                     "inputs": ["coffee_sales.csv"], "deliverables": ["monthly_sales.csv"]}, "x")
    draft = qp.attach_inputs(draft, chat)
    names = {item["name"]: item["status"] for item in draft["input_files"]}
    assert names == {"coffee_sales.csv": "missing", "stores.csv": "found"}


# --- Upload and project creation -----------------------------------------------------------------

def test_uploading_the_same_file_again_reuses_it(ws):
    from backend import main
    folder = ws / "chat_attachments"
    (folder / "coffee_sales.csv").write_text(CSV, encoding="utf-8")
    again = folder / "coffee_sales (2).csv"
    again.write_text(CSV, encoding="utf-8")
    assert main._same_upload(folder, "coffee_sales.csv", again) == folder / "coffee_sales.csv"
    changed = folder / "coffee_sales (3).csv"
    changed.write_text(OTHER, encoding="utf-8")
    assert main._same_upload(folder, "coffee_sales.csv", changed) is None


def test_a_confirmed_input_is_copied_under_the_users_name_and_used_by_the_project(ws):
    from backend import main
    from backend.orchestration import project_orchestrator as orchestrator
    (ws / "chat_attachments" / "coffee_sales (2).csv").write_text(CSV, encoding="utf-8")
    chat = {"id": "c1", "messages": []}
    draft = _pending(chat, ["coffee_sales.csv"])
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('proj-input-0001','Coffee',?,?)", (stamp, stamp))
    assert main._bind_quick_project_inputs("proj-input-0001", draft) == ["coffee_sales.csv"]
    copied = ws / "workspaces" / "proj-input-0001" / "artifacts" / "coffee_sales.csv"
    assert copied.read_text(encoding="utf-8") == CSV
    assert orchestrator._sync_project_input_files("proj-input-0001") == ["coffee_sales.csv"]


# --- Through the real chat turn ----------------------------------------------------------------

from backend.tests.test_quick_project_start import (  # noqa: E402
    DRAFTED, REAL_REQUEST, _last_assistant, _run_drafter, chat_env)


@pytest.mark.zh_ui
@pytest.mark.model_first
def test_the_coffee_request_finds_the_earlier_upload_and_the_project_gets_it(chat_env, tmp_path):
    main, calls = chat_env, []
    workspace = Path(os.environ["AGENT_WORKSPACE"])
    (workspace / "chat_attachments").mkdir(parents=True, exist_ok=True)
    (workspace / "chat_attachments" / "coffee_sales_2024-11_2026-10.csv").write_text(CSV, encoding="utf-8")
    drafted = {**DRAFTED, "inputs": ["coffee_sales_2024-11_2026-10.csv"]}
    _run_drafter(main, REAL_REQUEST, [drafted], calls)
    card = _last_assistant(main)["content"]
    assert "✓ `coffee_sales_2024-11_2026-10.csv` — 已找到（之前上传" in card and "2 行" in card
    # Confirm: the project is created and its folder has the file under the user's name.
    general = _run_drafter(main, "确认", [], calls, general=[{"content": "计划已创建。"}] * 6)
    with database.connect() as conn:
        project_id = conn.execute("SELECT id FROM sys_projects ORDER BY created_at DESC LIMIT 1").fetchone()[0]
    assert (workspace / "workspaces" / project_id / "artifacts" / "coffee_sales_2024-11_2026-10.csv").is_file()


@pytest.mark.zh_ui
@pytest.mark.model_first
def test_the_coffee_request_without_the_file_asks_for_it_and_does_not_start(chat_env):
    main, calls = chat_env, []
    drafted = {**DRAFTED, "inputs": ["coffee_sales_2024-11_2026-10.csv"]}
    _run_drafter(main, REAL_REQUEST, [drafted], calls)
    assert "✗ `coffee_sales_2024-11_2026-10.csv` — 未找到" in _last_assistant(main)["content"]
    _run_drafter(main, "确认", [], calls)
    assert _last_assistant(main)["content"].startswith("还不能开始")
    with database.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM sys_projects").fetchone()[0] == 0


def test_data_the_project_generates_is_not_an_input():
    assert qp.input_files("数据是附件 coffee_sales.csv（订单级明细）") == {"coffee_sales.csv"}
    assert qp.input_files("生成 200 行模拟销售数据 raw_sales.csv，字段 id") == set()
    assert qp.input_files("data is in sales.csv") == {"sales.csv"}
    assert qp.input_files("去重后输出 sales_clean.csv") == set()
