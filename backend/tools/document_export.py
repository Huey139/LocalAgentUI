"""Markdown to Word for export_file (V2.22.8.1; the tool itself moved to file_export.py in V2.22.9.0).

Markdown is converted to Word with python-docx: headings (#, ##, ###), bullet and numbered
lists, pipe tables, **bold**, and paragraphs. Anything else stays as plain text.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

_NAME_RE = re.compile(r"[^\w\u3400-\u9fff\- .()]+")


def safe_filename(name: str, fmt: str) -> str:
    stem = Path(str(name or "document").strip()).stem or "document"
    stem = _NAME_RE.sub("_", stem).strip(" ._")[:80] or "document"
    return f"{stem}.{fmt}"


def _add_runs(paragraph: Any, text: str) -> None:
    """**bold** and *italic* inside a line; the rest as plain runs ("*****" ratings stay as they are)."""
    for part in re.split(r"(\*\*[^*\s][^*]*?\*\*|(?<!\*)\*[^*\s][^*]*?\*(?!\*))", text):
        if not part:
            continue
        if re.fullmatch(r"\*\*[^*\s][^*]*?\*\*", part):
            paragraph.add_run(part[2:-2]).bold = True
        elif re.fullmatch(r"\*[^*\s][^*]*?\*", part):
            paragraph.add_run(part[1:-1]).italic = True
        else:
            paragraph.add_run(part)


def _table_rows(lines: list[str]) -> list[list[str]]:
    rows = []
    for line in lines:
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if all(re.fullmatch(r":?-{2,}:?", cell or "--") for cell in cells):
            continue  # the |---|---| separator
        rows.append(cells)
    return rows


def docx_shared_inches(value: float) -> Any:
    from docx.shared import Inches
    return Inches(value)


def markdown_to_docx(markdown: str, target: Path, title: str | None = None) -> None:
    from docx import Document
    document = Document()
    lines = markdown.replace("\r\n", "\n").split("\n")
    first = next((line.strip() for line in lines if line.strip()), "")
    if title and re.sub(r"^#+\s*", "", first).strip() != title.strip():
        document.add_heading(title, level=0)
    index = 0
    while index < len(lines):
        line = lines[index].rstrip()
        stripped = line.strip()
        if not stripped:
            index += 1
            continue
        if stripped.startswith("|"):
            block = []
            while index < len(lines) and lines[index].strip().startswith("|"):
                block.append(lines[index])
                index += 1
            rows = _table_rows(block)
            if rows:
                width = max(len(row) for row in rows)
                table = document.add_table(rows=len(rows), cols=width)
                table.style = "Table Grid"
                for r, row in enumerate(rows):
                    for c in range(width):
                        cell = table.cell(r, c)
                        cell.text = ""
                        _add_runs(cell.paragraphs[0], row[c] if c < len(row) else "")
                        if r == 0:
                            for run in cell.paragraphs[0].runs:
                                run.bold = True
            continue
        if re.fullmatch(r"[-*_]{3,}", stripped):
            index += 1  # a horizontal rule
            continue
        heading = re.match(r"^(#{1,4})\s+(.*)$", stripped)
        quote = re.match(r"^>\s?(.*)$", stripped)
        if quote:
            paragraph = document.add_paragraph()
            paragraph.paragraph_format.left_indent = docx_shared_inches(0.3)
            _add_runs(paragraph, quote.group(1))
            for run in paragraph.runs:
                run.italic = True
        elif heading:
            document.add_heading(heading.group(2).strip().strip("*"), level=min(len(heading.group(1)), 4))
        elif re.match(r"^[-*•]\s+", stripped):
            _add_runs(document.add_paragraph(style="List Bullet"), re.sub(r"^[-*•]\s+", "", stripped))
        elif re.match(r"^\d+[.)]\s+", stripped):
            _add_runs(document.add_paragraph(style="List Number"), re.sub(r"^\d+[.)]\s+", "", stripped))
        else:
            _add_runs(document.add_paragraph(), stripped)
        index += 1
    document.save(str(target))
