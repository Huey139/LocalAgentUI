"""V2.20.0.0: PDFs can be read (text, images, tables), so QA can check a PDF deliverable."""
from __future__ import annotations

import json

import pytest

from backend.tools import file_management_tools, pdf_tools
from backend.tools.tool_manager import ToolManager


def _make_pdf(path):
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Table, TableStyle
    styles = getSampleStyleSheet()
    table = Table([["Feature", "Coefficient"], ["quantity", "190.61"], ["unit_price_nzd", "234.76"]])
    table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, "black")]))
    SimpleDocTemplate(str(path), pagesize=A4).build([
        Paragraph("1. Summary", styles["Heading1"]),
        Paragraph("The 2026-11 forecast is 13839.35 NZD.", styles["Normal"]),
        PageBreak(),
        Paragraph("3. Key drivers", styles["Heading1"]),
        table,
    ])


@pytest.fixture()
def tools(tmp_path):
    folder = tmp_path / "artifacts"
    folder.mkdir()
    _make_pdf(folder / "sales_analysis_report.pdf")
    (folder / "notes.txt").write_text("plain")
    manager = ToolManager()
    file_management_tools.register_file_tools(manager, file_management_tools.WorkspaceFileManager(folder, tmp_path / "state"), allow_write=False)

    def call(name, args):
        raw = json.loads(manager.execute(name, args))
        return raw.get("result", raw) if isinstance(raw.get("result"), dict) else raw
    return call


def test_text_and_page_count(tools):
    result = tools("pdf_read_text", {"path": "sales_analysis_report.pdf"})
    assert result["page_count"] == 2
    assert "1. Summary" in result["pages"][0]["text"] and "13839.35 NZD" in result["pages"][0]["text"]
    assert "Key drivers" in result["pages"][1]["text"]
    only_second = tools("pdf_read_text", {"path": "sales_analysis_report.pdf", "pages": [2]})
    assert [page["page"] for page in only_second["pages"]] == [2]


def test_tables(tools):
    result = tools("pdf_extract_tables", {"path": "sales_analysis_report.pdf"})
    assert result["tables"][0]["page"] == 2
    assert result["tables"][0]["rows"] == [["Feature", "Coefficient"], ["quantity", "190.61"], ["unit_price_nzd", "234.76"]]


def test_errors_are_plain(tools):
    assert "not a .pdf" in json.dumps(tools("pdf_read_text", {"path": "notes.txt"}))
    assert "does not exist" in json.dumps(tools("pdf_read_text", {"path": "missing.pdf"}))
    assert "No such page" in json.dumps(tools("pdf_read_text", {"path": "sales_analysis_report.pdf", "pages": [9]}))


def test_workspace_read_points_to_the_pdf_tools(tools):
    assert "pdf_read_text" in json.dumps(tools("workspace_read", {"path": "sales_analysis_report.pdf"}))


def test_the_pdf_group_is_no_longer_planned():
    from backend.tools import catalog
    assert catalog.group_status("pdf")[0] == "ready" and pdf_tools.available()
