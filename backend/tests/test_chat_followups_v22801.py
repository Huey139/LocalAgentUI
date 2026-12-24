"""V2.22.8.1: attachments carry into follow-up turns; delegated Specialists get their content and
are reported as finished. (export_document became export_file in V2.22.9.0: see test_file_export_v22900.py.)"""
from __future__ import annotations

from pathlib import Path

import pytest

from backend import main
from backend.tools import document_export, file_export


def _chat(*turns):
    return {"messages": [{"role": role, "content": "x", "context_files": files} for role, files in turns]}


def test_latest_attachments_stay_for_three_turns(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "_workspace_path", lambda relative: tmp_path / relative)
    monkeypatch.setattr(main, "_context_eligible", lambda path: True)
    (tmp_path / "chat_attachments").mkdir()
    (tmp_path / "chat_attachments" / "a.png").write_bytes(b"x")
    chat = _chat(("user", ["chat_attachments/a.png"]), ("assistant", []), ("user", []))
    assert main._resolve_chat_context_files(chat, "整理成word文档") == ["chat_attachments/a.png"]
    old = _chat(("user", ["chat_attachments/a.png"]), ("user", []), ("user", []), ("user", []), ("user", []))
    assert main._resolve_chat_context_files(old, "整理成word文档") == []
    # New attachments replace the earlier ones.
    (tmp_path / "chat_attachments" / "b.csv").write_text("a\n1\n")
    assert main._resolve_chat_context_files(chat, "看这个", ["chat_attachments/b.csv"]) == ["chat_attachments/b.csv"]


def test_finished_note_says_nothing_is_pending():
    note = main._specialist_finished_note({"success": True, "content": "I cannot see the images"}, "temporary")
    assert "nothing is still running or pending" in note and "wrote no file" in note and "export_file" in note
    failed = main._specialist_finished_note({"success": False, "error": "model busy"}, "project")
    assert "failed: model busy" in failed and "export_file" not in failed


def test_export_intent():
    assert file_export.wants_file("整理成word文档")
    assert file_export.wants_file("save it as markdown")
    assert not file_export.wants_file("这张图片里是什么？")


def test_markdown_becomes_a_word_document(tmp_path):
    docx = pytest.importorskip("docx")
    target = tmp_path / "guide.docx"
    document_export.markdown_to_docx(
        "# SunArmor PPF\n\nA **B2B** guide.\n\n| Item | Value |\n|---|---|\n| Thickness | 7.5mil |\n\n- Self-healing\n1. Clear series\n",
        target, title="Product Guide")
    document = docx.Document(str(target))
    texts = [p.text for p in document.paragraphs]
    assert "Product Guide" in texts and "SunArmor PPF" in texts and "A B2B guide." in texts
    assert document.tables[0].cell(1, 1).text == "7.5mil"
    assert any(p.style.name == "List Bullet" and p.text == "Self-healing" for p in document.paragraphs)


def test_markdown_rules_quotes_italics_and_star_ratings(tmp_path):
    docx = pytest.importorskip("docx")
    target = tmp_path / "x.docx"
    document_export.markdown_to_docx("# Guide\n\n---\n> Note: typical values\n\n*generated*\n\n| Heat | ***** |\n|---|---|\n",
                                     target, title="Guide")
    document = docx.Document(str(target))
    texts = [p.text for p in document.paragraphs]
    assert texts.count("Guide") == 1 and "---" not in texts and "Note: typical values" in texts and "generated" in texts
    assert document.tables[0].cell(0, 1).text == "*****"


def test_the_format_the_user_named_wins():
    assert file_export.requested_format("识别这三个图片内容，转成word格式。") == "docx"
    assert file_export.requested_format("save as markdown") == "md"
    assert file_export.requested_format("导出一下") is None
