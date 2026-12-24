"""Read PDFs: text per page and tables (V2.20.0.0).

QA could not check a PDF deliverable: workspace_read only reads UTF-8 text, so
the QA Agent wrote its own pypdf script, which failed, and every PDF Task was
judged "cannot verify". These two read-only tools give any Agent with file
reading the text, page count, images per page and tables of a PDF.
"""
from __future__ import annotations

import importlib.util
from typing import Any

_PAGE_CHARS = 4000
_TOTAL_CHARS = 14000
_MAX_PAGES = 40
_MAX_TABLES = 10
_TABLE_ROWS = 30
_MAX_BYTES = 100_000_000


def available() -> bool:
    return importlib.util.find_spec("pypdf") is not None


def _pages_wanted(page_count: int, pages: Any) -> list[int]:
    """1-based page numbers to read: all (capped) or the ones asked for."""
    if isinstance(pages, list) and pages:
        wanted = sorted({int(p) for p in pages if str(p).lstrip("-").isdigit() and 1 <= int(p) <= page_count})
        if not wanted:
            raise ValueError(f"No such page; the PDF has {page_count} page(s).")
        return wanted[:_MAX_PAGES]
    return list(range(1, min(page_count, _MAX_PAGES) + 1))


def _open(file_manager: Any, path: str):
    target = file_manager.resolve(path)
    if not target.is_file():
        raise ValueError("File does not exist.")
    if target.suffix.lower() != ".pdf":
        raise ValueError("This is not a .pdf file; use workspace_read for text files.")
    if target.stat().st_size > _MAX_BYTES:
        raise ValueError("PDF exceeds the 100 MB read limit.")
    return target


def read_pdf_text(file_manager: Any, path: str, pages: Any = None) -> dict[str, Any]:
    from pypdf import PdfReader
    target = _open(file_manager, path)
    reader = PdfReader(str(target))
    if reader.is_encrypted:
        try:
            reader.decrypt("")
        except Exception as exc:
            raise ValueError("The PDF is password protected.") from exc
    page_count = len(reader.pages)
    result_pages, total, truncated = [], 0, False
    for number in _pages_wanted(page_count, pages):
        page = reader.pages[number - 1]
        try:
            text = (page.extract_text() or "").strip()
        except Exception as exc:
            text = f"[text could not be read: {type(exc).__name__}]"
        try:
            images = len(page.images)
        except Exception:
            images = None
        if len(text) > _PAGE_CHARS:
            text, truncated = text[:_PAGE_CHARS] + " …", True
        if total + len(text) > _TOTAL_CHARS:
            text, truncated = text[: max(0, _TOTAL_CHARS - total)] + " …", True
        total += len(text)
        result_pages.append({"page": number, "text": text, "images": images})
        if total >= _TOTAL_CHARS:
            break
    metadata = {}
    try:
        info = reader.metadata or {}
        metadata = {key: str(info.get(key)) for key in ("/Title", "/Author") if info.get(key)}
    except Exception:
        pass
    result = {"path": path, "page_count": page_count, "file_size": target.stat().st_size, "pages": result_pages}
    if metadata:
        result["metadata"] = metadata
    shown = sum(len(page["text"]) for page in result_pages)
    if truncated or len(result_pages) < page_count:
        result["complete"] = False
        result["note"] = (f"PARTIAL: {shown} characters shown from {len(result_pages)} of {page_count} page(s); the rest is cut off. "
                          "Pass pages=[n, ...] to read other pages. 只显示了部分文字。")
    elif isinstance(pages, list) and pages:
        result["complete"] = True
        result["total_chars"] = shown
        result["note"] = (f"These are the complete texts of the requested page(s): {shown} characters, nothing cut off. "
                          f"所请求页面的全部文字，共 {shown} 个字符，没有截断。")
    else:
        # V2.21.1.0: a 4B QA read a short report and judged it "truncated".
        result["complete"] = True
        result["total_chars"] = shown
        result["note"] = (f"This is ALL the text of the PDF: {page_count} page(s), {shown} characters in total. Nothing is cut off. "
                          f"这是 PDF 的全部文字，共 {page_count} 页、{shown} 个字符，没有截断。")
    if not any(page["text"] for page in result_pages):
        result["note"] = ("No text layer found: the pages may be images (scanned or charts only). "
                          "Check the images count per page; ocr_extract_text recognises the text of scanned pages.")
    return result


def extract_pdf_tables(file_manager: Any, path: str, pages: Any = None) -> dict[str, Any]:
    target = _open(file_manager, path)
    if importlib.util.find_spec("pdfplumber") is None:
        raise ValueError("pdfplumber is not installed; install it on the Tools page (Python libraries).")
    import pdfplumber
    tables: list[dict[str, Any]] = []
    with pdfplumber.open(str(target)) as pdf:
        page_count = len(pdf.pages)
        for number in _pages_wanted(page_count, pages):
            for index, table in enumerate(pdf.pages[number - 1].extract_tables() or [], 1):
                rows = [[("" if cell is None else str(cell).strip())[:120] for cell in row] for row in table if row]
                if not rows:
                    continue
                tables.append({"page": number, "table": index, "rows": rows[:_TABLE_ROWS], "row_count": len(rows)})
                if len(tables) >= _MAX_TABLES:
                    break
            if len(tables) >= _MAX_TABLES:
                break
    result: dict[str, Any] = {"path": path, "page_count": page_count, "tables": tables}
    if not tables:
        result["note"] = "No ruled tables found; a table drawn as plain text shows up in pdf_read_text instead."
    return result


def register_pdf_tools(manager: Any, file_manager: Any) -> None:
    if not available():
        return
    try:
        from . import catalog
        if catalog.group_status("pdf")[0] == "disabled":
            return
    except Exception:
        pass
    page_schema = {"type": "array", "items": {"type": "integer", "minimum": 1}, "maxItems": _MAX_PAGES,
                   "description": "Optional 1-based page numbers; default all pages (up to 40)."}
    manager.register(
        "pdf_read_text",
        "Read a PDF in the workspace: page count, the text of each page and how many images each page has. "
        "Use it to check a PDF deliverable's sections and numbers. Read-only.",
        {"type": "object", "properties": {"path": {"type": "string"}, "pages": page_schema},
         "required": ["path"], "additionalProperties": False},
        lambda a: read_pdf_text(file_manager, a["path"], a.get("pages")),
    )
    manager.register(
        "pdf_extract_tables",
        "Extract the tables of a PDF in the workspace as rows of cells (up to 10 tables, 30 rows each). Read-only.",
        {"type": "object", "properties": {"path": {"type": "string"}, "pages": page_schema},
         "required": ["path"], "additionalProperties": False},
        lambda a: extract_pdf_tables(file_manager, a["path"], a.get("pages")),
    )
