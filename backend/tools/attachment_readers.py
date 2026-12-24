"""Reading files of any common type for the model: the input side of export_file (V2.22.10.0).

Before, an attachment reached the model only if it was plain text (cut at 12,000 characters without a word) or
an image/PDF (OCR, cut at 14,000 characters without a word). A Word, Excel or PowerPoint file, or a ZIP, was
stored and never read.

Now every type has a reader in READERS that turns it into text the model can use (Markdown headings and
| tables |), and long content follows one rule everywhere:

    the turn gets an overview line and the beginning, within a budget shared by all attached files;
    whatever is not shown is said ("first 8,000 of 41,500 characters, part 1 of 6");
    the rest is read on demand with read_document(path, part).

A new type is one more reader. A ZIP is unpacked safely (archive_tools) and its files go through the same table.
"""
from __future__ import annotations

import csv
import html
import importlib.util
import io
import re
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

PART_CHARS = 8000
CONTEXT_TOTAL_CHARS = 30000
CONTEXT_FILE_MIN = 3000
CONTEXT_FILE_MAX = 12000
MAX_SHEET_ROWS = 5000
_MAX_BYTES = 100 * 1024 * 1024

TEXT_SUFFIXES = {".txt", ".md", ".markdown", ".py", ".json", ".yaml", ".yml", ".toml", ".log", ".xml", ".ini",
                 ".cfg", ".sql", ".js", ".jsx", ".ts", ".tsx", ".css", ".sh", ".rst", ".tex", ".r", ".ipynb"}


@dataclass
class Reading:
    label: str
    text: str
    overview: str
    notes: list[str] = field(default_factory=list)


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).replace("|", "/").replace("\r", " ").replace("\n", " ").strip()


def _pipe_table(rows: list[list[Any]]) -> str:
    if not rows:
        return ""
    width = max(len(row) for row in rows)
    rows = [list(row) + [""] * (width - len(row)) for row in rows]
    lines = ["| " + " | ".join(_cell(v) for v in rows[0]) + " |", "| " + " | ".join("---" for _ in range(width)) + " |"]
    lines += ["| " + " | ".join(_cell(v) for v in row) + " |" for row in rows[1:]]
    return "\n".join(lines)


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


# ---------------------------------------------------------------- readers

def read_text(path: Path) -> Reading:
    text = _decode(path.read_bytes())
    return Reading("text file", text, f"text file, {len(text.splitlines()):,} lines")


def read_html(path: Path) -> Reading:
    raw = _decode(path.read_bytes())
    raw = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", "", raw)
    raw = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</h[1-6]>|</li>|</tr>", "\n", raw)
    raw = re.sub(r"(?i)</t[dh]>", " | ", raw)
    text = html.unescape(re.sub(r"<[^>]+>", "", raw))
    text = re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n\n", text)).strip()
    return Reading("web page", text, f"web page, {len(text):,} characters of text")


def read_csv(path: Path) -> Reading:
    text = _decode(path.read_bytes())
    dialect = "excel-tab" if path.suffix.lower() == ".tsv" else "excel"
    rows = list(csv.reader(io.StringIO(text), dialect=dialect))
    columns = len(rows[0]) if rows else 0
    return Reading("table (CSV)", _pipe_table(rows), f"CSV table, {max(0, len(rows) - 1):,} rows × {columns} columns")


def read_docx(path: Path) -> Reading:
    from docx import Document
    from docx.oxml.ns import qn
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    document = Document(str(path))
    lines: list[str] = []
    paragraphs = tables = 0
    for child in document.element.body.iterchildren():
        if child.tag == qn("w:p"):
            paragraph = Paragraph(child, document)
            text = paragraph.text.strip()
            if not text:
                continue
            paragraphs += 1
            style = (paragraph.style.name if paragraph.style is not None else "") or ""
            level = re.match(r"(?:Heading|标题)\s*(\d)", style)
            if style == "Title":
                lines.append(f"# {text}")
            elif level:
                lines.append("#" * min(6, max(1, int(level.group(1)))) + f" {text}")
            elif "List" in style or "列表" in style:
                lines.append(f"- {text}")
            else:
                lines.append(text)
        elif child.tag == qn("w:tbl"):
            table = Table(child, document)
            tables += 1
            rows = [[cell.text for cell in row.cells] for row in table.rows]
            lines.append(_pipe_table(rows))
    text = "\n\n".join(lines)
    return Reading("Word document", text, f"Word document, {paragraphs:,} paragraphs, {tables} tables")


def read_xlsx(path: Path) -> Reading:
    from openpyxl import load_workbook
    workbook = load_workbook(str(path), read_only=True, data_only=True)
    parts, summary, notes = [], [], []
    try:
        for ws in workbook.worksheets:
            rows: list[list[Any]] = []
            total = 0
            for row in ws.iter_rows(values_only=True):
                total += 1
                if total <= MAX_SHEET_ROWS + 1:
                    rows.append(list(row))
            while rows and all(v is None or str(v).strip() == "" for v in rows[-1]):
                rows.pop()
            width = max((max((i + 1 for i, v in enumerate(r) if v not in (None, "")), default=0) for r in rows), default=0)
            rows = [r[:width] for r in rows]
            summary.append(f"{ws.title} ({max(0, len(rows) - 1):,} rows × {width} columns)")
            body = _pipe_table(rows) if rows else "(empty sheet)"
            if total > MAX_SHEET_ROWS + 1:
                notes.append(f"Sheet {ws.title}: only the first {MAX_SHEET_ROWS:,} of {total - 1:,} rows are read; "
                             "use python_run for the whole sheet.")
            parts.append(f"## Sheet: {ws.title}\n\n{body}")
    finally:
        workbook.close()
    return Reading("Excel workbook", "\n\n".join(parts),
                   f"Excel workbook, {len(summary)} sheets: " + "; ".join(summary), notes)


def read_pptx(path: Path) -> Reading:
    from pptx import Presentation
    presentation = Presentation(str(path))
    parts = []
    for number, slide in enumerate(presentation.slides, 1):
        title = slide.shapes.title.text.strip() if slide.shapes.title is not None and slide.shapes.title.has_text_frame else ""
        lines = [f"## Slide {number}" + (f": {title}" if title else "")]
        for shape in slide.shapes:
            if shape == slide.shapes.title:
                continue
            if getattr(shape, "has_table", False) and shape.has_table:
                lines.append(_pipe_table([[cell.text for cell in row.cells] for row in shape.table.rows]))
            elif getattr(shape, "has_text_frame", False) and shape.has_text_frame:
                for paragraph in shape.text_frame.paragraphs:
                    text = "".join(run.text for run in paragraph.runs).strip()
                    if text:
                        lines.append(("  " * paragraph.level) + f"- {text}")
        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                lines.append(f"Notes: {notes}")
        parts.append("\n".join(lines))
    return Reading("PowerPoint presentation", "\n\n".join(parts),
                   f"PowerPoint presentation, {len(presentation.slides)} slides")


def read_visual(path: Path, pages: list[int] | None = None) -> Reading:
    """Images and PDFs: text layer or OCR (ocr_tools), every page up to its limit, with what was not read said."""
    from . import ocr_tools
    if path.suffix.lower() == ".pdf" and not ocr_tools.available():
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        pages = [(page.extract_text() or "").strip() for page in reader.pages]
        text = "\n\n".join(f"[page {i}]\n{t}" for i, t in enumerate(pages, 1) if t)
        notes = [] if text else ["The PDF has no text layer; OCR (macOS) is needed to read scanned pages."]
        return Reading("PDF", text, f"PDF, {len(pages)} pages (text layer)", notes)
    result = ocr_tools.recognise_file(path, pages)
    pages = result["pages"]
    text = "\n\n".join(f"[page {p['page']}]\n{p.get('text', '')}" if result["page_count"] > 1 else p.get("text", "")
                       for p in pages).strip()
    notes = []
    if result["page_count"] > len(pages):
        first, last = (pages[0]["page"], pages[-1]["page"]) if pages else (1, 0)
        note = f"Pages {first}–{last} of {result['page_count']} were read"
        if last < result["page_count"]:
            note += f"; read more with read_document(path, pages=[{last + 1}, {last + 2}, …]) (up to 20 at a time)"
        notes.append(note + ".")
    label = "PDF" if result["kind"] == "pdf" else "image"
    source = "OCR" if any(p["source"] == "ocr" for p in pages) else "text layer"
    return Reading(label, text, f"{label}, {result['page_count']} page(s), {result['char_count']:,} characters ({source})", notes)


def read_zip(path: Path) -> Reading:
    from .archive_tools import list_archive, manifest_lines, _human
    listing = list_archive(path)
    lines = manifest_lines(listing["files"])
    if listing["skipped"]:
        lines.append("Skipped (not unpacked): " + "; ".join(f"{s['name']} ({s['reason']})" for s in listing["skipped"][:20]))
    return Reading("ZIP archive", "\n".join(lines),
                   f"ZIP archive, {len(listing['files'])} files, {_human(listing['total_bytes'])} unpacked")


@dataclass(frozen=True)
class Reader:
    read: Callable[[Path], Reading]
    module: str | None = None
    package: str | None = None


READERS: dict[str, Reader] = {
    **{suffix: Reader(read_text) for suffix in TEXT_SUFFIXES},
    ".html": Reader(read_html), ".htm": Reader(read_html),
    ".csv": Reader(read_csv), ".tsv": Reader(read_csv),
    ".docx": Reader(read_docx, "docx", "python-docx"),
    ".xlsx": Reader(read_xlsx, "openpyxl", "openpyxl"), ".xlsm": Reader(read_xlsx, "openpyxl", "openpyxl"),
    ".pptx": Reader(read_pptx, "pptx", "python-pptx"),
    ".pdf": Reader(read_visual, "pypdf", "pypdf"),
    ".zip": Reader(read_zip),
}


VISUAL = Reader(read_visual)


def reader_for(path: Path | str) -> Reader | None:
    from . import ocr_tools
    suffix = Path(str(path)).suffix.lower()
    if suffix in READERS:
        return READERS[suffix]
    if ocr_tools.is_visual(path) and ocr_tools.available():
        return VISUAL
    return None


def readable(path: Path | str) -> bool:
    reader = reader_for(path)
    return reader is not None and (reader.module is None or importlib.util.find_spec(reader.module) is not None)


_CACHE: "OrderedDict[tuple, Reading]" = OrderedDict()
_CACHE_LOCK = threading.Lock()


def read(path: Path, pages: list[int] | None = None) -> Reading:
    path = Path(path)
    if not path.is_file():
        raise ValueError(f"{path.name} does not exist.")
    if path.stat().st_size > _MAX_BYTES:
        raise ValueError(f"{path.name} is larger than 100 MB; it is not read whole.")
    reader = reader_for(path)
    if reader is None:
        raise ValueError(f"{path.suffix or path.name} files cannot be read as text.")
    if reader.module and importlib.util.find_spec(reader.module) is None:
        raise ValueError(f"Reading {path.suffix} files needs the Python package {reader.package}; tell the user to "
                         f"install it (Tools → Python → Libraries).")
    stat = path.stat()
    pages = sorted({int(p) for p in pages if str(p).isdigit() and int(p) >= 1}) if pages else None
    key = (str(path.resolve()), stat.st_mtime_ns, stat.st_size, tuple(pages or ()))
    with _CACHE_LOCK:
        if key in _CACHE:
            _CACHE.move_to_end(key)
            return _CACHE[key]
    try:
        reading = reader.read(path, pages) if pages and reader.read is read_visual else reader.read(path)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"{path.name} could not be read ({type(exc).__name__}: {exc}).") from exc
    with _CACHE_LOCK:
        _CACHE[key] = reading
        while len(_CACHE) > 64:
            _CACHE.popitem(last=False)
    return reading


def split_parts(text: str, size: int = PART_CHARS) -> list[str]:
    """Pieces of about `size` characters, cut at a line break where there is one."""
    parts, start = [], 0
    while start < len(text):
        end = min(len(text), start + size)
        if end < len(text):
            cut = text.rfind("\n", start + size // 2, end)
            end = cut + 1 if cut > 0 else end
        parts.append(text[start:end])
        start = end
    return parts or [""]


# ---------------------------------------------------------------- what the model sees

def context_budget(file_count: int) -> int:
    return max(CONTEXT_FILE_MIN, min(CONTEXT_FILE_MAX, CONTEXT_TOTAL_CHARS // max(1, file_count)))


def preview(reading: Reading, display: str, budget: int) -> str:
    """Overview, the beginning within the budget, and what was left out."""
    text = reading.text.strip()
    head = f"({reading.overview})"
    if not text:
        return head + "\n[No text in this file.]" + "".join(f"\n[{note}]" for note in reading.notes)
    parts = split_parts(text, max(1000, budget))
    shown = parts[0]
    body = head + "\n" + shown.rstrip()
    if len(parts) > 1:
        body += (f"\n[Shown here: the first {len(shown):,} of {len(text):,} characters. The rest is not in this "
                 f"message: read it with read_document(path=\"{display}\", part=2) and so on "
                 f"({len(split_parts(text)):,} parts of {PART_CHARS:,} characters in all).]")
    for note in reading.notes:
        body += f"\n[{note}]"
    return body


def context_for_file(path: Path, display: str, budget: int, *,
                     extract: Callable[[Path], dict[str, Any]] | None = None,
                     display_of: Callable[[Path], str] | None = None) -> str:
    """Text standing in for an attached file in a chat turn. A ZIP is unpacked (when `extract` is given) and its
    files listed, with the beginning of the first readable ones."""
    path = Path(path)
    if path.suffix.lower() == ".zip" and extract is not None:
        from .archive_tools import _human, manifest_lines
        result = extract(path)
        folder = Path(result["folder"])
        shown_folder = display_of(folder) if display_of else folder.name
        lines = [f"(ZIP archive, {len(result['files'])} files, {_human(result['total_bytes'])}; unpacked to "
                 f"{shown_folder}/)"]
        lines += manifest_lines(result["files"], prefix=f"{shown_folder}/", limit=100)
        if result["skipped"]:
            lines.append("Skipped for safety: " + "; ".join(f"{s['name']} ({s['reason']})" for s in result["skipped"][:20]))
        used = sum(len(line) for line in lines)
        previews = 0
        for item in result["files"]:
            inner = folder / item["name"]
            remaining = budget - used
            if previews >= 5 or remaining < 800:
                break
            if inner.suffix.lower() == ".zip" or not readable(inner) or reader_for(inner) is VISUAL:
                continue
            try:
                block = preview(read(inner), f"{shown_folder}/{item['name']}", min(remaining - 200, max(1500, budget // 4)))
            except ValueError:
                continue
            lines.append(f"\n--- {shown_folder}/{item['name']} ---\n{block}")
            used += len(lines[-1])
            previews += 1
        lines.append(f"[Read any file listed above with read_document(path=\"{shown_folder}/<name>\"). Images are "
                     "read with OCR when opened. Archives inside stay packed; unpack one with archive_extract.]")
        return "\n".join(lines)
    return preview(read(path), display, budget)


def read_document(scope: Any, args: dict[str, Any]) -> dict[str, Any]:
    path = scope.resolve(str(args.get("path") or ""))
    pages = args.get("pages") if isinstance(args.get("pages"), list) else None
    reading = read(path, pages)
    parts = split_parts(reading.text.strip())
    try:
        part = max(1, int(args.get("part") or 1))
    except (TypeError, ValueError):
        part = 1
    if part > len(parts):
        raise ValueError(f"There are only {len(parts)} parts.")
    response: dict[str, Any] = {"path": scope.display(path), "type": reading.label, "overview": reading.overview,
                                "part": part, "part_count": len(parts), "text": parts[part - 1]}
    if part < len(parts):
        response["next"] = f"read_document(path=\"{scope.display(path)}\", part={part + 1})"
    if reading.notes:
        response["notes"] = reading.notes
    if path.suffix.lower() == ".zip":
        response["note"] = "This lists the archive; unpack it with archive_extract to read the files inside."
    return response


def register_read_tool(manager: Any, scope: Any) -> None:
    manager.register(
        "read_document",
        "Read a file as text: Word, Excel (every sheet as a table), PowerPoint (slide by slide), PDF, images (OCR), "
        "CSV, web pages and text files; a .zip shows its file list. Long files come in parts of about 8,000 "
        "characters: part=1 first, then the part the result names in 'next'. Use the paths shown to you.",
        {"type": "object", "properties": {"path": {"type": "string"},
                                          "part": {"type": "integer", "minimum": 1, "description": "Default 1"},
                                          "pages": {"type": "array", "items": {"type": "integer"},
                                                    "description": "PDF pages to read (up to 20), e.g. [21, 22]"}},
         "required": ["path"]},
        lambda args: read_document(scope, args),
    )
