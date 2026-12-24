"""V2.22.9.0: export_file saves content as any common format, in a Chat and in a Project Task.

The 2026-12-21 test asked a Chat to turn three images into Excel: the Main Agent had no Excel tool, the
delegated Excel Specialist had none either outside a Project (12 rounds, nothing written), and the next
request for a PDF would have failed the same way."""
from __future__ import annotations

import importlib.util

import pytest

from backend import main
from backend.agents import agent_runtime
from backend.agents.agent_registry import AgentDefinition
from backend.tools import file_export as fe

DOC = """# SunArmor 产品数据

## PPF 技术规格
| 参数 | 规格 |
|---|---|
| 厚度 (Thickness) | 7.5mil |
| 价格 | 1,299.50 |

## 优势
- **自修复** 室温自修复
1. 抗黄变
> 注：典型值
"""
SHEETS = [{"name": "PPF", "headers": ["参数", "规格"], "rows": [["厚度", "7.5mil"], ["编号", "0021"], ["数量", "12"]]},
          {"name": "Tint", "headers": ["VLT", "TSER"], "rows": [["35%", "62"]]}]
SLIDES = [{"title": "概览", "bullets": ["要点一", "要点二"], "notes": "讲稿"},
          {"title": "数据", "table": {"headers": ["a", "b"], "rows": [[1, 2]] * 20}}]


class FolderSink:
    def __init__(self, folder):
        self.folder = folder

    def directory(self):
        self.folder.mkdir(exist_ok=True)
        return self.folder

    def publish(self, path):
        return {"filename": path.name}

    def message(self, names):
        return ", ".join(names)


def _installed(fmt):
    return fe.missing_package(fmt) is None


@pytest.mark.parametrize("fmt", list(fe.RENDERERS))
@pytest.mark.parametrize("shape,args", [("document", {"document": DOC, "title": "SunArmor"}),
                                        ("sheets", {"sheets": SHEETS}), ("slides", {"slides": SLIDES})])
def test_every_shape_becomes_every_format_and_is_checked(tmp_path, fmt, shape, args):
    if not _installed(fmt):
        pytest.skip(f"{fe.RENDERERS[fmt].package} not installed")
    result = fe.export_file(FolderSink(tmp_path), {"filename": f"t_{shape}", "format": fmt, **args})
    assert result["format"] == fmt and result["checked"]
    for name in result["checked"]:
        assert (tmp_path / name).is_file() and name.endswith("." + fmt)
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".export-")]


def test_csv_writes_one_file_per_sheet_with_bom(tmp_path):
    result = fe.export_file(FolderSink(tmp_path), {"filename": "data", "format": "csv", "sheets": SHEETS})
    assert sorted(result["checked"]) == ["data_PPF.csv", "data_Tint.csv"]
    assert (tmp_path / "data_PPF.csv").read_bytes().startswith(b"\xef\xbb\xbf")


def test_document_tables_become_excel_sheets_with_numbers(tmp_path):
    pytest.importorskip("openpyxl")
    from openpyxl import load_workbook
    fe.export_file(FolderSink(tmp_path), {"filename": "x", "format": "excel", "document": DOC})
    ws = load_workbook(tmp_path / "x.xlsx")["PPF 技术规格"]
    assert ws["B2"].value == "7.5mil" and ws["B3"].value == 1299.5 and ws["A1"].font.bold


def test_spreadsheet_values_keep_codes_as_text():
    assert fe.spreadsheet_value("1,234") == 1234 and fe.spreadsheet_value("-3.5") == -3.5
    for text in ("0021", "+6421123456", "7.5mil", "35%", "12345678901234567", "1.2.3"):
        assert fe.spreadsheet_value(text) == text


def test_a_spreadsheet_needs_tables_and_rows_must_fit_headers(tmp_path):
    with pytest.raises(ValueError, match="tables"):
        fe.export_file(FolderSink(tmp_path), {"filename": "x", "format": "csv", "document": "just text"})
    with pytest.raises(ValueError, match="3 cells but there are 2 headers"):
        fe.normalise_sheets([{"name": "a", "headers": ["x", "y"], "rows": [[1, 2, 3]]}])
    assert fe.normalise_sheets([{"name": "a", "headers": ["x", "y"], "rows": [[1]]}])[0]["rows"] == [[1, None]]
    names = [s["name"] for s in fe.normalise_sheets([{"name": "a/b", "headers": ["x"]}, {"name": "A/B", "headers": ["x"]}])]
    assert names == ["a b", "A B (2)"]


def test_missing_package_names_what_to_install(tmp_path, monkeypatch):
    real = importlib.util.find_spec
    monkeypatch.setattr(fe.importlib.util, "find_spec", lambda name: None if name == "pptx" else real(name))
    with pytest.raises(ValueError, match="python-pptx"):
        fe.export_file(FolderSink(tmp_path), {"filename": "x", "format": "pptx", "slides": SLIDES})
    assert "pptx needs python-pptx, not installed" in fe.tool_description()
    assert "pptx" not in fe.available_formats()


def test_the_format_the_user_names_wins_and_the_model_chooses_otherwise(tmp_path):
    assert fe.requested_format("做成excel表格") == "xlsx" and fe.requested_format("转成pdf") == "pdf"
    assert fe.requested_format("做个PPT") == "pptx" and fe.requested_format("password reset") is None
    assert fe.requested_format("整理一下") is None
    result = fe.export_file(FolderSink(tmp_path), {"filename": "x", "format": "md", "document": DOC},
                            user_text="转成html网页")
    assert result["format"] == "html"


def test_unknown_format_and_empty_content_are_explained(tmp_path):
    with pytest.raises(ValueError, match="Formats:"):
        fe.export_file(FolderSink(tmp_path), {"filename": "x", "format": "dwg", "document": DOC})
    with pytest.raises(ValueError, match="No content"):
        fe.export_file(FolderSink(tmp_path), {"filename": "x", "format": "pdf"})


def test_chat_sink_registers_downloads_for_the_reply(tmp_path, monkeypatch):
    from backend import workspace_api
    import backend.database as database
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "db.sqlite")
    database.initialize_database()
    monkeypatch.setattr(workspace_api, "WORKSPACE_ROOT", tmp_path / "workspaces")
    sink = fe.ChatSink("chat-1")
    first = fe.export_file(sink, {"filename": "SunArmor guide/../x", "format": "csv", "sheets": SHEETS})
    second = fe.export_file(sink, {"filename": "notes", "format": "md", "document": "hello"})
    assert [f["artifact_name"] for f in first["files"]] == ["x_PPF.csv", "x_Tint.csv"]
    assert "Download button" in second["message"]
    assert len(fe.peek_published("chat-1")) == 3
    published = fe.take_published("chat-1")
    assert [a["artifact_name"] for a in published] == ["x_PPF.csv", "x_Tint.csv", "notes.md"]
    assert all(a["download_url"].startswith("/api/artifacts/") for a in published)
    assert len({a["workspace_id"] for a in published}) == 1 and fe.take_published("chat-1") == []


def test_project_sink_writes_into_the_artifacts_directory(tmp_path):
    result = fe.export_file(fe.ProjectSink(tmp_path, "project-12345678"),
                            {"filename": "report", "format": "txt", "document": DOC})
    assert result["files"][0]["artifact_path"] == "workspaces/project-12345678/artifacts/report.txt"
    assert (tmp_path / "workspaces/project-12345678/artifacts/report.txt").is_file()


def _names(manager):
    return set(manager.names())


def test_a_chat_delegation_gets_export_file_and_the_schema_lists_only_real_tools():
    runtime = agent_runtime.AgentRuntime("http://127.0.0.1:9", "m")
    excel = AgentDefinition("excel_specialist", "Excel", "", "", "m", ("excel_processing", "python_execution"))
    temporary = _names(runtime._tool_manager(excel, None, chat_id="chat-1"))
    assert "export_file" in temporary and not {"excel_create_workbook", "python_run"} & temporary
    project = _names(runtime._tool_manager(excel, "project-12345678", project_task=True, task_id="t1"))
    assert {"export_file", "excel_create_workbook", "python_run"} <= project
    advertised = agent_runtime.tools_in_scope("excel_specialist", ["excel_create_workbook", "python_run", "export_file",
                                                                   "ocr_extract_text"], has_project=False)
    assert advertised == ["export_file", "ocr_extract_text"]
    assert "export_file" not in agent_runtime.tools_in_scope("qa_agent", ["export_file"], has_project=True)
    qa = AgentDefinition("qa_agent", "QA", "", "", "m", ("quality_assurance", "workspace_file_management"))
    assert "export_file" not in _names(runtime._tool_manager(qa, None, chat_id="chat-1"))


def test_the_next_attempt_hint_names_only_tools_the_agent_has():
    assert "python_run" in agent_runtime._next_attempt_hint(None, None, ["python_run", "export_file"])
    hint = agent_runtime._next_attempt_hint(None, None, ["export_file", "ocr_extract_text"])
    assert "export_file" in hint and "python_run" not in hint
    assert "no tool that writes files" in agent_runtime._next_attempt_hint(None, None, ["workspace_read"])


def test_activity_label_for_export_file():
    envelope = '{"success": true, "result": {"files": [{"artifact_name": "a.xlsx"}, {"artifact_name": "b.csv"}]}}'
    assert main._tool_activity_label("export_file", {}, envelope) == "File written: a.xlsx, b.csv"


def test_every_format_the_user_names_is_made_in_one_call_v22901(tmp_path):
    """"识别一下，然后转成PDF和excel" produced one .md: the model chose md and called once."""
    assert fe.named_formats("识别一下，然后转成PDF和excel") == ["pdf", "xlsx"]
    assert fe.named_formats("不要pdf，要excel") == ["xlsx"] and fe.named_formats("excel, not pdf") == ["xlsx"]
    if not (_installed("pdf") and _installed("xlsx")):
        pytest.skip("reportlab/openpyxl not installed")
    result = fe.export_file(FolderSink(tmp_path), {"filename": "SunArmor_Product_Data.md", "format": "md",
                                                   "document": DOC}, user_text="识别一下，然后转成PDF和excel")
    assert result["formats"] == ["pdf", "xlsx"]
    assert sorted(result["checked"]) == ["SunArmor_Product_Data.pdf", "SunArmor_Product_Data.xlsx"]
    assert not (tmp_path / "SunArmor_Product_Data.md").exists()
    chosen = fe.export_file(FolderSink(tmp_path), {"filename": "y", "format": "pdf, csv", "document": DOC})
    assert chosen["formats"] == ["pdf", "csv"]


def test_a_missing_library_skips_only_that_format_v22901(tmp_path, monkeypatch):
    real = importlib.util.find_spec
    monkeypatch.setattr(fe.importlib.util, "find_spec", lambda name: None if name == "pptx" else real(name))
    result = fe.export_file(FolderSink(tmp_path), {"filename": "z", "format": "md", "document": DOC},
                            user_text="出一份 markdown 和 PPT")
    assert result["formats"] == ["md"] and "python-pptx" in result["skipped"]["pptx"]
    assert "Not made" in result["message"]
