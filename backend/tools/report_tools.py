"""report_build: turn Markdown text plus chart images into a PDF or HTML report (V2.22.0.1).

Small models could not build a PDF with a chart: pypdf cannot draw, PyMuPDF is not
installed, and hand-written PDF bytes are fragile. The Specialist now saves its charts
as PNG with python_run, writes the report text as Markdown and calls this tool.

Supported Markdown: # / ## / ### headings, paragraphs, "- " bullets, "1. " numbered
items, **bold**, ![caption](chart.png) images, pipe tables, and [[table: file.csv]] to
insert the first rows of a CSV. Chinese text works in both formats.
"""
from __future__ import annotations

import base64
import csv
import html
import re
from pathlib import Path
from typing import Any

_IMAGE_RE = re.compile(r"^!\[(?P<caption>[^\]]*)\]\((?P<path>[^)\s]+)\)\s*$")
_CSV_TABLE_RE = re.compile(r"^\[\[\s*table\s*:\s*(?P<path>[^\]\s]+)\s*(?:\|\s*(?P<rows>\d+))?\s*\]\]\s*$", re.I)
_NUMBERED_RE = re.compile(r"^\d+[.)]\s+")
_MAX_TABLE_ROWS = 40


def _clean_name(root: Path, name: str) -> Path:
    text = str(name or "").strip().replace("\\", "/")
    for prefix in ("artifacts/",):
        if text.startswith(prefix):
            text = text[len(prefix):]
    text = re.sub(r"^workspaces/[^/]+/artifacts/", "", text)
    target = (root / text).resolve()
    if root.resolve() not in target.parents and target != root.resolve():
        raise ValueError(f"{name} is outside the project's artifacts folder.")
    return target


def parse_markdown(text: str) -> list[dict[str, Any]]:
    """Blocks: heading(level,text) / para(text) / bullets(items, numbered) / image(path, caption)
    / table(rows) / csv_table(path, rows)."""
    blocks: list[dict[str, Any]] = []
    lines = str(text or "").replace("\r\n", "\n").split("\n")
    paragraph: list[str] = []

    def flush() -> None:
        if paragraph:
            blocks.append({"kind": "para", "text": " ".join(part.strip() for part in paragraph)})
            paragraph.clear()

    index = 0
    while index < len(lines):
        line = lines[index].rstrip()
        stripped = line.strip()
        if not stripped:
            flush()
        elif stripped.startswith("#"):
            flush()
            level = min(len(stripped) - len(stripped.lstrip("#")), 3)
            blocks.append({"kind": "heading", "level": level, "text": stripped.lstrip("#").strip()})
        elif _IMAGE_RE.match(stripped):
            flush()
            match = _IMAGE_RE.match(stripped)
            blocks.append({"kind": "image", "path": match.group("path"), "caption": match.group("caption")})
        elif _CSV_TABLE_RE.match(stripped):
            flush()
            match = _CSV_TABLE_RE.match(stripped)
            blocks.append({"kind": "csv_table", "path": match.group("path"), "rows": int(match.group("rows") or 20)})
        elif stripped.startswith("|"):
            flush()
            rows = []
            while index < len(lines) and lines[index].strip().startswith("|"):
                cells = [cell.strip() for cell in lines[index].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{2,}:?", cell) for cell in cells if cell):
                    rows.append(cells)
                index += 1
            blocks.append({"kind": "table", "rows": rows})
            continue
        elif stripped.startswith(("- ", "* ")) or _NUMBERED_RE.match(stripped):
            flush()
            numbered = bool(_NUMBERED_RE.match(stripped))
            items = []
            while index < len(lines):
                item = lines[index].strip()
                if numbered and _NUMBERED_RE.match(item):
                    items.append(_NUMBERED_RE.sub("", item))
                elif not numbered and item.startswith(("- ", "* ")):
                    items.append(item[2:].strip())
                else:
                    break
                index += 1
            blocks.append({"kind": "bullets", "items": items, "numbered": numbered})
            continue
        else:
            paragraph.append(stripped)
        index += 1
    flush()
    return blocks


def _csv_rows(path: Path, limit: int) -> list[list[str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = []
        for number, row in enumerate(csv.reader(handle)):
            if number > min(limit, _MAX_TABLE_ROWS):
                break
            rows.append(row)
    return rows


def _resolve_blocks(root: Path, blocks: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    problems: list[str] = []
    for block in blocks:
        if block["kind"] in {"image", "csv_table"}:
            try:
                target = _clean_name(root, block["path"])
            except ValueError as exc:
                problems.append(str(exc))
                continue
            if not target.is_file():
                problems.append(f"{block['path']} does not exist in artifacts/ (save it first, e.g. fig.savefig('artifacts/{Path(block['path']).name}', dpi=150)).")
                continue
            block["file"] = target
            if block["kind"] == "image" and target.suffix.lower() not in {".png", ".jpg", ".jpeg"}:
                problems.append(f"{block['path']}: images must be PNG or JPG.")
            if block["kind"] == "csv_table":
                block["kind"], block["rows"] = "table", _csv_rows(target, block["rows"])
    return blocks, problems


def _inline_html(text: str) -> str:
    return re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", html.escape(text))


def write_html(path: Path, title: str, blocks: list[dict[str, Any]]) -> int:
    parts = [f"<!DOCTYPE html><html lang=\"zh\"><head><meta charset=\"utf-8\"><title>{html.escape(title)}</title>"
             "<style>body{font-family:-apple-system,'PingFang SC','Microsoft YaHei',sans-serif;max-width:860px;margin:32px auto;"
             "line-height:1.6;color:#222;padding:0 16px}img{max-width:100%}table{border-collapse:collapse;margin:12px 0}"
             "td,th{border:1px solid #ccc;padding:4px 8px}th{background:#f3f3f3}figcaption{color:#666;font-size:13px}</style>"
             f"</head><body><h1>{html.escape(title)}</h1>"]
    images = 0
    for block in blocks:
        kind = block["kind"]
        if kind == "heading":
            level = min(block["level"] + 1, 4)
            parts.append(f"<h{level}>{_inline_html(block['text'])}</h{level}>")
        elif kind == "para":
            parts.append(f"<p>{_inline_html(block['text'])}</p>")
        elif kind == "bullets":
            tag = "ol" if block["numbered"] else "ul"
            parts.append(f"<{tag}>" + "".join(f"<li>{_inline_html(item)}</li>" for item in block["items"]) + f"</{tag}>")
        elif kind == "image" and block.get("file"):
            mime = "png" if block["file"].suffix.lower() == ".png" else "jpeg"
            data = base64.b64encode(block["file"].read_bytes()).decode()
            parts.append(f"<figure><img src=\"data:image/{mime};base64,{data}\" alt=\"{html.escape(block['caption'])}\">"
                         f"<figcaption>{html.escape(block['caption'])}</figcaption></figure>")
            images += 1
        elif kind == "table" and block.get("rows"):
            head, *body = block["rows"]
            parts.append("<table><tr>" + "".join(f"<th>{html.escape(cell)}</th>" for cell in head) + "</tr>"
                         + "".join("<tr>" + "".join(f"<td>{html.escape(cell)}</td>" for cell in row) + "</tr>" for row in body) + "</table>")
    parts.append("</body></html>")
    path.write_text("".join(parts), encoding="utf-8")
    return images


# TrueType fonts with Chinese glyphs, embedded so every viewer shows the text. Fonts with
# PostScript outlines (PingFang, Hiragino, Noto CJK .otf) cannot be embedded by reportlab.
_FONT_CANDIDATES = (
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/Library/Fonts/Arial Unicode.ttf",
    "/System/Library/Fonts/STHeiti Light.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/simsun.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/arphic/uming.ttc",
)


def _cjk_font(pdfmetrics, cid_font) -> str:
    import os
    from reportlab.pdfbase.ttfonts import TTFont
    if "ReportCJK" in pdfmetrics.getRegisteredFontNames():
        return "ReportCJK"
    candidates = [os.environ.get("REPORT_FONT_PATH", "")] + list(_FONT_CANDIDATES)
    for candidate in candidates:
        if not candidate or not Path(candidate).is_file():
            continue
        try:
            pdfmetrics.registerFont(TTFont("ReportCJK", candidate, subfontIndex=0))
            return "ReportCJK"
        except Exception:
            continue
    # Last resort: a standard CID font; Acrobat and macOS Preview show it, some viewers do not.
    try:
        pdfmetrics.getFont("STSong-Light")
    except KeyError:
        pdfmetrics.registerFont(cid_font("STSong-Light"))
    return "STSong-Light"


def write_pdf(path: Path, title: str, blocks: list[dict[str, Any]]) -> int:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import cm
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.platypus import Image, ListFlowable, ListItem, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    font = _cjk_font(pdfmetrics, UnicodeCIDFont)
    base = getSampleStyleSheet()
    styles = {
        "title": ParagraphStyle("t", parent=base["Title"], fontName=font, fontSize=20, leading=26),
        1: ParagraphStyle("h1", parent=base["Heading1"], fontName=font, fontSize=16, leading=22),
        2: ParagraphStyle("h2", parent=base["Heading2"], fontName=font, fontSize=13.5, leading=19),
        3: ParagraphStyle("h3", parent=base["Heading3"], fontName=font, fontSize=12, leading=17),
        "body": ParagraphStyle("b", parent=base["BodyText"], fontName=font, fontSize=10.5, leading=16, wordWrap="CJK"),
        "caption": ParagraphStyle("c", parent=base["BodyText"], fontName=font, fontSize=9, leading=13,
                                  textColor=colors.grey, alignment=1),
        "cell": ParagraphStyle("cell", parent=base["BodyText"], fontName=font, fontSize=8.5, leading=11, wordWrap="CJK"),
    }

    def rich(text: str) -> str:
        return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", html.escape(text))

    width = A4[0] - 4 * cm
    story: list[Any] = [Paragraph(rich(title), styles["title"]), Spacer(1, 8)]
    images = 0
    for block in blocks:
        kind = block["kind"]
        if kind == "heading":
            story.append(Paragraph(rich(block["text"]), styles[block["level"]]))
        elif kind == "para":
            story.append(Paragraph(rich(block["text"]), styles["body"]))
            story.append(Spacer(1, 4))
        elif kind == "bullets":
            story.append(ListFlowable([ListItem(Paragraph(rich(item), styles["body"])) for item in block["items"]],
                                      bulletType="1" if block["numbered"] else "bullet", leftIndent=14, bulletFontName=font))
        elif kind == "image" and block.get("file"):
            reader = ImageReader(str(block["file"]))
            pixel_width, pixel_height = reader.getSize()
            draw_width = min(width, pixel_width * 0.75)
            draw_height = draw_width * pixel_height / pixel_width
            if draw_height > 17 * cm:
                draw_height, draw_width = 17 * cm, 17 * cm * pixel_width / pixel_height
            story.append(Spacer(1, 6))
            story.append(Image(str(block["file"]), width=draw_width, height=draw_height))
            if block["caption"]:
                story.append(Paragraph(rich(block["caption"]), styles["caption"]))
            story.append(Spacer(1, 8))
            images += 1
        elif kind == "table" and block.get("rows"):
            columns = max(len(row) for row in block["rows"])
            rows = [[Paragraph(rich(cell), styles["cell"]) for cell in row + [""] * (columns - len(row))] for row in block["rows"]]
            table = Table(rows, colWidths=[width / columns] * columns, repeatRows=1)
            table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
                                       ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f0f0f0")),
                                       ("VALIGN", (0, 0), (-1, -1), "TOP")]))
            story.extend([table, Spacer(1, 8)])
    SimpleDocTemplate(str(path), pagesize=A4, leftMargin=2 * cm, rightMargin=2 * cm, topMargin=2 * cm, bottomMargin=2 * cm,
                      title=title).build(story)
    return images


def build_report(root: Path, output: str, title: str, markdown: str) -> dict[str, Any]:
    target = _clean_name(root, output)
    suffix = target.suffix.lower()
    if suffix not in {".pdf", ".html", ".htm", ".md"}:
        return {"success": False, "error": f"report_build writes .pdf, .html or .md, not {suffix or 'a file without a suffix'}. "
                "For Excel use the Excel tools; for Word, write a .pdf or .html report unless the Task asks for .docx."}
    blocks = parse_markdown(markdown)
    if not any(block["kind"] in {"para", "bullets", "table", "csv_table"} for block in blocks):
        return {"success": False, "error": "markdown has no report text. Write the sections as Markdown: '## heading', paragraphs, '- ' bullets, ![caption](chart.png)."}
    blocks, problems = _resolve_blocks(root, blocks)
    if problems:
        return {"success": False, "error": "; ".join(problems),
                "next_step": "Save each chart as PNG in artifacts/ with python_run first, then call report_build again with the same markdown."}
    target.parent.mkdir(parents=True, exist_ok=True)
    if suffix == ".md":
        target.write_text(f"# {title}\n\n{markdown.strip()}\n", encoding="utf-8")
        images = sum(1 for block in blocks if block["kind"] == "image")
    elif suffix == ".pdf":
        images = write_pdf(target, title, blocks)
    else:
        images = write_html(target, title, blocks)
    headings = [block["text"] for block in blocks if block["kind"] == "heading"]
    return {"success": True, "file": f"artifacts/{target.relative_to(root.resolve()).as_posix()}", "images": images,
            "sections": headings, "bytes": target.stat().st_size,
            "next_step": "Check it with run_task_checks (if available), then answer."}


def register_report_tools(manager: Any, root: Path | Any) -> None:
    """root: the artifacts folder, or a function returning it (resolved on first use, so
    registering the tool creates no folder)."""
    def report_build(args: dict[str, Any]) -> dict[str, Any]:
        try:
            folder = root() if callable(root) else root
            return build_report(folder, str(args.get("output") or ""), str(args.get("title") or "报告"), str(args.get("markdown") or ""))
        except Exception as exc:
            return {"success": False, "error": f"{type(exc).__name__}: {exc}"}

    manager.register(
        "report_build",
        "Build a PDF or HTML report from Markdown text and chart images. First save charts as PNG with python_run "
        "(fig.savefig('artifacts/chart.png', dpi=150)). Then pass the report as Markdown: '## heading', paragraphs, "
        "'- ' bullets, '1. ' steps, **bold**, ![caption](chart.png) for a chart, pipe tables, or [[table: file.csv]] "
        "to insert a CSV's first rows. Chinese works. Use this instead of building PDFs with pypdf/reportlab/fitz code.",
        {"type": "object", "properties": {
            "output": {"type": "string", "description": "File to write in artifacts/, e.g. sales_report.pdf or report.html"},
            "title": {"type": "string", "description": "Report title"},
            "markdown": {"type": "string", "description": "The whole report body as Markdown, with numbers copied from the result files"},
        }, "required": ["output", "markdown"], "additionalProperties": False},
        report_build,
    )
