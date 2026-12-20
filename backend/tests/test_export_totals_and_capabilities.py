"""Export totals / index sheet (deferred items 1-2) and capability checks (item 3)."""
from __future__ import annotations

import sqlite3

import pytest
from openpyxl import load_workbook

from backend import database
from backend.orchestration.project_orchestrator import normalize_capabilities
from backend.tools.database_export_tools import export_tables_to_excel, list_exportable_tables

PID = "project-0001"


@pytest.fixture()
def db(tmp_path, monkeypatch):
    path = tmp_path / "x.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE sys_project_orchestration_context_entries(id INTEGER)")
    conn.executemany("INSERT INTO sys_project_orchestration_context_entries VALUES(?)", [(i,) for i in range(5)])
    conn.execute("CREATE TABLE sys_project_orchestration_context_events(id INTEGER)")
    conn.executemany("INSERT INTO sys_project_orchestration_context_events VALUES(?)", [(i,) for i in range(3)])
    conn.execute("CREATE TABLE sys_projects(id INTEGER)")
    conn.commit(); conn.close()
    monkeypatch.setattr(database, "DB_PATH", path)
    return tmp_path


def test_export_reports_totals_so_the_model_does_not_add_up(db):
    result = export_tables_to_excel(db, PID, {"filename": "t.xlsx", "name_contains": "sys_"})
    assert (result["table_count"], result["tables_with_rows"], result["rows_written_total"], result["rows_total_all"]) == (3, 2, 8, 8)
    assert result["empty_tables"] == ["sys_projects"] and "do not add numbers up yourself" in result["note"]
    listed = list_exportable_tables({"name_contains": "sys_"})
    assert (listed["rows_total_all"], listed["tables_with_rows"]) == (8, 2)


def test_index_sheet_only_when_names_were_shortened(db):
    result = export_tables_to_excel(db, PID, {"filename": "t.xlsx", "name_contains": "orchestration"})
    workbook = load_workbook(db / "workspaces" / PID / "artifacts" / "t.xlsx")
    assert result["index_sheet"] == "_index" and workbook.sheetnames[0] == "_index"
    rows = list(workbook["_index"].iter_rows(values_only=True))
    assert rows[0] == ("sheet", "table", "rows_written", "rows_total")
    assert ("sys_project_orchestration_conte", "sys_project_orchestration_context_entries", 5, 5) in rows
    assert "sys_project_orchestration_context_events" in result["renamed_sheets"]

    plain = export_tables_to_excel(db, PID, {"filename": "p.xlsx", "tables": ["sys_projects"]})
    assert plain["index_sheet"] is None and load_workbook(db / "workspaces" / PID / "artifacts" / "p.xlsx").sheetnames == ["sys_projects"]
    off = export_tables_to_excel(db, PID, {"filename": "o.xlsx", "name_contains": "orchestration", "index_sheet": "false"})
    assert off["index_sheet"] is None


def test_capabilities_synonyms_corrected_unknown_reported_not_guessed():
    kept, corrected, unknown = normalize_capabilities(["Excel", "python_run", "sqlite3", "data_cleaning", "excel_processing"])
    assert kept == ["excel_processing", "python_execution", "data_cleaning"]
    assert corrected == {"Excel": "excel_processing", "python_run": "python_execution"}
    assert unknown == ["sqlite3"]
    assert normalize_capabilities("database_query, data_export") == (["data_analysis", "data_export"], {"database_query": "data_analysis"}, [])


def test_plan_tool_cleans_capabilities_and_tells_the_main_agent():
    from backend.main import _check_plan_capabilities
    tasks = [{"task_key": "a", "name": "导出", "required_capabilities": ["sqlite3", "excel"]}, {"task_key": "b", "name": "说明"}]
    report = _check_plan_capabilities(tasks)
    assert tasks[0]["required_capabilities"] == ["excel_processing"] and "required_capabilities" not in tasks[1]
    assert report["removed_unknown"] == {"导出": ["sqlite3"]} and "excel_processing" in report["available_capabilities"]
    assert _check_plan_capabilities([{"name": "x", "required_capabilities": ["data_analysis"]}]) is None
