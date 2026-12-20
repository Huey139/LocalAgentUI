"""Checks the system can make on deliverables without a model.

Run right after a Specialist finishes. Hard defects (empty file, unreadable
workbook, blank sheet, CSV without data rows) fail the attempt immediately with a
precise message, which is cheaper and more reliable than a QA model round. The
facts (row counts, sheet names, duplicates, ...) are handed to QA so it does not
spend its few rounds re-measuring them.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

_FULL_LOAD_LIMIT = 5 * 1024 * 1024


def _check_csv(path: Path) -> tuple[list[str], list[str]]:
    facts, defects = [], []
    try:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.reader(handle))
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        return facts, [f"{path.name}: cannot be read as UTF-8 CSV ({type(exc).__name__})"]
    if not rows:
        return facts, [f"{path.name}: CSV is empty"]
    header, data = rows[0], [row for row in rows[1:] if any(cell.strip() for cell in row)]
    duplicates = len(data) - len({tuple(row) for row in data})
    facts.append(f"{path.name}: {len(data)} data rows, {len(header)} columns ({', '.join(header[:20])}), {duplicates} fully duplicated rows")
    if not data:
        defects.append(f"{path.name}: has a header but no data rows")
    ragged = sum(1 for row in data if len(row) != len(header))
    if ragged:
        defects.append(f"{path.name}: {ragged} rows have a different number of cells than the header")
    return facts, defects


def _check_xlsx(path: Path) -> tuple[list[str], list[str]]:
    facts, defects = [], []
    try:
        from openpyxl import load_workbook
        workbook = load_workbook(path, read_only=path.stat().st_size > _FULL_LOAD_LIMIT, data_only=True)
    except Exception as exc:  # corrupt or not really an xlsx
        return facts, [f"{path.name}: cannot be opened as a workbook ({type(exc).__name__})"]
    try:
        for sheet in workbook.worksheets:
            rows = [row for row in sheet.iter_rows(values_only=True) if any(value not in (None, "") for value in row)]
            if not rows:
                defects.append(f"{path.name}: sheet '{sheet.title}' is blank")
                continue
            detail = f"sheet '{sheet.title}': {max(len(rows) - 1, 0)} data rows, header {[value for value in rows[0] if value not in (None, '')][:12]}"
            if not getattr(workbook, "read_only", False):
                header_cells = [cell for cell in sheet[1] if cell.value not in (None, "")]
                if header_cells:
                    detail += f", header bold={all(bool(cell.font and cell.font.bold) for cell in header_cells)}"
            facts.append(f"{path.name}: {detail}")
    finally:
        workbook.close()
    return facts, defects


def _check_text(path: Path) -> tuple[list[str], list[str]]:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return [], [f"{path.name}: cannot be read as UTF-8 text ({type(exc).__name__})"]
    facts = [f"{path.name}: {len(text)} characters, {len(text.splitlines())} lines"]
    if len(text.strip()) < 20:
        return facts, [f"{path.name}: almost empty ({len(text.strip())} characters)"]
    if path.suffix.lower() == ".json":
        try:
            json.loads(text)
        except json.JSONDecodeError as exc:
            return facts, [f"{path.name}: invalid JSON ({exc.msg} at line {exc.lineno})"]
    return facts, []


# --- Images, PDFs, Word files (V2.21.1.0) ---------------------------------------
# A PDF report with no chart in it was accepted because QA wrote "图已插入". Image
# counts are now measured by code and given to QA as facts, and an output whose
# specification asks for a chart fails before QA when it has none.

_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".svg", ".gif", ".webp"}


_PATH_OPS = {b"l", b"c", b"v", b"y", b"re"}
_PAINT_OPS = {b"S", b"s", b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*"}


def _has_vector_chart(page) -> bool:
    """A page drawing a chart with vector paths (lines, curves, rectangles): at least 30
    path segments that are painted. Text, rules and table borders stay well below that."""
    try:
        from pypdf.generic import ContentStream
        contents = page.get_contents()
        if contents is None:
            return False
        segments = painted = 0
        for _operands, operator in ContentStream(contents, page.pdf).operations:
            if operator in _PATH_OPS:
                segments += 1
            elif operator in _PAINT_OPS:
                painted += 1
        if segments >= 30 and painted >= 3:
            return True
        resources = page.get("/Resources") or {}
        for item in (resources.get("/XObject") or {}).values():
            obj = item.get_object()
            if obj.get("/Subtype") == "/Form":
                data = obj.get_data()
                if sum(data.count(op) for op in (b" l\n", b" c\n", b" re\n")) >= 30:
                    return True
    except Exception:
        return False
    return False


def count_images(path: Path) -> int | None:
    """Pictures/charts embedded in a deliverable; None when the type has no such notion."""
    suffix = path.suffix.lower()
    try:
        if suffix in _IMAGE_SUFFIXES:
            return 1 if path.stat().st_size > 0 else 0
        if suffix == ".pdf":
            from pypdf import PdfReader
            reader = PdfReader(str(path))
            total = 0
            for page in reader.pages:
                try:
                    found = len(page.images)
                except Exception:
                    # An image pypdf cannot decode still counts as an image XObject.
                    resources = page.get("/Resources") or {}
                    xobjects = resources.get("/XObject") or {}
                    found = sum(1 for item in xobjects.values() if item.get_object().get("/Subtype") == "/Image")
                if not found and _has_vector_chart(page):
                    # V2.22.0.1: a chart saved by matplotlib as PDF is drawn with paths, not an image.
                    found = 1
                total += found
            return total
        if suffix in {".docx", ".pptx"}:
            import zipfile
            media = "word/media/" if suffix == ".docx" else "ppt/media/"
            with zipfile.ZipFile(path) as archive:
                return sum(1 for name in archive.namelist() if name.startswith(media) and not name.endswith("/"))
        if suffix in {".xlsx", ".xlsm"}:
            from openpyxl import load_workbook
            if path.stat().st_size > _FULL_LOAD_LIMIT:
                return None
            workbook = load_workbook(path)
            try:
                return sum(len(getattr(sheet, "_images", [])) + len(getattr(sheet, "_charts", [])) for sheet in workbook.worksheets)
            finally:
                workbook.close()
        if suffix in {".html", ".htm"}:
            import re
            text = path.read_text(encoding="utf-8", errors="replace").lower()
            return len(re.findall(r"<img\b|<svg\b|<canvas\b", text))
        if suffix == ".ipynb":
            data = json.loads(path.read_text(encoding="utf-8"))
            return sum(1 for cell in data.get("cells", []) for output in cell.get("outputs", []) or []
                       if any(key.startswith("image/") for key in (output.get("data") or {})))
    except Exception:
        return None
    return None


def _check_pdf(path: Path) -> tuple[list[str], list[str]]:
    try:
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        pages = len(reader.pages)
        chars = 0
        for page in reader.pages:
            try:
                chars += len((page.extract_text() or "").strip())
            except Exception:
                pass
    except ImportError:
        return [f"{path.name}: {path.stat().st_size} bytes (PDF not inspected: pypdf missing)"], []
    except Exception as exc:
        return [], [f"{path.name}: cannot be opened as a PDF ({type(exc).__name__})"]
    images = count_images(path)
    facts = [f"{path.name}: PDF, {pages} pages, {chars} characters of text, {images if images is not None else 'unknown'} embedded images"]
    if pages == 0:
        return facts, [f"{path.name}: PDF has no pages"]
    if chars == 0 and not images:
        return facts, [f"{path.name}: PDF has no text and no images"]
    return facts, []


def _check_docx(path: Path) -> tuple[list[str], list[str]]:
    import re
    import zipfile
    try:
        with zipfile.ZipFile(path) as archive:
            body = archive.read("word/document.xml").decode("utf-8", errors="replace")
    except Exception as exc:
        return [], [f"{path.name}: cannot be opened as a Word file ({type(exc).__name__})"]
    text = re.sub(r"<[^>]+>", "", re.sub(r"</w:p>", "\n", body))
    paragraphs = [line for line in text.splitlines() if line.strip()]
    images = count_images(path)
    facts = [f"{path.name}: Word file, {len(paragraphs)} paragraphs, {len(text.strip())} characters, {images if images is not None else 'unknown'} embedded images"]
    if not paragraphs and not images:
        return facts, [f"{path.name}: Word file is empty"]
    return facts, []


def check_deliverables(paths: list[Path]) -> dict[str, Any]:
    facts: list[str] = []
    defects: list[str] = []
    for path in paths:
        try:
            size = path.stat().st_size
        except OSError:
            defects.append(f"{path.name}: missing")
            continue
        if size == 0:
            defects.append(f"{path.name}: file is empty (0 bytes)")
            continue
        suffix = path.suffix.lower()
        if suffix == ".csv":
            found, wrong = _check_csv(path)
        elif suffix in {".xlsx", ".xlsm"}:
            found, wrong = _check_xlsx(path)
            images = count_images(path)
            if images is not None:
                found.append(f"{path.name}: {images} embedded images/charts")
        elif suffix in {".md", ".txt", ".json"}:
            found, wrong = _check_text(path)
        elif suffix == ".pdf":
            found, wrong = _check_pdf(path)
        elif suffix == ".docx":
            found, wrong = _check_docx(path)
        else:
            images = count_images(path)
            found = [f"{path.name}: {size} bytes" + (f", {images} embedded images" if images is not None and suffix not in _IMAGE_SUFFIXES else "")]
            wrong = []
        facts += found
        defects += wrong
    return {"facts": facts, "defects": defects}


# --- Checks against the Task specification (V2.21.1.0) ---------------------------

_CHART_WORDS_RE = None
_ROW_CHECK_RE = None
_IDENT_RE = None


def _patterns():
    import re
    global _CHART_WORDS_RE, _ROW_CHECK_RE, _IDENT_RE
    if _CHART_WORDS_RE is None:
        _CHART_WORDS_RE = re.compile(r"图表|图片|插图|折线图|柱状图|条形图|饼图|散点图|趋势图|可视化|\bcharts?\b|\bfigures?\b|\bplots?\b|\bgraphs?\b|\bimages?\b|visuali[sz]", re.IGNORECASE)
        _ROW_CHECK_RE = re.compile(r"(?:\bhas|\bcontains|\bexactly|共|有|包含|含)\s*(\d{1,7})\s*(?:data\s+)?(?:rows?\b|行|条)(?!\s*(?:per\b|for each|每))", re.IGNORECASE)
        _IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,40}$|^[\u4e00-\u9fff]{1,8}$")
    return _CHART_WORDS_RE, _ROW_CHECK_RE, _IDENT_RE


def _table_headers(path: Path) -> tuple[list[list[str]], int | None]:
    """Header rows (one per sheet) and data row count (CSV / first sheet)."""
    suffix = path.suffix.lower()
    if suffix == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as handle:
            rows = [row for row in csv.reader(handle) if any(cell.strip() for cell in row)]
        return ([[cell.strip() for cell in rows[0]]] if rows else []), max(len(rows) - 1, 0)
    if suffix in {".xlsx", ".xlsm"}:
        from openpyxl import load_workbook
        workbook = load_workbook(path, read_only=True, data_only=True)
        headers, count = [], None
        try:
            for index, sheet in enumerate(workbook.worksheets):
                rows = [row for row in sheet.iter_rows(values_only=True) if any(value not in (None, "") for value in row)]
                if rows:
                    headers.append([str(value).strip() for value in rows[0] if value not in (None, "")])
                    if index == 0:
                        count = len(rows) - 1
        finally:
            workbook.close()
        return headers, count
    return [], None


_T_RANGE_RE = None


def _t_column_values(path: Path) -> list[float] | None:
    suffix = path.suffix.lower()
    try:
        if suffix == ".csv":
            with path.open(encoding="utf-8-sig", newline="") as handle:
                rows = [row for row in csv.reader(handle) if any(cell.strip() for cell in row)]
        elif suffix in {".xlsx", ".xlsm"}:
            from openpyxl import load_workbook
            workbook = load_workbook(path, read_only=True, data_only=True)
            try:
                rows = [["" if value is None else str(value) for value in row]
                        for row in workbook.worksheets[0].iter_rows(values_only=True) if any(value not in (None, "") for value in row)]
            finally:
                workbook.close()
        else:
            return None
    except Exception:
        return None
    if not rows:
        return None
    header = [cell.strip().lower() for cell in rows[0]]
    if "t" not in header:
        return None
    index = header.index("t")
    values = []
    for row in rows[1:]:
        try:
            values.append(float(str(row[index]).strip()))
        except (ValueError, IndexError):
            return None
    return values


def _t_range_defects(paths: list[Path], spec: dict[str, Any]) -> list[str]:
    """'t from 1 to 24' / 't = 1..24' / 't 是 1 到 24' in the specification: the t column must
    run 1..N (V2.21.1.2). In the coffee test monthly_sales.csv had t = 1..12: two years of
    months were merged by month name, and QA passed it."""
    import re
    global _T_RANGE_RE
    if _T_RANGE_RE is None:
        _T_RANGE_RE = re.compile(r"(?<![A-Za-z_])t\b[^.;\n]{0,30}?(?<![\d.])1\s*(?:to|-|–|~|\.\.\.?|到|至)\s*(\d{1,5})\b", re.IGNORECASE)
    tables = {path.name.lower(): path for path in paths if path.is_file() and path.suffix.lower() in {".csv", ".xlsx", ".xlsm"}}
    tied: dict[str, int] = {}
    loose: list[int] = []
    for output in spec.get("outputs") or []:
        name = Path(str(output.get("file") or "")).name.lower()
        match = _T_RANGE_RE.search(str(output.get("must_contain") or ""))
        if match and name in tables:
            tied[name] = int(match.group(1))
    for check in spec.get("checks") or []:
        text = str(check)
        match = _T_RANGE_RE.search(text)
        if not match:
            continue
        named = [key for key in tables if key in text.lower()]
        if named:
            for key in named:
                tied.setdefault(key, int(match.group(1)))
        else:
            loose.append(int(match.group(1)))
    defects = []
    for name, expected in tied.items():
        values = _t_column_values(tables[name])
        if values is not None and sorted(values) != [float(i) for i in range(1, expected + 1)]:
            got = f"{_fmt_range(values)} ({len(values)} rows)"
            defects.append(f"{tables[name].name}: the specification says t runs 1..{expected}, but the t column is {got}")
    with_t = {name: values for name in tables if name not in tied and (values := _t_column_values(tables[name])) is not None}
    if loose and len(with_t) == 1:
        name, values = next(iter(with_t.items()))
        expected = max(loose)
        whole = set(values)
        if len(values) > 1 and not all(float(i) in whole for i in range(1, expected + 1)):
            defects.append(f"{tables[name].name}: an acceptance check says t runs 1..{expected}, but the t column is {_fmt_range(values)} ({len(values)} rows)")
    return defects


def _fmt_range(values: list[float]) -> str:
    if not values:
        return "empty"
    low, high = min(values), max(values)
    return f"{low:g}..{high:g}"


def check_against_spec(paths: list[Path], spec: dict[str, Any] | None) -> dict[str, Any]:
    """Defects a program can see by comparing deliverables with the specification:
    a chart that was asked for but is not in the file, listed columns that are
    missing, an explicit row count in an acceptance check that does not match."""
    spec = spec or {}
    by_name = {path.name.lower(): path for path in paths if path.is_file()}
    chart_re, row_re, ident_re = _patterns()
    facts: list[str] = []
    defects: list[str] = []
    for output in spec.get("outputs") or []:
        name = str(output.get("file") or "").strip()
        path = by_name.get(Path(name).name.lower())
        want = str(output.get("must_contain") or "")
        if not path or not want:
            continue
        if chart_re.search(want) and path.suffix.lower() not in _IMAGE_SUFFIXES:
            images = count_images(path)
            if images == 0:
                defects.append(f"{path.name}: the specification asks for charts ('{want[:120]}'), but the file contains 0 images/charts")
        if path.suffix.lower() in {".csv", ".xlsx", ".xlsm"}:
            try:
                headers, _ = _table_headers(path)
            except Exception:
                headers = []
            if not headers:
                continue
            import re
            items = [item.strip().strip("`'\"") for item in re.split(r"[,，、;；/]|\band\b|和", re.sub(r"^\s*(?:columns?|列)\s*[:：]", "", want, flags=re.IGNORECASE))]
            names = [item for item in items if item and ident_re.match(item)]
            if len(names) < 2:
                continue
            present = {cell.lower() for header in headers for cell in header}
            missing = [item for item in names if item.lower() not in present]
            # Only a list that is mostly real column names is treated as a column list.
            if missing and len(names) - len(missing) >= max(1, len(names) // 2):
                defects.append(f"{path.name}: missing columns required by the specification: {', '.join(missing)} (header: {', '.join(headers[0][:15])})")
    defects += _t_range_defects(paths, spec)
    for check in spec.get("checks") or []:
        text = str(check)
        match = row_re.search(text)
        if not match:
            continue
        path = next((item for key, item in by_name.items() if key in text.lower()), None)
        if not path or path.suffix.lower() not in {".csv", ".xlsx", ".xlsm"}:
            continue
        try:
            _, count = _table_headers(path)
        except Exception:
            continue
        expected = int(match.group(1))
        if count is not None:
            facts.append(f"{path.name}: {count} data rows (acceptance check expects {expected})")
            if count != expected:
                defects.append(f"{path.name}: acceptance check '{text[:120]}' expects {expected} rows, the file has {count}")
    return {"facts": facts, "defects": defects}


# --- Data facts ---------------------------------------------------------------
# Numbers computed by code from the real data files: row counts, column totals,
# per-group totals and the largest group. They go to the Specialist and to QA as
# authoritative facts. In one run a 4B Developer wrote the wrong region as
# "highest" with an invented amount, and a 4B QA summed the 数量 column and called
# it the order count; both had re-computed the numbers with their own scripts.

_MAX_FACT_FILES = 8
_MAX_FACT_CHARS = 3500
_MAX_GROUP_VALUES = 12
_MONEY_HINTS = ("金额", "合计", "总额", "销售额", "收入", "amount", "total", "revenue", "sales")
_PER_UNIT_HINTS = ("单价", "价格", "price", "rate", "率")
_DATE_RE = None


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value or "").strip().replace(",", "")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _fmt(value: float) -> str:
    return str(int(round(value))) if abs(value - round(value)) < 1e-9 else f"{value:.2f}"


def _month(value: Any) -> str | None:
    import re
    global _DATE_RE
    if _DATE_RE is None:
        _DATE_RE = re.compile(r"^(\d{4})[-/.](\d{1,2})(?:[-/.]\d{1,2})?")
    if hasattr(value, "year") and hasattr(value, "month"):
        return f"{value.year:04d}-{value.month:02d}"
    match = _DATE_RE.match(str(value or "").strip())
    return f"{match.group(1)}-{int(match.group(2)):02d}" if match else None


def _table_facts(label: str, header: list[Any], rows: list[list[Any]], *, records: bool = False) -> list[str]:
    """Facts for one table (a CSV file or a worksheet)."""
    names = [str(item if item not in (None, "") else f"column{index + 1}") for index, item in enumerate(header)]
    hint = " (each row is one record: a record/order count means this number)" if records else ""
    facts = [f"{label}: {len(rows)} data rows{hint}"]
    if not rows:
        return facts
    width = len(names)
    columns = [[row[index] if index < len(row) else None for row in rows] for index in range(width)]
    numeric: dict[int, list[float]] = {}
    dates: dict[int, list[str]] = {}
    for index, values in enumerate(columns):
        present = [value for value in values if value not in (None, "")]
        if not present:
            continue
        parsed = [_number(value) for value in present]
        if sum(item is not None for item in parsed) >= 0.9 * len(present):
            numeric[index] = [item for item in parsed if item is not None]
            continue
        months = [_month(value) for value in present]
        if sum(item is not None for item in months) >= 0.9 * len(present):
            dates[index] = [item for item in months if item]
    for index, values in numeric.items():
        if any(hint in names[index].lower() for hint in _PER_UNIT_HINTS):
            facts.append(f"{label}: column {names[index]}: min {_fmt(min(values))}, max {_fmt(max(values))}")
        else:
            facts.append(f"{label}: column {names[index]}: sum {_fmt(sum(values))}, min {_fmt(min(values))}, max {_fmt(max(values))}")
    # Totals per group for the money-like numeric columns (else the last numeric one).
    money = [index for index in numeric if any(hint in names[index].lower() for hint in _MONEY_HINTS)] or [
        index for index in numeric if not any(hint in names[index].lower() for hint in _PER_UNIT_HINTS)][-1:]
    money = money[:2]
    group_columns = [index for index, values in enumerate(columns)
                     if index not in numeric and index not in dates
                     and 2 <= len({str(value) for value in values if value not in (None, "")}) <= _MAX_GROUP_VALUES]
    group_columns = [(index, None) for index in group_columns] + [(index, "month") for index in dates]
    for index, kind in group_columns:
        keys = [(_month(row[index]) if kind else str(row[index])) if index < len(row) and row[index] not in (None, "") else None for row in rows]
        groups: dict[str, list[int]] = {}
        for position, key in enumerate(keys):
            if key is not None:
                groups.setdefault(key, []).append(position)
        if not 2 <= len(groups) <= _MAX_GROUP_VALUES or len(groups) == len(rows):
            continue  # every value unique (an ID column): not a grouping
        title = f"{names[index]} (by month)" if kind else names[index]
        for money_index in money:
            totals = {key: sum(_number(rows[pos][money_index]) or 0.0 for pos in members if money_index < len(rows[pos]))
                      for key, members in groups.items()}
            ordered = sorted(groups) if kind else list(groups)
            parts = [f"{key} {len(groups[key])} rows / {_fmt(totals[key])}" for key in ordered]
            top = max(totals, key=totals.get)
            facts.append(f"{label}: by {title}, {names[money_index]} total: " + "; ".join(parts)
                         + f". Highest {names[money_index]}: {top} ({_fmt(totals[top])})")
        if not money:
            facts.append(f"{label}: by {title}: " + "; ".join(f"{key} {len(groups[key])} rows" for key in groups))
    return facts


def data_facts(paths: list[Path]) -> list[str]:
    """Authoritative numbers for the CSV/Excel files among ``paths`` (bounded)."""
    facts: list[str] = []
    for path in [item for item in paths if item.suffix.lower() in {".csv", ".xlsx", ".xlsm"}][:_MAX_FACT_FILES]:
        try:
            if path.stat().st_size > 20 * 1024 * 1024:
                continue
            if path.suffix.lower() == ".csv":
                with path.open(encoding="utf-8-sig", newline="") as handle:
                    rows = [row for row in csv.reader(handle) if any(cell.strip() for cell in row)]
                if rows:
                    facts += _table_facts(path.name, rows[0], rows[1:], records=True)
            else:
                from openpyxl import load_workbook
                workbook = load_workbook(path, read_only=True, data_only=True)
                try:
                    for sheet in workbook.worksheets:
                        rows = [list(row) for row in sheet.iter_rows(values_only=True) if any(value not in (None, "") for value in row)]
                        if rows:
                            facts += _table_facts(f"{path.name} sheet '{sheet.title}'", rows[0], rows[1:])
                finally:
                    workbook.close()
        except Exception:  # unreadable files are reported by check_deliverables
            continue
    text, kept = 0, []
    for line in facts:
        text += len(line)
        if text > _MAX_FACT_CHARS:
            kept.append("… (more facts omitted)")
            break
        kept.append(line)
    return kept


# --- Text of a deliverable, for finding a delivered number (V2.21.1.2) ----------------

_TEXT_LIMIT = 400_000


def deliverable_text(path: Path) -> str:
    """Plain text of a deliverable (tables as cell values), capped; '' when unreadable."""
    suffix = path.suffix.lower()
    try:
        if suffix in {".csv", ".md", ".txt", ".json", ".html", ".htm", ".tsv"}:
            return path.read_text(encoding="utf-8-sig", errors="replace")[:_TEXT_LIMIT]
        if suffix in {".xlsx", ".xlsm"}:
            from openpyxl import load_workbook
            workbook = load_workbook(path, read_only=True, data_only=True)
            parts: list[str] = []
            size = 0
            try:
                for sheet in workbook.worksheets:
                    for row in sheet.iter_rows(values_only=True):
                        line = " ".join(str(value) for value in row if value is not None)
                        parts.append(line)
                        size += len(line)
                        if size > _TEXT_LIMIT:
                            break
            finally:
                workbook.close()
            return "\n".join(parts)[:_TEXT_LIMIT]
        if suffix == ".pdf":
            from pypdf import PdfReader
            return "\n".join((page.extract_text() or "") for page in PdfReader(str(path)).pages)[:_TEXT_LIMIT]
        if suffix == ".docx":
            import re
            import zipfile
            with zipfile.ZipFile(path) as archive:
                body = archive.read("word/document.xml").decode("utf-8", errors="replace")
            return re.sub(r"<[^>]+>", " ", re.sub(r"</w:p>", "\n", body))[:_TEXT_LIMIT]
        if suffix == ".ipynb":
            data = json.loads(path.read_text(encoding="utf-8"))
            return "\n".join("".join(output.get("text") or []) for cell in data.get("cells", [])
                             for output in cell.get("outputs", []) or [])[:_TEXT_LIMIT]
    except Exception:
        return ""
    return ""
