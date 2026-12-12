from pathlib import Path

from backend.tools.excel_tools import register_excel_tools
from backend.tools.tool_manager import ToolManager


def test_excel_workbook_create_and_inspect_are_project_scoped(tmp_path):
    manager = ToolManager()
    register_excel_tools(manager, tmp_path, "project-12345678")

    created = manager.execute_result("excel_create_workbook", {
        "filename": "sales_report.xlsx",
        "sheets": [
            {"name": "Raw Data", "headers": ["Order", "Product", "Revenue"], "rows": [[1, "A", 120.0], [2, "B", 80.0]]},
            {"name": "Summary", "headers": ["Metric", "Value"], "rows": [["Total Revenue", 200.0], ["Order Count", 2]]},
        ],
    })

    assert created["success"] is True
    artifact = created["result"]["artifact_path"]
    assert artifact == "workspaces/project-12345678/artifacts/sales_report.xlsx"
    assert (tmp_path / artifact).is_file()

    inspected = manager.execute_result("excel_inspect_workbook", {"filename": "sales_report.xlsx"})
    assert inspected["success"] is True
    assert inspected["result"]["sheet_count"] == 2
    assert [sheet["name"] for sheet in inspected["result"]["sheets"]] == ["Raw Data", "Summary"]
    assert inspected["result"]["sheets"][0]["max_row"] == 3


def test_excel_tool_rejects_path_traversal_and_bad_rows(tmp_path):
    manager = ToolManager()
    register_excel_tools(manager, tmp_path, "project-12345678")

    traversal = manager.execute_result("excel_create_workbook", {
        "filename": "../outside.xlsx",
        "sheets": [{"name": "Data", "headers": ["A"], "rows": [[1]]}],
    })
    assert traversal["success"] is False

    malformed = manager.execute_result("excel_create_workbook", {
        "filename": "bad.xlsx",
        "sheets": [{"name": "Data", "headers": ["A", "B"], "rows": [[1]]}],
    })
    assert malformed["success"] is False


def test_excel_tools_are_not_registered_without_project_scope(tmp_path):
    manager = ToolManager()
    register_excel_tools(manager, tmp_path, None)
    assert manager.names() == []
