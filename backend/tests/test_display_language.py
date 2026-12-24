"""Settings → Language: one setting for system messages and model output."""
from __future__ import annotations

import asyncio

import pytest

from backend.core import language
from backend.tests.test_project_outcome_notice import PROJECT_ID, _chat_messages, env  # noqa: F401  (fixture)


@pytest.mark.parametrize("tag,expected", [
    ("zh-CN", "zh-CN"), ("zh-Hans-CN", "zh-CN"), ("zh_TW.UTF-8", "zh-CN"), ("en-US", "en"), ("en_NZ.UTF-8", "en"),
    ("fr-FR", "en"), ("C.UTF-8", None), ("POSIX", None), ("", None), (None, None),
])
def test_normalize_language(tag, expected):
    assert language.normalize_language(tag) == expected


def test_default_follows_system_and_explicit_choice_wins():
    settings = language.get_settings()
    assert settings["language"] == "system" and settings["system_language"] is None
    assert settings["effective_language"] == "en"

    language.update_settings(system_language="zh-Hans-CN")
    assert language.get_settings()["effective_language"] == "zh-CN"
    assert language.current_language("English text") == "zh"

    language.update_settings(language="en")
    assert language.get_settings()["effective_language"] == "en"
    assert language.current_language("中文内容") == "en"

    # A later browser report does not override an explicit choice.
    language.update_settings(system_language="zh-CN")
    assert language.current_language() == "en"

    with pytest.raises(ValueError):
        language.update_settings(language="fr")


def test_without_any_language_setting_english_is_the_default_v22700():
    """V2.22.7.0: the text of a message no longer switches the language; English unless the user chose Chinese."""
    assert language.current_language("生成销售报表") == "en"
    assert language.current_language("make a sales report") == "en"
    assert language.current_language(None, fallback="zh") == "en"
    language.update_settings(language="zh-CN")
    assert language.current_language("make a sales report") == "zh"


def test_backend_locale_is_used_before_the_text(monkeypatch):
    monkeypatch.setattr(language, "_os_language", lambda: "zh-CN")
    assert language.current_language("make a sales report") == "zh"
    assert language.get_settings()["system_language"] == "zh-CN"


def test_every_prompt_profile_carries_the_output_language():
    from backend.prompts.prompt_manager import assemble_minimal_recovery_prompt, assemble_runtime_prompt

    language.update_settings(language="zh-CN")
    profiles = {
        "main": assemble_runtime_prompt(agent_id="main_agent", current_instruction="hello"),
        "planning": assemble_runtime_prompt(agent_id="main_agent", compact_task_planning=True, current_instruction="plan"),
        "specialist": assemble_runtime_prompt(agent_id="data_analyst", compact_specialist=True, current_instruction=None),
        "qa": assemble_runtime_prompt(agent_id="qa_agent", compact_specialist=True, current_instruction=None),
        "recovery": assemble_minimal_recovery_prompt(current_instruction="hello"),
    }
    for name, prompt in profiles.items():
        assert "# Output Language" in prompt, name
        assert "Simplified Chinese" in prompt, name
        # The current request stays last, after the language layer.
        if "# P6" in prompt:
            assert prompt.index("# Output Language") < prompt.index("# P6"), name

    language.update_settings(language="en")
    prompt = assemble_runtime_prompt(agent_id="main_agent", current_instruction="生成销售报表")
    assert "in English" in prompt and "Simplified Chinese" not in prompt


def test_quick_project_card_follows_the_setting_not_the_request_text():
    from backend.services import quick_project

    language.update_settings(language="en")
    draft = quick_project.extract_draft("新建项目：销售报表。目标是生成 sales_report.xlsx，包含按地区汇总")
    assert draft["lang"] == "en"
    assert [a["label"] for a in quick_project.card_actions(draft)] == ["Confirm and start", "Edit checklist", "Discard draft"]
    # Parsing still understands the Chinese request.
    assert draft["deliverables"] == ["sales_report.xlsx"]

    # Switching while the card is pending re-renders it in the new language.
    language.update_settings(language="zh-CN")
    chat = {quick_project.DRAFT_KEY: {**draft, "status": "awaiting_confirmation"}}
    outcome = quick_project.handle_turn(chat, "R1 改为 按月汇总")
    assert outcome.draft["lang"] == "zh"
    assert quick_project.card_actions(outcome.draft)[0]["label"] == "确认开始"


def test_project_notice_follows_the_setting(env):  # noqa: F811
    orchestrator, _state = env
    language.update_settings(language="en")  # the project name and request are Chinese
    asyncio.run(orchestrator._run_execution_worker(PROJECT_ID))
    notice = next(m for m in _chat_messages() if m["metadata"].get("notice_kind") == "completed")
    assert "is complete" in notice["content"] and "QA passed" in notice["content"]
    assert notice["metadata"]["ui_actions"][0]["label"] == "Save as Playbook"


def test_ui_settings_api(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from backend import database, main

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "api.db")
    monkeypatch.setenv("AGENT_WORKSPACE", str(tmp_path / "ws"))
    database.initialize_database()
    client = TestClient(main.app)

    assert client.get("/api/ui-settings").json()["language"] == "system"
    reported = client.patch("/api/ui-settings", json={"system_language": "zh-Hans-CN"}).json()
    assert reported["system_language"] == "zh-CN" and reported["effective_language"] == "zh-CN"
    chosen = client.patch("/api/ui-settings", json={"language": "en"}).json()
    assert chosen["language"] == "en" and chosen["effective_language"] == "en"
    assert client.patch("/api/ui-settings", json={"language": "de"}).status_code == 400


def test_time_zone_follows_the_browser_can_be_set_and_reaches_the_main_agent():
    from backend.context.context_manager import build_session_context
    from backend.prompts.prompt_manager import assemble_runtime_prompt

    assert language.get_settings()["effective_timezone"] is None
    language.update_settings(system_timezone="Pacific/Auckland")
    assert language.get_settings()["effective_timezone"] == "Pacific/Auckland"
    assert language.local_now().utcoffset().total_seconds() in (12 * 3600, 13 * 3600)

    language.update_settings(timezone="Asia/Shanghai")
    session = build_session_context(conversation_id="c1", model="m")
    assert session["timezone_name"] == "Asia/Shanghai" and session["current_datetime_local"].endswith("+08:00")
    with pytest.raises(ValueError):
        language.update_settings(timezone="Mars/Olympus")
    language.update_settings(system_timezone="Not/AZone")  # ignored, not stored
    assert language.get_settings()["system_timezone"] == "Pacific/Auckland"

    prompt = assemble_runtime_prompt(agent_id="main_agent", session_context=session, current_instruction="今天天气怎么样")
    assert "Timezone=Asia/Shanghai" in prompt and "Location=not set; ask the user" in prompt
    language.update_settings(location="  Auckland,   New Zealand ")
    session = build_session_context(conversation_id="c1", model="m")
    prompt = assemble_runtime_prompt(agent_id="main_agent", session_context=session, current_instruction="x")
    assert "Location=Auckland, New Zealand" in prompt


def test_source_content_keeps_its_language_and_is_translated_only_on_request_v22902():
    """English OCR text came back as a Chinese Word document when only "转成word格式" was asked."""
    from backend.core.language import output_language_layer
    from backend.tools import file_export, ocr_tools
    layer = output_language_layer()
    assert "Write your own words for the user" in layer
    assert "keeps the language it is written in" in layer and "recognised text (OCR)" in layer
    assert "only when the user asks for a translation" in layer
    assert "in the language of that source" in file_export.tool_description()
    assert "keeps the recognised text's language" in ocr_tools.ATTACHMENT_NOTE
