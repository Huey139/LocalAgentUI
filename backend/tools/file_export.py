"""export_file: one tool that saves content as any common file format (V2.22.9.0).

Before, each format had its own path: export_document (Word and Markdown, Chat only), excel_create_workbook
and python_run (Project only). A Specialist delegated from a Chat had no write tool at all, so "turn these
images into Excel" ran 12 rounds and wrote nothing, and the next request for a PDF would have failed the same way.

Now the model writes the content in one of three shapes and names the format; a renderer table turns it into
the file, and every file is opened again before it is reported:

    document  Markdown                              -> md, txt, html, docx, pdf
    sheets    [{name, headers, rows}]               -> xlsx, csv
    slides    [{title, bullets, table?, notes?}]    -> pptx

Any shape goes to any format (a document's | tables | become Excel sheets, a document's headings become
slides, sheets become tables in Word or PDF), so the model never has to know which shape a format "wants".
The format is chosen by the model from the user's words; it is not detected by rules here, except that a
format the user names explicitly wins (the 4B model once saved a .md when the user asked for Word).

A new format is one more entry in RENDERERS. Where the file goes is the caller's OutputSink: a Chat's
temporary workspace (registered as a downloadable Artifact) or a Project Task's artifacts directory.
"""
from __future__ import annotations

import csv
import html
import importlib.util
import json
import re
import shutil
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .document_export import _table_rows, markdown_to_docx, safe_filename

_MAX_CHARS = 200_000
_MAX_SHEETS = 20
_MAX_ROWS = 10_000
_MAX_SLIDES = 60
_SLIDE_BULLETS = 9
_SLIDE_TABLE_ROWS = 12
_CJK = re.compile(r"[\u2e80-\u9fff\uac00-\ud7af\uff00-\uffef]")
_INLINE = re.compile(r"(\*\*[^*\s][^*]*?\*\*|(?<!\*)\*[^*\s][^*]*?\*(?!\*)|`[^`]+`)")


# ---------------------------------------------------------------- content shapes

@dataclass
class Content:
    title: str | None = None
    markdown: str | None = None
    sheets: list[dict[str, Any]] | None = None
    slides: list[dict[str, Any]] | None = None


def _json(value: Any) -> Any:
    """Small models sometimes pass nested values as JSON strings."""
    if isinstance(value, str) and value.strip()[:1] in "[{":
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def _plain(value: Any) -> Any:
    return value if isinstance(value, (str, int, float, bool)) or value is None else str(value)


def _sheet_name(name: Any, index: int, used: set[str]) -> str:
    base = re.sub(r"[\[\]:*?/\\]", " ", str(name or "").strip()).strip("' ")[:31] or f"Sheet{index}"
    candidate, n = base, 2
    while candidate.lower() in used:
        suffix = f" ({n})"
        candidate, n = base[:31 - len(suffix)] + suffix, n + 1
    used.add(candidate.lower())
    return candidate


def _table(headers: Any, rows: Any, label: str) -> tuple[list[Any], list[list[Any]]]:
    headers, rows = _json(headers), _json(rows if rows is not None else [])
    if not isinstance(headers, list) or not headers:
        raise ValueError(f"{label} needs a non-empty headers list.")
    if not isinstance(rows, list) or len(rows) > _MAX_ROWS:
        raise ValueError(f"{label}: rows must be a list of at most {_MAX_ROWS} rows.")
    headers = [str(_plain(h) if h is not None else "") for h in headers]
    clean = []
    for number, row in enumerate(rows, 1):
        row = _json(row)
        if isinstance(row, dict):
            row = [row.get(h) for h in headers]
        if not isinstance(row, (list, tuple)):
            raise ValueError(f"{label}, row {number}: each row must be a list of cell values.")
        if len(row) > len(headers):
            raise ValueError(f"{label}, row {number} has {len(row)} cells but there are {len(headers)} headers; "
                             "add the missing headers or fix the row.")
        clean.append([_plain(v) for v in row] + [None] * (len(headers) - len(row)))
    return headers, clean


def normalise_sheets(raw: Any) -> list[dict[str, Any]]:
    raw = _json(raw)
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list) or not raw:
        raise ValueError("sheets must be a non-empty list of {name, headers, rows}.")
    if len(raw) > _MAX_SHEETS:
        raise ValueError(f"At most {_MAX_SHEETS} sheets.")
    used: set[str] = set()
    sheets = []
    for index, item in enumerate(raw, 1):
        item = _json(item)
        if not isinstance(item, dict):
            raise ValueError("Each sheet must be an object with name, headers and rows.")
        headers, rows = _table(item.get("headers"), item.get("rows"), f"Sheet {index}")
        sheets.append({"name": _sheet_name(item.get("name"), index, used), "headers": headers, "rows": rows})
    return sheets


def normalise_slides(raw: Any) -> list[dict[str, Any]]:
    raw = _json(raw)
    if not isinstance(raw, list) or not raw:
        raise ValueError("slides must be a non-empty list of {title, bullets, table?, notes?}.")
    if len(raw) > _MAX_SLIDES:
        raise ValueError(f"At most {_MAX_SLIDES} slides.")
    slides = []
    for index, item in enumerate(raw, 1):
        item = _json(item)
        if isinstance(item, str):
            item = {"title": f"Slide {index}", "bullets": item}
        if not isinstance(item, dict):
            raise ValueError("Each slide must be an object with a title and bullets.")
        bullets = _json(item.get("bullets") if item.get("bullets") is not None else item.get("points", []))
        if isinstance(bullets, str):
            bullets = [line for line in bullets.splitlines()]
        bullets = [re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", str(b)).strip() for b in (bullets or []) if str(b).strip()]
        table = _json(item.get("table"))
        if table:
            if not isinstance(table, dict):
                raise ValueError(f"Slide {index}: table must be an object with headers and rows.")
            headers, rows = _table(table.get("headers"), table.get("rows"), f"Slide {index} table")
            table = {"headers": headers, "rows": rows}
        slides.append({"title": str(item.get("title") or f"Slide {index}").strip(), "bullets": bullets,
                       "table": table or None, "notes": str(item.get("notes") or "").strip()})
    return slides


def _md_cell(value: Any) -> str:
    return "" if value is None else str(value).replace("|", "/").replace("\n", " ")


def _md_table(headers: list[Any], rows: list[list[Any]]) -> str:
    lines = ["| " + " | ".join(_md_cell(h) for h in headers) + " |", "| " + " | ".join("---" for _ in headers) + " |"]
    lines += ["| " + " | ".join(_md_cell(v) for v in row) + " |" for row in rows]
    return "\n".join(lines)


def sheets_to_markdown(sheets: list[dict[str, Any]]) -> str:
    return "\n\n".join(f"## {sheet['name']}\n\n{_md_table(sheet['headers'], sheet['rows'])}" for sheet in sheets)


def slides_to_markdown(slides: list[dict[str, Any]]) -> str:
    parts = []
    for slide in slides:
        part = [f"## {slide['title']}"] + [f"- {b}" for b in slide["bullets"]]
        if slide.get("table"):
            part.append(_md_table(slide["table"]["headers"], slide["table"]["rows"]))
        parts.append("\n\n".join(part) if slide.get("table") else "\n".join(part))
    return "\n\n".join(parts)


def _heading(line: str) -> tuple[int, str] | None:
    match = re.match(r"^(#{1,6})\s+(.*)$", line.strip())
    return (len(match.group(1)), match.group(2).strip().strip("*").strip()) if match else None


def markdown_to_sheets(markdown: str) -> list[dict[str, Any]]:
    """Every | table | of a document becomes a sheet, named by the heading above it."""
    lines = markdown.replace("\r\n", "\n").split("\n")
    raw, heading, index = [], "", 0
    while index < len(lines):
        found = _heading(lines[index])
        if found:
            heading = found[1]
        if lines[index].strip().startswith("|"):
            block = []
            while index < len(lines) and lines[index].strip().startswith("|"):
                block.append(lines[index])
                index += 1
            rows = _table_rows(block)
            if rows:
                width = max(len(r) for r in rows)
                headers = rows[0] + [f"Column {c + 1}" for c in range(len(rows[0]), width)]
                raw.append({"name": heading or f"Table {len(raw) + 1}", "headers": headers,
                            "rows": [r + [""] * (width - len(r)) for r in rows[1:]]})
            continue
        index += 1
    if not raw:
        raise ValueError("A spreadsheet needs tables: pass sheets=[{name, headers, rows}], or a document whose data "
                         "is in Markdown | tables |.")
    return normalise_sheets(raw)


def markdown_to_slides(markdown: str) -> list[dict[str, Any]]:
    """Each heading starts a slide; its lists and paragraphs become bullets, its first table the slide table."""
    blocks = parse_blocks(markdown)
    slides: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for block in blocks:
        kind = block[0]
        if kind == "heading":
            current = {"title": block[2], "bullets": [], "table": None}
            slides.append(current)
            continue
        if current is None:
            current = {"title": "Overview", "bullets": [], "table": None}
            slides.append(current)
        if kind == "table" and block[1]:
            rows = block[1]
            if current["table"] is None:
                current["table"] = {"headers": rows[0], "rows": rows[1:]}
            else:
                current = {"title": current["title"], "bullets": [], "table": {"headers": rows[0], "rows": rows[1:]}}
                slides.append(current)
        elif kind in {"bullet", "number", "para", "quote"}:
            current["bullets"].append(block[1])
    slides = [s for s in slides if s["bullets"] or s["table"]] or slides
    if not slides:
        raise ValueError("The document is empty.")
    return normalise_slides(slides)


def parse_blocks(markdown: str) -> list[tuple]:
    """("heading", level, text) ("table", rows) ("bullet"|"number"|"quote"|"para", text) ("rule",)."""
    lines = markdown.replace("\r\n", "\n").split("\n")
    blocks: list[tuple] = []
    index = 0
    while index < len(lines):
        stripped = lines[index].strip()
        if not stripped or stripped.startswith("```"):
            index += 1
            continue
        if stripped.startswith("|"):
            block = []
            while index < len(lines) and lines[index].strip().startswith("|"):
                block.append(lines[index])
                index += 1
            rows = _table_rows(block)
            if rows:
                width = max(len(r) for r in rows)
                blocks.append(("table", [r + [""] * (width - len(r)) for r in rows]))
            continue
        heading = _heading(stripped)
        if heading:
            blocks.append(("heading", heading[0], heading[1]))
        elif re.fullmatch(r"[-*_]{3,}", stripped):
            blocks.append(("rule",))
        elif stripped.startswith(">"):
            blocks.append(("quote", re.sub(r"^>\s?", "", stripped)))
        elif re.match(r"^[-*•]\s+", stripped):
            blocks.append(("bullet", re.sub(r"^[-*•]\s+", "", stripped)))
        elif re.match(r"^\d+[.)]\s+", stripped):
            blocks.append(("number", re.sub(r"^\d+[.)]\s+", "", stripped)))
        else:
            blocks.append(("para", stripped))
        index += 1
    return blocks


def as_markdown(content: Content) -> str:
    if content.markdown:
        return content.markdown
    if content.sheets:
        return sheets_to_markdown(content.sheets)
    return slides_to_markdown(content.slides or [])


def as_sheets(content: Content) -> list[dict[str, Any]]:
    if content.sheets:
        return content.sheets
    if content.slides:
        tables = [{"name": s["title"], **s["table"]} for s in content.slides if s.get("table")]
        if tables:
            return normalise_sheets(tables)
    return markdown_to_sheets(as_markdown(content))


def as_slides(content: Content) -> list[dict[str, Any]]:
    if content.slides:
        return content.slides
    if content.sheets:
        return [{"title": s["name"], "bullets": [], "table": {"headers": s["headers"], "rows": s["rows"]}, "notes": ""}
                for s in content.sheets]
    return markdown_to_slides(as_markdown(content))


# ---------------------------------------------------------------- renderers

def _inline_markup(text: str, bold: str, italic: str) -> str:
    """Escape for HTML/ReportLab and turn **bold**, *italic* and `code` into tags."""
    out = []
    for part in _INLINE.split(str(text)):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**") and len(part) > 4:
            out.append(f"<{bold}>{html.escape(part[2:-2], quote=False)}</{bold}>")
        elif part.startswith("`") and part.endswith("`") and len(part) > 2:
            out.append(html.escape(part[1:-1], quote=False))
        elif part.startswith("*") and part.endswith("*") and len(part) > 2:
            out.append(f"<{italic}>{html.escape(part[1:-1], quote=False)}</{italic}>")
        else:
            out.append(html.escape(part, quote=False))
    return "".join(out)


def _strip_inline(text: str) -> str:
    return re.sub(r"\*\*([^*]+)\*\*|(?<!\*)\*([^*\s][^*]*)\*(?!\*)|`([^`]+)`",
                  lambda m: m.group(1) or m.group(2) or m.group(3) or "", str(text))


def _title_needed(content: Content, blocks: list[tuple]) -> str | None:
    title = (content.title or "").strip()
    first = next((b for b in blocks if b[0] == "heading"), None)
    if not title or (blocks and blocks[0][0] == "heading" and first and first[2].strip() == title):
        return None
    return title


def render_md(content: Content, target: Path) -> list[Path]:
    text = as_markdown(content).strip()
    title = _title_needed(content, parse_blocks(text))
    target.write_text((f"# {title}\n\n" if title else "") + text + "\n", encoding="utf-8")
    return [target]


def render_txt(content: Content, target: Path) -> list[Path]:
    blocks = parse_blocks(as_markdown(content))
    lines: list[str] = []
    title = _title_needed(content, blocks)
    if title:
        lines += [title, "=" * min(60, max(len(title), 3)), ""]
    number = 0
    for block in blocks:
        kind = block[0]
        number = number + 1 if kind == "number" else 0
        if kind == "heading":
            text = _strip_inline(block[2])
            lines += ["", text, ("=" if block[1] == 1 else "-") * min(60, max(len(text), 3))]
        elif kind == "table":
            lines += ["\t".join(_strip_inline(c) for c in row) for row in block[1]] + [""]
        elif kind == "bullet":
            lines.append("• " + _strip_inline(block[1]))
        elif kind == "number":
            lines.append(f"{number}. " + _strip_inline(block[1]))
        elif kind == "quote":
            lines.append("    " + _strip_inline(block[1]))
        elif kind == "rule":
            lines.append("")
        else:
            lines += [_strip_inline(block[1]), ""]
    target.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")
    return [target]


_HTML_STYLE = """
body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",Helvetica,Arial,sans-serif;
max-width:960px;margin:40px auto;padding:0 24px;line-height:1.6;color:#1f2328}
h1,h2,h3,h4{line-height:1.3;margin:1.4em 0 .5em}h1{border-bottom:1px solid #d0d7de;padding-bottom:.3em}
table{border-collapse:collapse;margin:1em 0;width:100%}th,td{border:1px solid #d0d7de;padding:6px 10px;text-align:left;vertical-align:top}
th{background:#1F4E78;color:#fff}tr:nth-child(even) td{background:#f6f8fa}
blockquote{margin:1em 0;padding:0 1em;color:#57606a;border-left:4px solid #d0d7de}
"""


def render_html(content: Content, target: Path) -> list[Path]:
    blocks = parse_blocks(as_markdown(content))
    title = _title_needed(content, blocks)
    page_title = content.title or next((b[2] for b in blocks if b[0] == "heading"), target.stem)
    body: list[str] = [f"<h1>{_inline_markup(title, 'strong', 'em')}</h1>"] if title else []
    open_list = ""
    for block in blocks:
        kind = block[0]
        wanted = {"bullet": "ul", "number": "ol"}.get(kind, "")
        if open_list and open_list != wanted:
            body.append(f"</{open_list}>")
            open_list = ""
        if wanted and not open_list:
            body.append(f"<{wanted}>")
            open_list = wanted
        if kind == "heading":
            body.append(f"<h{block[1]}>{_inline_markup(block[2], 'strong', 'em')}</h{block[1]}>")
        elif kind == "table":
            rows = block[1]
            head = "".join(f"<th>{_inline_markup(c, 'strong', 'em')}</th>" for c in rows[0])
            rest = "".join("<tr>" + "".join(f"<td>{_inline_markup(c, 'strong', 'em')}</td>" for c in row) + "</tr>"
                           for row in rows[1:])
            body.append(f"<table><thead><tr>{head}</tr></thead><tbody>{rest}</tbody></table>")
        elif kind in {"bullet", "number"}:
            body.append(f"<li>{_inline_markup(block[1], 'strong', 'em')}</li>")
        elif kind == "quote":
            body.append(f"<blockquote>{_inline_markup(block[1], 'strong', 'em')}</blockquote>")
        elif kind == "rule":
            body.append("<hr>")
        else:
            body.append(f"<p>{_inline_markup(block[1], 'strong', 'em')}</p>")
    if open_list:
        body.append(f"</{open_list}>")
    page = (f'<!DOCTYPE html>\n<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,'
            f'initial-scale=1"><title>{html.escape(_strip_inline(page_title))}</title><style>{_HTML_STYLE}</style>'
            f"</head><body>\n" + "\n".join(body) + "\n</body></html>\n")
    target.write_text(page, encoding="utf-8")
    return [target]


def render_docx(content: Content, target: Path) -> list[Path]:
    markdown_to_docx(as_markdown(content), target, (content.title or "").strip() or None)
    return [target]


def _pdf_fonts(text: str) -> tuple[str, str, bool]:
    """Helvetica for Latin text; the built-in STSong-Light CID font when there is Chinese, Japanese or Korean."""
    if not _CJK.search(text):
        return "Helvetica", "Helvetica-Bold", False
    from reportlab.lib.fonts import addMapping
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    name = "STSong-Light"
    if name not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(UnicodeCIDFont(name))
    for bold in (0, 1):
        for italic in (0, 1):
            addMapping(name, bold, italic, name)
    return name, name, True


def render_pdf(content: Content, target: Path) -> list[Path]:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import HRFlowable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    markdown = as_markdown(content)
    blocks = parse_blocks(markdown)
    if not blocks:
        raise ValueError("The document is empty.")
    regular, bold, cjk = _pdf_fonts(markdown + (content.title or ""))
    wrap = "CJK" if cjk else None
    base = ParagraphStyle("base", fontName=regular, fontSize=10.5, leading=15, spaceAfter=5, wordWrap=wrap)
    sizes = {0: 20, 1: 17, 2: 14.5, 3: 12.5, 4: 11.5, 5: 11, 6: 11}
    headings = {level: ParagraphStyle(f"h{level}", parent=base, fontName=bold, fontSize=size, leading=size * 1.3,
                                      spaceBefore=10 if level else 0, spaceAfter=6)
                for level, size in sizes.items()}
    bullet = ParagraphStyle("bullet", parent=base, leftIndent=14, bulletIndent=3, spaceAfter=2)
    quote = ParagraphStyle("quote", parent=base, leftIndent=14, textColor=colors.HexColor("#57606a"))
    cell = ParagraphStyle("cell", parent=base, fontSize=9.5, leading=12.5, spaceAfter=0)
    head_cell = ParagraphStyle("headcell", parent=cell, fontName=bold, textColor=colors.white)
    width = A4[0] - 36 * mm
    markup = lambda text: _inline_markup(text, "b", "i")  # noqa: E731

    story: list[Any] = []
    title = _title_needed(content, blocks)
    if title:
        story.append(Paragraph(markup(title), headings[0]))
    number = 0
    for block in blocks:
        kind = block[0]
        number = number + 1 if kind == "number" else 0
        if kind == "heading":
            story.append(Paragraph(markup(block[2]), headings[block[1]]))
        elif kind == "table":
            rows = block[1]
            data = [[Paragraph(markup(c), head_cell if r == 0 else cell) for c in row] for r, row in enumerate(rows)]
            table = Table(data, colWidths=[width / len(rows[0])] * len(rows[0]), repeatRows=1)
            table.setStyle(TableStyle([
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#9aa4ae")),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F4E78")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f2f5f8")]),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]))
            story += [Spacer(1, 4), table, Spacer(1, 8)]
        elif kind == "bullet":
            story.append(Paragraph(markup(block[1]), bullet, bulletText="•"))
        elif kind == "number":
            story.append(Paragraph(markup(block[1]), bullet, bulletText=f"{number}."))
        elif kind == "quote":
            story.append(Paragraph(markup(block[1]), quote))
        elif kind == "rule":
            story.append(HRFlowable(width="100%", thickness=0.6, color=colors.HexColor("#c8d0d8"),
                                    spaceBefore=4, spaceAfter=8))
        else:
            story.append(Paragraph(markup(block[1]), base))
    pdf_title = _strip_inline(content.title or next((b[2] for b in blocks if b[0] == "heading"), target.stem))
    document = SimpleDocTemplate(str(target), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
                                 topMargin=18 * mm, bottomMargin=18 * mm, title=pdf_title)
    document.build(story)
    return [target]


_NUMBER = re.compile(r"-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?")


def spreadsheet_value(value: Any) -> Any:
    """Numbers written as text ("1,234.5") become numbers; codes such as "0021", "+64…" or "7.5mil" stay text."""
    if not isinstance(value, str):
        return value
    text = value.strip()
    if not _NUMBER.fullmatch(text) or len(text.replace(",", "").replace("-", "").replace(".", "")) > 15:
        return value
    digits = text.lstrip("-")
    if len(digits) > 1 and digits[0] == "0" and digits[1] != ".":
        return value
    number = float(text.replace(",", ""))
    return int(number) if "." not in text and number.is_integer() else number


def render_xlsx(content: Content, target: Path) -> list[Path]:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    workbook = Workbook()
    workbook.remove(workbook.active)
    for sheet in as_sheets(content):
        ws = workbook.create_sheet(sheet["name"])
        ws.append(sheet["headers"])
        for header in ws[1]:
            header.font = Font(bold=True, color="FFFFFF")
            header.fill = PatternFill("solid", fgColor="1F4E78")
            header.alignment = Alignment(vertical="center", wrap_text=True)
        for row in sheet["rows"]:
            ws.append([spreadsheet_value(v) for v in row])
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        for column in ws.columns:
            longest = max((max((len(line) * (2 if _CJK.search(line) else 1) for line in str(c.value or "").split("\n")),
                                default=0) for c in list(column)[:200]), default=10)
            ws.column_dimensions[get_column_letter(column[0].column)].width = min(48, max(10, longest + 2))
    workbook.save(str(target))
    return [target]


def render_csv(content: Content, target: Path) -> list[Path]:
    """One CSV per sheet (CSV has no sheets). UTF-8 with BOM so Excel shows Chinese correctly."""
    sheets = as_sheets(content)
    written = []
    for sheet in sheets:
        path = target if len(sheets) == 1 else target.with_name(
            safe_filename(f"{target.stem}_{sheet['name']}", "csv"))
        with path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(sheet["headers"])
            writer.writerows([["" if v is None else v for v in row] for row in sheet["rows"]])
        written.append(path)
    return written


def _chunks(items: list[Any], size: int) -> list[list[Any]]:
    return [items[i:i + size] for i in range(0, len(items), size)] or [[]]


def render_pptx(content: Content, target: Path) -> list[Path]:
    from pptx import Presentation
    from pptx.util import Inches, Pt

    presentation = Presentation()
    presentation.slide_width, presentation.slide_height = Inches(13.333), Inches(7.5)
    title_layout, content_layout, title_only = (presentation.slide_layouts[i] for i in (0, 1, 5))
    if content.title:
        slide = presentation.slides.add_slide(title_layout)
        slide.shapes.title.text = content.title
        for placeholder in list(slide.placeholders)[1:]:
            placeholder.element.getparent().remove(placeholder.element)
    for item in as_slides(content):
        # Long lists and tables continue on the next slide instead of running off the page.
        pages: list[tuple[list[str], list[list[Any]] | None]] = [(b, None) for b in _chunks(item["bullets"], _SLIDE_BULLETS)]
        if item.get("table"):
            table_pages = _chunks(item["table"]["rows"], _SLIDE_TABLE_ROWS)
            if pages == [([], None)]:
                pages = []
            pages += [([], rows) for rows in table_pages]
        for page_number, (bullets, rows) in enumerate(pages):
            heading = item["title"] + (" (cont.)" if page_number else "")
            if rows is None:
                slide = presentation.slides.add_slide(content_layout)
                slide.shapes.title.text = heading
                frame = slide.placeholders[1].text_frame
                for index, text in enumerate(bullets):
                    paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
                    paragraph.text = _strip_inline(text)
                    paragraph.font.size = Pt(20 if len(bullets) <= 6 else 16)
            else:
                slide = presentation.slides.add_slide(title_only)
                slide.shapes.title.text = heading
                headers = item["table"]["headers"]
                shape = slide.shapes.add_table(len(rows) + 1, len(headers), Inches(0.6), Inches(1.6),
                                               Inches(12.1), Inches(0.4) * (len(rows) + 1))
                for r, row in enumerate([headers] + rows):
                    for c, value in enumerate(row):
                        cell = shape.table.cell(r, c)
                        cell.text = _strip_inline("" if value is None else str(value))
                        for paragraph in cell.text_frame.paragraphs:
                            paragraph.font.size = Pt(12)
            if item.get("notes") and page_number == 0:
                slide.notes_slide.notes_text_frame.text = item["notes"]
    if not len(presentation.slides):
        raise ValueError("There is nothing to put on the slides.")
    presentation.save(str(target))
    return [target]


# ---------------------------------------------------------------- checks: every file is opened again

def _check_text(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8-sig")
    if not text.strip():
        raise ValueError(f"{path.name} is empty.")
    return {"characters": len(text)}


def _check_docx(path: Path) -> dict[str, Any]:
    from docx import Document
    document = Document(str(path))
    paragraphs = sum(1 for p in document.paragraphs if p.text.strip())
    if not paragraphs and not document.tables:
        raise ValueError(f"{path.name} opened but has no text.")
    return {"paragraphs": paragraphs, "tables": len(document.tables)}


def _check_pdf(path: Path) -> dict[str, Any]:
    if importlib.util.find_spec("pypdf") is not None:
        from pypdf import PdfReader
        pages = len(PdfReader(str(path)).pages)
    elif importlib.util.find_spec("pypdfium2") is not None:
        import pypdfium2 as pdfium
        document = pdfium.PdfDocument(str(path))
        pages = len(document)
        document.close()
    else:
        pages = 1 if path.read_bytes()[:5] == b"%PDF-" else 0
    if pages < 1:
        raise ValueError(f"{path.name} is not a readable PDF.")
    return {"pages": pages}


def _check_xlsx(path: Path) -> dict[str, Any]:
    from openpyxl import load_workbook
    workbook = load_workbook(str(path), read_only=True)
    try:
        sheets = {ws.title: max(0, (ws.max_row or 1) - 1) for ws in workbook.worksheets}
    finally:
        workbook.close()
    if not sheets:
        raise ValueError(f"{path.name} has no sheets.")
    return {"sheets": sheets}


def _check_csv(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.reader(handle))
    if not rows:
        raise ValueError(f"{path.name} is empty.")
    return {"rows": len(rows) - 1, "columns": len(rows[0])}


def _check_pptx(path: Path) -> dict[str, Any]:
    from pptx import Presentation
    slides = len(Presentation(str(path)).slides)
    if slides < 1:
        raise ValueError(f"{path.name} has no slides.")
    return {"slides": slides}


@dataclass(frozen=True)
class Renderer:
    label: str
    render: Callable[[Content, Path], list[Path]]
    check: Callable[[Path], dict[str, Any]]
    module: str | None = None     # import name the renderer needs
    package: str | None = None    # pip name to tell the user


RENDERERS: dict[str, Renderer] = {
    "docx": Renderer("Word", render_docx, _check_docx, "docx", "python-docx"),
    "pdf": Renderer("PDF", render_pdf, _check_pdf, "reportlab", "reportlab"),
    "xlsx": Renderer("Excel", render_xlsx, _check_xlsx, "openpyxl", "openpyxl"),
    "csv": Renderer("CSV", render_csv, _check_csv),
    "pptx": Renderer("PowerPoint", render_pptx, _check_pptx, "pptx", "python-pptx"),
    "md": Renderer("Markdown", render_md, _check_text),
    "html": Renderer("HTML web page", render_html, _check_text),
    "txt": Renderer("plain text", render_txt, _check_text),
}

ALIASES = {"word": "docx", "doc": "docx", "excel": "xlsx", "xls": "xlsx", "markdown": "md", "ppt": "pptx",
           "powerpoint": "pptx", "slides": "pptx", "htm": "html", "web": "html", "text": "txt"}


def missing_package(fmt: str) -> str | None:
    renderer = RENDERERS[fmt]
    if renderer.module and importlib.util.find_spec(renderer.module) is None:
        return renderer.package
    return None


def available_formats() -> list[str]:
    return [fmt for fmt in RENDERERS if not missing_package(fmt)]


# ---------------------------------------------------------------- the format the user names

_FORMAT_WORDS = {
    "docx": r"(?<![a-z])(?:word|docx?)(?![a-z])",
    "xlsx": r"(?<![a-z])(?:excel|xlsx?)(?![a-z])|电子表格",
    "pdf": r"(?<![a-z])pdf(?![a-z])",
    "pptx": r"(?<![a-z])(?:pptx?|powerpoint|keynote)(?![a-z])|幻灯片|演示文稿",
    "csv": r"(?<![a-z])csv(?![a-z])",
    "md": r"(?<![a-z])markdown(?![a-z])|\.md(?![a-z])",
    "html": r"(?<![a-z])html?(?![a-z])|网页",
    "txt": r"(?<![a-z])txt(?![a-z])|纯文本",
}

_FILE_INTENT = re.compile(
    r"文档|文件|表格|导出|另存|保存(?:成|为)|存成|整理成|转成|做成|生成.{0,6}(?:文件|文档|表)|下载|"
    r"\bexport\b|\bdownload\b|save (?:it )?as|as an? (?:file|document|spreadsheet)|\bspreadsheet\b",
    re.IGNORECASE,
)


_NEGATION = re.compile(r"(?:不要|不用|不需要|别|无需|no|not|without|instead of)\s*(?:转成|做成|导出|生成|用|an?)?\s*$")


def named_formats(text: str) -> list[str]:
    """Formats the user named, in the order named; "不要 PDF" / "not pdf" do not count."""
    value = str(text or "").lower()
    found: list[tuple[int, str]] = []
    for fmt, pattern in _FORMAT_WORDS.items():
        for match in re.finditer(pattern, value):
            if not _NEGATION.search(value[max(0, match.start() - 14):match.start()]):
                found.append((match.start(), fmt))
                break
    return [fmt for _, fmt in sorted(found)]


def requested_format(text: str) -> str | None:
    """The first format the user named, or None."""
    found = named_formats(text)
    return found[0] if found else None


def wants_file(text: str) -> bool:
    """Only for the nudge "make the file now, do not ask"; the tool itself is always offered."""
    return bool(named_formats(text) or _FILE_INTENT.search(str(text or "")))


# ---------------------------------------------------------------- where files go

_PUBLISHED: dict[str, list[dict[str, Any]]] = {}
_PUBLISHED_LOCK = threading.Lock()


def peek_published(chat_id: str) -> list[dict[str, Any]]:
    with _PUBLISHED_LOCK:
        return list(_PUBLISHED.get(str(chat_id), []))


def take_published(chat_id: str) -> list[dict[str, Any]]:
    """Artifacts written for this Chat since the last call (by the Main Agent or a delegated Specialist)."""
    with _PUBLISHED_LOCK:
        return _PUBLISHED.pop(str(chat_id), [])


class ChatSink:
    """A Chat's temporary workspace: outputs/ for files the user downloads (each registered as an Artifact with
    a Download button), inputs/ for unpacked archives. V2.22.10.0: one workspace per Chat, reused across turns,
    so "zip everything you made" sees the files of earlier turns."""

    NAMES = ("Chat files", "Chat documents")

    def __init__(self, chat_id: str):
        self.chat_id = str(chat_id)
        self.workspace_id: str | None = None

    def _row(self) -> Any:
        from ..database import connect
        with connect() as conn:
            if self.workspace_id:
                return conn.execute("SELECT workspace_id, root_path FROM sys_workspaces WHERE workspace_id=?",
                                    (self.workspace_id,)).fetchone()
            return conn.execute(
                "SELECT workspace_id, root_path FROM sys_workspaces WHERE chat_id=? AND workspace_type='temporary' "
                f"AND name IN ({','.join('?' for _ in self.NAMES)}) ORDER BY created_at DESC LIMIT 1",
                (self.chat_id, *self.NAMES)).fetchone()

    def existing_root(self) -> Path | None:
        """The Chat's workspace if it already exists; never creates one."""
        row = self._row()
        if not row:
            return None
        self.workspace_id = row["workspace_id"]
        return Path(row["root_path"]).resolve()

    def root(self) -> Path:
        from ..workspace_api import WorkspaceCreate, create_workspace
        root = self.existing_root()
        if root is None:
            created = create_workspace(WorkspaceCreate(workspace_type="temporary", name=self.NAMES[0], chat_id=self.chat_id))
            self.workspace_id = created["workspace_id"]
            root = Path(created["root_path"]).resolve()
        root.mkdir(parents=True, exist_ok=True)
        return root

    def _child(self, name: str) -> Path:
        from ..workspace_api import _safe_child
        root = self.root()
        folder = _safe_child(root, root / name)
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def directory(self) -> Path:
        return self._child("outputs")

    def extract_dir(self) -> Path:
        return self._child("inputs")

    def publish(self, path: Path) -> dict[str, Any]:
        from ..database import connect, now_iso
        from ..workspace_api import ArtifactRegister, register_artifact
        artifact = register_artifact(ArtifactRegister(workspace_id=self.workspace_id, file_path=str(path), status="validated"))
        with connect() as conn:
            conn.execute("UPDATE sys_workspaces SET status='completed',updated_at=? WHERE workspace_id=?",
                         (now_iso(), self.workspace_id))
        with _PUBLISHED_LOCK:
            _PUBLISHED.setdefault(self.chat_id, []).append(
                {key: artifact.get(key) for key in ("artifact_id", "workspace_id", "artifact_name", "artifact_type",
                                                    "file_size", "status", "download_url")})
        return {"artifact_id": artifact.get("artifact_id"), "artifact_name": artifact.get("artifact_name"),
                "file_size": artifact.get("file_size")}

    def message(self, names: list[str]) -> str:
        return (f"{', '.join(names)} written and checked. The reply shows a Download button for each file "
                "automatically; tell the user the file is ready and what it contains. Do not write a download URL.")


class ProjectSink:
    """A Project Task's artifacts directory (the same place python_run and excel_create_workbook write);
    unpacked archives go to artifacts/extracted/."""

    def __init__(self, workspace_root: Path, project_id: str):
        self.workspace_root = Path(workspace_root).resolve()
        self.project_id = project_id

    def directory(self) -> Path:
        from .excel_tools import _safe_project_dir
        return _safe_project_dir(self.workspace_root, self.project_id)

    def root(self) -> Path:
        return self.directory()

    def existing_root(self) -> Path | None:
        return self.directory()

    def extract_dir(self) -> Path:
        folder = self.directory() / "extracted"
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def publish(self, path: Path) -> dict[str, Any]:
        return {"artifact_path": path.relative_to(self.workspace_root).as_posix(), "filename": path.name,
                "file_size": path.stat().st_size}

    def message(self, names: list[str]) -> str:
        return f"{', '.join(names)} written to the Project's artifacts directory and checked."


# ---------------------------------------------------------------- the tool

def _content(args: dict[str, Any], fmt: str) -> Content:
    title = str(args.get("title") or "").strip() or None
    document = args.get("document") if args.get("document") is not None else args.get("content")
    document = str(document).strip() if isinstance(document, str) else None
    sheets, slides = args.get("sheets"), args.get("slides")
    given = [name for name, value in (("document", document), ("sheets", sheets), ("slides", slides)) if value]
    if not given:
        raise ValueError("No content: pass document (Markdown text), sheets ([{name, headers, rows}]) or "
                         "slides ([{title, bullets}]).")
    native = {"xlsx": "sheets", "csv": "sheets", "pptx": "slides"}.get(fmt, "document")
    chosen = native if native in given else given[0]
    if chosen == "document":
        if len(document) > _MAX_CHARS:
            raise ValueError(f"document exceeds {_MAX_CHARS} characters.")
        return Content(title=title, markdown=document)
    if chosen == "sheets":
        return Content(title=title, sheets=normalise_sheets(sheets))
    return Content(title=title, slides=normalise_slides(slides))


def _formats(value: Any) -> list[str]:
    items = _json(value)
    items = items if isinstance(items, list) else re.split(r"[,，/;\s]+|\band\b|和", str(items or ""))
    result = []
    for item in items:
        fmt = str(item or "").strip().lower().lstrip(".")
        fmt = ALIASES.get(fmt, fmt)
        if fmt and fmt not in result:
            result.append(fmt)
    return result


def _missing_note(fmt: str, package: str) -> str:
    return (f"{RENDERERS[fmt].label} ({fmt}) needs the Python package {package}, which is not installed. Tell the "
            f"user to install {package} (Tools → Python → Libraries).")


def export_file(sink: Any, args: dict[str, Any], *, user_text: str = "") -> dict[str, Any]:
    """Every format the user named is made from the same content in this one call (V2.22.9.1: "转成PDF和excel"
    produced a single .md: the model chose the format and called once). Without a named format the model's
    choice is used; it may also list several."""
    named = named_formats(user_text)
    targets = named or _formats(args.get("format"))
    unknown = [fmt for fmt in targets if fmt not in RENDERERS]
    if not targets or unknown:
        raise ValueError(f"Unknown format {', '.join(unknown) or repr(args.get('format'))}. "
                         f"Formats: {', '.join(available_formats())}.")
    skipped = {fmt: _missing_note(fmt, missing_package(fmt)) for fmt in targets if missing_package(fmt)}
    targets = [fmt for fmt in targets if fmt not in skipped]
    if not targets:
        raise ValueError(" ".join(skipped.values()) + f" Formats that work now: {', '.join(available_formats())}.")
    directory = sink.directory()
    staging = directory / f".export-{uuid.uuid4().hex}"
    staging.mkdir()
    checked: dict[str, Any] = {}
    finals: list[Path] = []
    try:
        rendered = []
        for fmt in targets:
            content = _content(args, fmt)
            filename = safe_filename(str(args.get("filename") or content.title or "document"), fmt)
            written = RENDERERS[fmt].render(content, staging / filename)
            checked.update({path.name: RENDERERS[fmt].check(path) for path in written})
            rendered += written
        for path in rendered:
            final = directory / path.name
            path.replace(final)
            finals.append(final)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    files = [sink.publish(path) for path in finals]
    message = sink.message([path.name for path in finals])
    if skipped:
        message += " Not made: " + " ".join(skipped.values())
    return {"format": targets[0], "formats": targets, "files": files, "checked": checked,
            **({"skipped": skipped} if skipped else {}), "message": message}


def tool_description() -> str:
    formats = ", ".join(f"{fmt} ({r.label})" for fmt, r in RENDERERS.items() if not missing_package(fmt))
    missing = [f"{fmt} needs {missing_package(fmt)}, not installed" for fmt in RENDERERS if missing_package(fmt)]
    return (
        "Save content for the user as a file in any common format; the file is opened again to check it before "
        f"this returns. Formats that work now: {formats}." + (f" ({'; '.join(missing)}.)" if missing else "")
        + " Use the format the user asked for; when they ask for several (e.g. PDF and Excel), one call makes all "
        "of them from the same content. Give the complete content in ONE of: document = the whole text in "
        "Markdown (# headings, - lists, | tables |, **bold**), best for Word, PDF, Markdown, HTML and text; "
        "sheets = [{name, headers, rows}], best for Excel and CSV; slides = [{title, bullets, table?, notes?}], best "
        "for PowerPoint. Any shape works for any format (tables in a document become Excel sheets, headings become "
        "slides). Write the content from what you have, for example the recognised text of attached images, in the "
        "language of that source; translate only when the user asks for it. Never invent numbers."
    )


def tool_schema() -> dict[str, Any]:
    table = {"type": "object", "properties": {"headers": {"type": "array", "items": {"type": "string"}},
                                              "rows": {"type": "array", "items": {"type": "array"}}}}
    return {"type": "object", "properties": {
        "filename": {"type": "string", "description": "Short file name without folders, e.g. SunArmor_Product_Data"},
        "format": {"type": "string", "description": "One of: " + ", ".join(RENDERERS)
                   + ". Several formats: comma-separated, e.g. \"pdf,xlsx\"."},
        "title": {"type": "string", "description": "Optional title (top of a document, first slide)"},
        "document": {"type": "string", "description": "The full content in Markdown"},
        "sheets": {"type": "array", "description": "Tables: one object per sheet",
                   "items": {"type": "object", "properties": {"name": {"type": "string"}, **table["properties"]},
                             "required": ["name", "headers", "rows"]}},
        "slides": {"type": "array", "description": "One object per slide",
                   "items": {"type": "object", "properties": {
                       "title": {"type": "string"}, "bullets": {"type": "array", "items": {"type": "string"}},
                       "table": table, "notes": {"type": "string"}}, "required": ["title"]}},
    }, "required": ["filename", "format"]}


def register_export_tool(manager: Any, sink: Any, *, user_text: str = "", note: str = "") -> None:
    manager.register("export_file", tool_description() + (f" {note}" if note else ""), tool_schema(),
                     lambda args: export_file(sink, args, user_text=user_text))
