"""V2.22.11.0: what the interface shows follows Settings → Language: HTTP error messages, the activity lines
under a reply, runtime failure reasons inside notices and on the Execution page, and the rule that models do
not mix languages in their own words."""
from __future__ import annotations

import re

from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend import main
from backend.core import language
from backend.core.messages import ZH, localize, translate_sentences


def test_catalogue_placeholders_match():
    for english, chinese in ZH.items():
        count = english.count("{}")
        indexed = re.findall(r"\{(\d)\}", chinese)
        if indexed:
            assert sorted(set(indexed)) == [str(i) for i in range(count)], english
        else:
            assert chinese.count("{}") == count, english


def test_errors_follow_the_language_setting():
    @main.app.get("/__test_language_error")
    def _raise():
        raise HTTPException(status_code=404, detail="Project not found.")

    @main.app.get("/__test_language_error_value")
    def _raise_value():
        raise HTTPException(status_code=400, detail="Task status 'running' is not executable.")

    client = TestClient(main.app)
    language.update_settings(language="en")
    assert client.get("/__test_language_error").json() == {"detail": "Project not found."}
    language.update_settings(language="zh-CN")
    assert client.get("/__test_language_error").json() == {"detail": "找不到这个项目。"}
    assert client.get("/__test_language_error_value").json()["detail"] == "任务状态“running”不能执行。"


def test_unknown_messages_and_structured_detail_pass_unchanged():
    language.update_settings(language="zh-CN")
    assert localize("Something new happened.") == "Something new happened."
    assert localize("") == ""


def test_activity_lines_follow_the_language_setting():
    envelope = '{"success": true, "result": {"files": [{"artifact_name": "a.pdf"}]}}'
    language.update_settings(language="en")
    assert main._tool_activity_label("export_file", {}, envelope) == "File written: a.pdf"
    language.update_settings(language="zh-CN")
    assert main._tool_activity_label("export_file", {}, envelope) == "已生成文件：a.pdf"
    assert main._tool_activity_label("read_document", {"path": "chat_attachments/x.docx"},
                                     '{"success": true, "result": {"path": "chat_attachments/x.docx"}}') == "读取了文件：chat_attachments/x.docx"


def test_runtime_reasons_are_translated_sentence_by_sentence():
    text = ("Specialist reached the configured 12-round tool-call limit without a final answer. "
            "Next attempt: write the deliverables in one complete python_run script, check its output once, then answer.")
    assert translate_sentences(text) == ("Specialist 用完了 12 轮工具调用，还没有给出最终答复。"
                                         "下一次尝试：用一个完整的 python_run 脚本生成交付物，检查一次输出后再答复。")
    mixed = "Specialist model returned an empty response. Some detail we do not know."
    assert translate_sentences(mixed).startswith("Specialist 的模型返回了空内容。")


def test_models_are_told_not_to_mix_languages():
    language.update_settings(language="zh-CN")
    layer = language.output_language_layer()
    assert "Do not mix languages" in layer and "Simplified Chinese" in layer


def test_project_text_follows_the_interface_language_unless_pinned(monkeypatch):
    from backend.services import planner, quick_project
    monkeypatch.delenv("LOCAL_AGENT_PROJECT_TEXT_LANGUAGE", raising=False)
    language.update_settings(language="zh-CN")
    assert quick_project.project_text_language() == "zh"
    assert "in Simplified Chinese" in quick_project.drafter_messages("分析销售数据")[0]["content"]
    assert "plain prose in Simplified Chinese" in planner._in_project_language(planner.THINK_SYSTEM)
    assert "Write in Simplified Chinese;" in planner._in_project_language(planner.BRIEF_SYSTEM)
    language.update_settings(language="en")
    assert planner._in_project_language(planner.THINK_SYSTEM) == planner.THINK_SYSTEM
    monkeypatch.setenv("LOCAL_AGENT_PROJECT_TEXT_LANGUAGE", "en")
    language.update_settings(language="zh-CN")
    assert quick_project.project_text_language() == "en"
    assert "in English" in quick_project.drafter_messages("分析销售数据")[0]["content"]
