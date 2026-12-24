"""V2.22.8.0: the three checks the system now makes itself (handoff section 6, item 1)."""
from __future__ import annotations

import asyncio
from pathlib import Path

from backend.orchestration import completion_checks as cc
from backend.orchestration.deliverable_checks import deliverable_text
from backend.orchestration.project_orchestrator import _parse_qa_decision


def test_acceptance_draft_is_parsed_and_needs_two_criteria():
    async def model(system, user):
        assert "orders.csv" in user and "CHECK CATALOGUE" in user
        return '```json\n{"criteria": ["monthly totals add up to the orders.csv total", "12 months"], "checks": []}\n```'

    drafted = asyncio.run(cc.draft_acceptance(model, "Monthly sales", ["orders.csv: 1200 rows"], "row_count ..."))
    assert drafted["criteria"][1] == "12 months" and drafted["checks"] == []
    assert cc.parse_acceptance('{"criteria": ["only one"]}') == {}
    assert cc.parse_acceptance("no json here") == {}
    assert "propose_acceptance" in cc.drafted_acceptance_note(drafted["criteria"], zh=True)


def test_report_numbers_missing_from_the_data_are_listed(tmp_path):
    (tmp_path / "monthly.csv").write_text("month,total\n2025-01,1234.5\n2025-02,980.25\n", encoding="utf-8")
    (tmp_path / "report.html").write_text(
        "<style>.a{font-size:14px;width:640px}</style><p>January sales were 1234.5 and February 980.25; "
        "the total for 2025-03-01 was 4521.75.</p>", encoding="utf-8")
    (tmp_path / "notes.md").write_text("January: 1,234.5", encoding="utf-8")
    found = cc.report_numbers_not_in_data(tmp_path, ["report.html", "notes.md", "monthly.csv"], [], deliverable_text)
    assert found == {"report.html": ["4521.75"]}


def test_report_numbers_also_accept_code_computed_facts(tmp_path):
    (tmp_path / "orders.csv").write_text("id,amount\n1,10.5\n2,20.25\n", encoding="utf-8")
    (tmp_path / "summary.md").write_text("Total revenue: 30.75", encoding="utf-8")
    assert cc.report_numbers_not_in_data(tmp_path, ["summary.md"], ["orders.csv amount total 30.75"], deliverable_text) == {}


def test_parser_keeps_evidence_file_and_location():
    qa = _parse_qa_decision('{"decision": "pass", "summary": "ok", "requirement_results": ['
                            '{"code": "R1", "result": "pass", "note": "n", "evidence_file": "monthly.csv", "location": "rows 1-12"}]}')
    assert qa["requirement_results"][0]["evidence_file"] == "monthly.csv"
    assert qa["requirement_results"][0]["location"] == "rows 1-12"


def test_final_qa_pass_without_evidence_is_checked_again():
    qa = {"decision": "pass", "summary": "all good", "findings": [], "requirement_results": [
        {"code": "R1", "result": "pass", "note": "", "evidence_file": "monthly.csv", "location": "column total"},
        {"code": "R2", "result": "pass", "note": "chart ok"},
        {"code": "R3", "result": "pass", "note": "", "evidence_file": "ghost.png", "location": "page 1"},
    ]}
    result = cc.enforce_requirement_evidence(qa, ["monthly.csv", "report.pdf"], zh=False)
    assert result["decision"] == "blocked"
    assert [item["result"] for item in result["requirement_results"]] == ["pass", "unverified", "unverified"]
    assert "ghost.png does not exist" in result["summary"]


def test_final_qa_with_evidence_is_unchanged_and_fail_stays_fail():
    good = {"decision": "pass", "summary": "ok", "requirement_results": [
        {"code": "R1", "result": "pass", "note": "", "evidence_file": "artifacts/Monthly.CSV", "location": "rows 1-12"}]}
    assert cc.enforce_requirement_evidence(good, ["monthly.csv"], zh=True)["decision"] == "pass"
    failed = {"decision": "fail", "summary": "R2 missing", "findings": ["R2: no chart"], "requirement_results": [
        {"code": "R1", "result": "pass", "note": ""}, {"code": "R2", "result": "fail", "note": "no chart"}]}
    result = cc.enforce_requirement_evidence(failed, ["monthly.csv"], zh=True)
    assert result["decision"] == "fail" and "R1: 没有写依据文件和位置" in result["findings"]


def test_system_drafted_acceptance_is_saved_and_failure_never_blocks(monkeypatch, tmp_path):
    from backend.orchestration import project_orchestrator as po
    saved = {}

    def fake_store(project_id, task_id, criteria, checks, *, source):
        saved.update(criteria=criteria, source=source)
        return [], []

    monkeypatch.setattr("backend.tools.task_check_tools.store_acceptance", fake_store)
    monkeypatch.setattr(po, "_project_is_chinese", lambda project_id: False)

    async def good(model, system, user):
        return '{"criteria": ["a is right", "b is right"], "checks": []}'

    monkeypatch.setattr(po, "_call_acceptance_draft", good)
    note = asyncio.run(po._system_drafted_acceptance("p", "t", "m", "Task text", ["facts"]))
    assert "drafted by the system" in note and saved == {"criteria": ["a is right", "b is right"], "source": "system"}

    async def broken(model, system, user):
        raise ConnectionError("model busy")

    monkeypatch.setattr(po, "_call_acceptance_draft", broken)
    assert asyncio.run(po._system_drafted_acceptance("p", "t", "m", "Task text", [])) == ""
