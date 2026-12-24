"""V2.22.10.0: ZIP archives (safe unpacking, packing, a Project's deliverables in one ZIP) and reading Word,
Excel, PowerPoint, web pages and ZIPs as text, with long content shown in part and the rest read on demand."""
from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from backend import main
from backend.agents import agent_runtime
from backend.agents.agent_registry import AgentDefinition
from backend.tools import archive_tools as at
from backend.tools import attachment_readers as ar
from backend.tools.file_access import FileScope


class Sink:
    def __init__(self, root: Path):
        self.root_dir = root

    def directory(self):
        folder = self.root_dir / "outputs"
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def extract_dir(self):
        folder = self.root_dir / "inputs"
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def existing_root(self):
        return self.root_dir

    def publish(self, path):
        return {"artifact_name": path.name}

    def message(self, names):
        return ", ".join(names)


def _scope(tmp_path):
    uploads = tmp_path / "chat_attachments"
    uploads.mkdir(exist_ok=True)
    sink = Sink(tmp_path / "ws")
    return FileScope([("chat_attachments", lambda: uploads), ("chat-files", sink.existing_root)], sink), uploads


def _zip(path: Path, entries: dict[str, bytes], **kwargs) -> Path:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return path


# ---------------------------------------------------------------- unpacking

def test_unpacking_skips_unsafe_entries_and_junk(tmp_path):
    source = tmp_path / "in.zip"
    with zipfile.ZipFile(source, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("报告/说明.txt", "你好")
        archive.writestr("data/a.csv", "x,y\n1,2\n")
        archive.writestr("../escape.txt", "no")
        archive.writestr("/etc/passwd", "no")
        archive.writestr("C:/Windows/x.txt", "no")
        archive.writestr("__MACOSX/._a.csv", "junk")
        archive.writestr(".DS_Store", "junk")
        link = zipfile.ZipInfo("link")
        link.external_attr = (0o120777 << 16)
        archive.writestr(link, "/etc/passwd")
        archive.writestr("bomb.bin", b"\0" * (5 * 1024 * 1024))
    result = at.safe_extract(source, tmp_path / "out")
    names = sorted(item["name"] for item in result["files"])
    assert names == ["data/a.csv", "报告/说明.txt"]
    reasons = {item["name"]: item["reason"] for item in result["skipped"]}
    assert reasons["../escape.txt"] == "unsafe path" and reasons["link"] == "symbolic link"
    assert "zip bomb" in reasons["bomb.bin"]
    folder = Path(result["folder"])
    assert (folder / "报告" / "说明.txt").read_text(encoding="utf-8") == "你好"
    assert not (tmp_path / "escape.txt").exists() and not list((tmp_path / "out").glob(".unzip-*"))
    assert at.safe_extract(source, tmp_path / "out")["folder"] == result["folder"]  # unpacked once


def test_total_size_is_counted_while_writing(tmp_path, monkeypatch):
    source = _zip(tmp_path / "big.zip", {"a.txt": b"a" * 4000, "b.txt": b"b" * 4000})
    monkeypatch.setattr(at, "MAX_TOTAL_BYTES", 5000)
    with pytest.raises(ValueError, match="unpacks to more than"):
        at.safe_extract(source, tmp_path / "out")
    assert not [p for p in (tmp_path / "out").iterdir()]


def test_names_written_without_the_utf8_flag_are_decoded():
    info = zipfile.ZipInfo("x")
    info.filename = "销售数据.xlsx".encode("gbk").decode("cp437")
    info.flag_bits = 0
    assert at.entry_name(info) == "销售数据.xlsx"
    info.filename = "报告.docx".encode("utf-8").decode("cp437")
    assert at.entry_name(info) == "报告.docx"


def test_password_protected_and_broken_archives_are_explained(tmp_path):
    broken = tmp_path / "x.zip"
    broken.write_bytes(b"not a zip")
    with pytest.raises(ValueError, match="not a valid ZIP"):
        at.safe_extract(broken, tmp_path / "out")
    locked = tmp_path / "locked.zip"
    _zip(locked, {"secret.txt": b"x"})
    data = bytearray(locked.read_bytes())  # zipfile cannot write encrypted entries: set the flag bit by hand
    data[data.index(b"PK\x03\x04") + 6] |= 0x1
    data[data.index(b"PK\x01\x02") + 8] |= 0x1
    locked.write_bytes(bytes(data))
    with pytest.raises(ValueError, match="password-protected"):
        at.safe_extract(locked, tmp_path / "out")


def test_names_that_differ_only_in_case_do_not_overwrite(tmp_path):
    source = _zip(tmp_path / "c.zip", {"Report.txt": b"1", "report.txt": b"2"})
    names = sorted(item["name"] for item in at.safe_extract(source, tmp_path / "out")["files"])
    assert names == ["Report.txt", "report (2).txt"]


# ---------------------------------------------------------------- packing

def test_archive_create_packs_everything_made_so_far_or_the_named_files(tmp_path):
    scope, uploads = _scope(tmp_path)
    outputs = scope.sink.directory()
    (outputs / "报告.pdf").write_bytes(b"%PDF-1.4")
    (outputs / "data.xlsx").write_bytes(b"x")
    (outputs / ".hidden").write_text("x")
    everything = at.archive_create(scope, {"filename": "全部文件"})
    assert sorted(everything["files"]) == ["data.xlsx", "报告.pdf"]
    with zipfile.ZipFile(outputs / "全部文件.zip") as archive:
        assert sorted(archive.namelist()) == ["data.xlsx", "报告.pdf"]
        assert all(info.flag_bits & 0x800 for info in archive.infolist() if not info.filename.isascii())
    (uploads / "a.txt").write_text("a")
    named = at.archive_create(scope, {"filename": "two", "files": ["chat_attachments/a.txt", "chat-files/outputs/data.xlsx"]})
    assert sorted(named["files"]) == ["a.txt", "data.xlsx"]
    again = at.archive_create(scope, {"filename": "again"})
    assert "全部文件.zip" not in again["files"] and "two.zip" not in again["files"]


def test_archive_extract_tool_lists_paths_the_model_can_read(tmp_path):
    scope, uploads = _scope(tmp_path)
    _zip(uploads / "data.zip", {"sales.csv": b"month,amount\n1,10\n", "notes/readme.md": b"# Hi"})
    result = at.archive_extract(scope, {"path": "chat_attachments/data.zip"})
    assert result["folder"].startswith("chat-files/inputs/data-") and result["file_count"] == 2
    read = ar.read_document(scope, {"path": f"{result['folder']}/sales.csv"})
    assert "| month | amount |" in read["text"]
    with pytest.raises(ValueError, match="not found"):
        scope.resolve("chat_attachments/../../etc/passwd")


# ---------------------------------------------------------------- reading

def test_word_excel_powerpoint_and_web_pages_are_read_as_text(tmp_path):
    docx = pytest.importorskip("docx")
    from openpyxl import Workbook
    document = docx.Document()
    document.add_heading("Product Guide", level=1)
    document.add_paragraph("Clear series film.")
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text, table.cell(0, 1).text, table.cell(1, 0).text, table.cell(1, 1).text = "Item", "Value", "Thickness", "7.5mil"
    document.save(tmp_path / "g.docx")
    word = ar.read(tmp_path / "g.docx")
    assert "# Product Guide" in word.text and "| Thickness | 7.5mil |" in word.text and "1 tables" in word.overview

    workbook = Workbook()
    ws = workbook.active
    ws.title = "Sales"
    ws.append(["Month", "Amount"])
    ws.append(["2024-11", 2701.07])
    workbook.save(tmp_path / "s.xlsx")
    excel = ar.read(tmp_path / "s.xlsx")
    assert "## Sheet: Sales" in excel.text and "| 2024-11 | 2701.07 |" in excel.text and "1 rows × 2 columns" in excel.overview

    if ar.readable(tmp_path / "x.pptx"):
        from pptx import Presentation
        presentation = Presentation()
        slide = presentation.slides.add_slide(presentation.slide_layouts[1])
        slide.shapes.title.text = "Overview"
        slide.placeholders[1].text_frame.text = "Point one"
        presentation.save(tmp_path / "d.pptx")
        slides = ar.read(tmp_path / "d.pptx")
        assert "## Slide 1: Overview" in slides.text and "- Point one" in slides.text

    (tmp_path / "p.html").write_text("<html><style>x{}</style><h1>Title</h1><p>A &amp; B</p></html>", encoding="utf-8")
    page = ar.read(tmp_path / "p.html")
    assert "Title" in page.text and "A & B" in page.text and "x{}" not in page.text
    (tmp_path / "gbk.txt").write_bytes("中文内容".encode("gbk"))
    assert ar.read(tmp_path / "gbk.txt").text == "中文内容"


def test_long_content_says_what_was_left_out_and_reads_on_in_parts(tmp_path):
    scope, uploads = _scope(tmp_path)
    (uploads / "long.md").write_text("\n".join(f"line {n} " + "x" * 60 for n in range(800)), encoding="utf-8")
    shown = ar.context_for_file(uploads / "long.md", "chat_attachments/long.md", 3000)
    assert "Shown here: the first" in shown and 'read_document(path="chat_attachments/long.md", part=2)' in shown
    first = ar.read_document(scope, {"path": "chat_attachments/long.md"})
    assert first["part"] == 1 and first["part_count"] > 3 and first["next"].endswith("part=2)")
    last = ar.read_document(scope, {"path": "chat_attachments/long.md", "part": first["part_count"]})
    assert "next" not in last and "line 799" in last["text"]
    assert "".join(ar.split_parts("a\n" * 9000)) == "a\n" * 9000


def test_an_attached_zip_is_unpacked_and_its_files_previewed(tmp_path):
    scope, uploads = _scope(tmp_path)
    _zip(uploads / "pack.zip", {"a.md": b"# Alpha\ncontent A", "b.csv": b"k,v\n1,2\n", "inner.zip": b"PK"})
    text = ar.context_for_file(uploads / "pack.zip", "chat_attachments/pack.zip", 8000,
                               extract=lambda p: at.safe_extract(p, scope.extract_dir()), display_of=scope.display)
    assert "ZIP archive, 3 files" in text and "chat-files/inputs/pack-" in text
    assert "content A" in text and "| k | v |" in text and "archive_extract" in text


def test_attachments_of_these_types_are_eligible():
    for name in ("a.docx", "a.xlsx", "a.zip", "a.html", "a.md"):
        assert main._context_eligible(Path(__file__).parent / name) is True
    assert main._context_eligible(Path("a.exe")) is False


def test_tools_per_scope():
    runtime = agent_runtime.AgentRuntime("http://127.0.0.1:9", "m")
    excel = AgentDefinition("excel_specialist", "Excel", "", "", "m", ("excel_processing",))
    names = set(runtime._tool_manager(excel, None, chat_id="chat-1").names())
    assert {"read_document", "archive_extract", "archive_create", "export_file"} <= names
    project = set(runtime._tool_manager(excel, "project-12345678", project_task=True, task_id="t").names())
    assert {"read_document", "archive_extract", "archive_create"} <= project
    qa = AgentDefinition("qa_agent", "QA", "", "", "m", ("quality_assurance", "workspace_file_management"))
    qa_names = set(runtime._tool_manager(qa, "project-12345678", project_task=True, task_id="t").names())
    assert "read_document" in qa_names and not {"archive_create", "archive_extract", "export_file"} & qa_names


def test_project_deliverables_download_as_one_zip(tmp_path, monkeypatch):
    import backend.database as database
    from backend.orchestration import project_orchestrator as po
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "db.sqlite")
    database.initialize_database()
    stamp = database.now_iso()
    with database.connect() as conn:
        conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES('proj-0001','咖啡 Sales',?,?)", (stamp, stamp))
    artifacts = tmp_path / "artifacts"
    (artifacts / "charts").mkdir(parents=True)
    (artifacts / "report.pdf").write_bytes(b"%PDF")
    (artifacts / "charts" / "m.png").write_bytes(b"png")
    (artifacts / "extracted").mkdir()
    (artifacts / "extracted" / "input.csv").write_text("x")
    monkeypatch.setattr(po, "_project_artifact_dir", lambda project_id: artifacts)
    response = po.download_project_artifacts("proj-0001")
    with zipfile.ZipFile(response.path) as archive:
        assert sorted(archive.namelist()) == ["charts/m.png", "report.pdf"]
    assert "_deliverables.zip" in response.headers["content-disposition"]
    Path(response.path).unlink()
