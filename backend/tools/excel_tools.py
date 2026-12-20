from __future__ import annotations

from collections import OrderedDict
from pathlib import Path
from typing import Any
import csv
import json
import re

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter


def _safe_project_dir(workspace_root: Path, project_id: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,80}", str(project_id or "")):
        raise ValueError("A valid project_id is required for project-scoped Excel artifacts.")
    root = workspace_root.resolve()
    target = (root / "workspaces" / project_id / "artifacts").resolve()
    if root not in target.parents:
        raise ValueError("Artifact directory is outside the authorised workspace.")
    target.mkdir(parents=True, exist_ok=True)
    return target


def _json_arg(value: Any) -> Any:
    """Small models often send nested arguments as a JSON string; accept both."""
    if isinstance(value, str):
        text = value.strip()
        if text[:1] in {"[", "{"}:
            try:
                return json.loads(text)
            except ValueError:
                return value
    return value


_DATE_PARTS = re.compile(r"(\d{4})\D{1,3}(\d{1,2})(?:\D{1,3}(\d{1,2}))?")
_MONEY_HINTS = ("金额", "单价", "价格", "价", "收入", "销售额", "amount", "price", "revenue", "total", "cost")


def _month_key(value: Any) -> str | None:
    """'2026-06-04', '2026/6/4', '2026 年 6 月 04 日', '20260604' -> '2026-06'."""
    text = str(value or "").strip()
    match = _DATE_PARTS.search(text)
    if match:
        month = int(match.group(2))
        if 1 <= month <= 12:
            return f"{match.group(1)}-{month:02d}"
    compact = re.fullmatch(r"(\d{4})(\d{2})(\d{2})", text)
    if compact and 1 <= int(compact.group(2)) <= 12:
        return f"{compact.group(1)}-{compact.group(2)}"
    return None


def _to_number(value: Any) -> float | int | None:
    text = str(value if value is not None else "").strip().replace(",", "")
    if not text:
        return None
    try:
        number = float(text)
    except ValueError:
        return None
    return int(number) if number.is_integer() and "." not in text else number


def _style_header(ws: Any) -> None:
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F4E78")
    ws.freeze_panes = "A2"


def _autosize(ws: Any) -> None:
    for column in ws.columns:
        width = min(32, max(10, max((len(str(cell.value or "")) for cell in list(column)[:100]), default=10) + 2))
        ws.column_dimensions[get_column_letter(column[0].column)].width = width


def build_report_from_csv(artifacts_dir: Path, args: dict[str, Any]) -> dict[str, Any]:
    """Build an .xlsx report (detail + grouped summaries) from a CSV in artifacts/.

    Deterministic replacement for the openpyxl scripts small models get wrong:
    no default blank sheet, bold headers, 0.00 money format, month grouping
    from any common date spelling. Returns the numbers so the model copies
    them instead of computing them.
    """
    source_name = str(args.get("csv") or args.get("source") or "").strip().replace("\\", "/")
    source_name = re.sub(r"^(?:workspaces/[^/]+/)?artifacts/", "", source_name)
    if not source_name or "/" in source_name or not source_name.lower().endswith(".csv"):
        raise ValueError("csv must be the name of a .csv file in artifacts/, e.g. 'sales_clean.csv'.")
    source = artifacts_dir / source_name
    if not source.is_file():
        available = sorted(p.name for p in artifacts_dir.glob("*.csv"))
        raise FileNotFoundError(f"CSV not found: {source_name}. CSV files in artifacts/: {available}")
    filename = str(args.get("filename") or "").strip()
    if not filename.lower().endswith(".xlsx") or Path(filename).name != filename or filename.startswith("."):
        raise ValueError("filename must be a simple .xlsx filename, e.g. 'sales_report.xlsx'.")
    with source.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        rows = [row for row in reader if any(str(value).strip() for value in row)]
    if not rows:
        raise ValueError(f"{source_name} is empty.")
    headers = [str(value).strip() for value in rows[0]]
    records = [row + [""] * (len(headers) - len(row)) for row in rows[1:]]
    numeric_columns = {
        index for index, _ in enumerate(headers)
        if records and all(_to_number(record[index]) is not None for record in records if str(record[index]).strip())
        and any(str(record[index]).strip() for record in records)
    }
    money_requested = _json_arg(args.get("money_columns"))
    if isinstance(money_requested, list) and money_requested:
        money_columns = {str(name).strip() for name in money_requested}
    else:
        money_columns = {name for index, name in enumerate(headers) if index in numeric_columns and any(h in name.lower() for h in _MONEY_HINTS)}
    unknown = sorted(name for name in money_columns if name not in headers)
    if unknown:
        raise ValueError(f"money_columns not in the CSV header: {unknown}. Columns: {headers}")

    wb = Workbook()
    wb.remove(wb.active)
    summary_out: list[dict[str, Any]] = []
    detail_name = str(args.get("detail_sheet") if args.get("detail_sheet") is not None else "明细").strip()[:31]
    if detail_name:
        ws = wb.create_sheet(detail_name)
        ws.append(headers)
        for record in records:
            ws.append([_to_number(value) if index in numeric_columns else value for index, value in enumerate(record)])
        for index, name in enumerate(headers, start=1):
            if name in money_columns:
                for cell in ws.iter_cols(min_col=index, max_col=index, min_row=2):
                    for item in cell:
                        item.number_format = "0.00"
        _style_header(ws)
        ws.auto_filter.ref = ws.dimensions
        _autosize(ws)
        summary_out.append({"sheet": detail_name, "rows": len(records), "columns": headers})

    summaries = _json_arg(args.get("summaries")) or []
    if not isinstance(summaries, list) or len(summaries) > 10:
        raise ValueError("summaries must be a list (at most 10).")
    for raw in summaries:
        spec = _json_arg(raw)
        if not isinstance(spec, dict):
            raise ValueError("Each summary must be an object with name, group_by and metrics.")
        name = str(spec.get("name") or "").strip()[:31]
        group_by = str(spec.get("group_by") or "").strip()
        by_month = bool(spec.get("by_month")) or str(spec.get("group") or "").lower() == "month"
        if not name or group_by not in headers:
            raise ValueError(f"Summary needs a name and group_by from the CSV columns {headers}; got name={name!r}, group_by={group_by!r}.")
        group_index = headers.index(group_by)
        metrics = _json_arg(spec.get("metrics")) or [{"agg": "count"}]
        if not isinstance(metrics, list):
            raise ValueError("metrics must be a list like [{'column': '金额', 'agg': 'sum'}, {'agg': 'count'}].")
        parsed_metrics = []
        for metric in metrics:
            metric = _json_arg(metric)
            if isinstance(metric, str):
                metric = {"agg": "count"} if metric.lower() == "count" else {"column": metric, "agg": "sum"}
            agg = str(metric.get("agg") or "sum").lower()
            column = str(metric.get("column") or "").strip()
            if agg not in {"sum", "count", "mean", "avg", "min", "max"}:
                raise ValueError(f"Unsupported agg {agg!r}; use sum, count, mean, min or max.")
            if agg != "count" and column not in headers:
                raise ValueError(f"Metric column {column!r} is not in the CSV columns {headers}.")
            label = str(metric.get("label") or (("订单数" if agg == "count" else column + {"sum": "合计", "mean": "平均", "avg": "平均", "min": "最小", "max": "最大"}[agg]))).strip()
            parsed_metrics.append((agg, headers.index(column) if column in headers else None, label, column))
        groups: "OrderedDict[str, list[list[str]]]" = OrderedDict()
        unparsed = 0
        for record in records:
            raw_key = record[group_index]
            key = _month_key(raw_key) if by_month else str(raw_key).strip()
            if key is None:
                unparsed += 1
                continue
            groups.setdefault(key, []).append(record)
        if by_month and not groups:
            raise ValueError(f"No month could be read from column {group_by!r} (example value: {records[0][group_index]!r}).")
        ordered = sorted(groups) if by_month else list(groups)
        ws = wb.create_sheet(name)
        ws.append([("月份" if by_month else group_by)] + [label for _, _, label, _ in parsed_metrics])
        result_rows = []
        for key in ordered:
            members = groups[key]
            out_row: list[Any] = [key]
            for agg, column_index, _, _column in parsed_metrics:
                if agg == "count":
                    out_row.append(len(members))
                    continue
                values = [_to_number(member[column_index]) for member in members]
                values = [value for value in values if value is not None]
                if not values:
                    out_row.append(None)
                elif agg == "sum":
                    out_row.append(round(sum(values), 2))
                elif agg in {"mean", "avg"}:
                    out_row.append(round(sum(values) / len(values), 2))
                elif agg == "min":
                    out_row.append(min(values))
                else:
                    out_row.append(max(values))
            ws.append(out_row)
            result_rows.append(out_row)
        for offset, (agg, _, _, column) in enumerate(parsed_metrics, start=2):
            if agg != "count" and (column in money_columns or agg in {"mean", "avg"}):
                for cells in ws.iter_cols(min_col=offset, max_col=offset, min_row=2):
                    for item in cells:
                        item.number_format = "0.00"
        _style_header(ws)
        _autosize(ws)
        entry: dict[str, Any] = {"sheet": name, "group_by": group_by, "by_month": by_month, "groups": len(result_rows), "rows": result_rows[:24]}
        if unparsed:
            entry["rows_without_month"] = unparsed
        summary_out.append(entry)
    if not wb.sheetnames:
        raise ValueError("Nothing to write: give detail_sheet and/or summaries.")
    output = artifacts_dir / filename
    temp = output.with_suffix(".tmp.xlsx")
    wb.save(temp)
    temp.replace(output)
    totals = {}
    for index, name in enumerate(headers):
        if index in numeric_columns and name in money_columns:
            totals[name] = round(sum(_to_number(record[index]) or 0 for record in records), 2)
    return {
        "success": True,
        "file": filename,
        "source_csv": source_name,
        "data_rows": len(records),
        "sheet_names": wb.sheetnames,
        "header_bold": True,
        "money_columns_0_00": sorted(money_columns),
        "column_totals": totals,
        "sheets": summary_out,
        "note": "Report the numbers above as they are; they were computed from the CSV.",
    }


def register_excel_tools(manager: Any, workspace_root: Path, project_id: str | None, *, allow_create: bool = True, allow_inspect: bool = True) -> None:
    if not project_id:
        return

    def create_workbook(args: dict[str, Any]) -> dict[str, Any]:
        filename = str(args.get("filename") or "project_report.xlsx").strip()
        if not filename.lower().endswith(".xlsx") or Path(filename).name != filename or filename.startswith("."):
            raise ValueError("filename must be a simple .xlsx filename without directory components.")
        sheets = _json_arg(args.get("sheets"))
        if isinstance(sheets, list):
            sheets = [_json_arg(item) for item in sheets]
        if not isinstance(sheets, list) or not sheets or len(sheets) > 20:
            raise ValueError("sheets must be a non-empty list containing at most 20 worksheets.")
        output_dir = _safe_project_dir(workspace_root, project_id)
        output = output_dir / filename
        if output.exists() and not bool(args.get("overwrite", False)):
            raise FileExistsError("Workbook already exists. Set overwrite=true only when replacement is intended.")
        wb = Workbook()
        wb.remove(wb.active)
        for sheet_data in sheets:
            if not isinstance(sheet_data, dict):
                raise ValueError("Each sheet must be an object.")
            name = str(sheet_data.get("name") or "").strip()[:31]
            headers = _json_arg(sheet_data.get("headers"))
            rows = _json_arg(sheet_data.get("rows", []))
            if not name or not isinstance(headers, list) or not headers:
                raise ValueError("Each sheet requires a name and a non-empty headers list.")
            if not isinstance(rows, list) or len(rows) > 10000:
                raise ValueError("Each sheet supports at most 10,000 data rows.")
            ws = wb.create_sheet(name)
            ws.append([str(value)[:200] for value in headers])
            for cell in ws[1]:
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill("solid", fgColor="1F4E78")
            for row in rows:
                if not isinstance(row, (list, tuple)) or len(row) != len(headers):
                    raise ValueError(f"Rows in sheet '{name}' must match the header count.")
                values = []
                for value in row:
                    if isinstance(value, (str, int, float, bool)) or value is None:
                        values.append(value)
                    else:
                        values.append(str(value)[:1000])
                ws.append(values)
            ws.freeze_panes = "A2"
            ws.auto_filter.ref = ws.dimensions
            for column in ws.columns:
                width = min(32, max(10, max((len(str(cell.value or "")) for cell in list(column)[:100]), default=10) + 2))
                ws.column_dimensions[get_column_letter(column[0].column)].width = width
        if not wb.sheetnames:
            raise ValueError("At least one worksheet is required.")
        temp = output.with_suffix(".tmp.xlsx")
        wb.save(temp)
        temp.replace(output)
        return {
            "success": True,
            "project_id": project_id,
            "artifact_path": output.relative_to(workspace_root.resolve()).as_posix(),
            "filename": filename,
            "sheet_names": wb.sheetnames,
            "sheet_count": len(wb.sheetnames),
            "file_size_bytes": output.stat().st_size,
        }

    def inspect_workbook(args: dict[str, Any]) -> dict[str, Any]:
        filename = str(args.get("filename") or "").strip()
        if not filename or Path(filename).name != filename or not filename.lower().endswith(".xlsx"):
            raise ValueError("filename must be a simple .xlsx filename.")
        output_dir = _safe_project_dir(workspace_root, project_id)
        target = output_dir / filename
        if not target.is_file():
            raise FileNotFoundError(f"Workbook not found: {filename}")
        # Full (non read-only) load so cell styles are available: QA must be
        # able to confirm "header row bold" and number formats without
        # writing its own openpyxl script.
        read_only = target.stat().st_size > 5 * 1024 * 1024
        wb = load_workbook(target, data_only=False, read_only=read_only)
        sheets = []
        blank_sheets = []
        for ws in wb.worksheets:
            formula_count = 0
            sample = []
            for row in ws.iter_rows(min_row=1, max_row=min(ws.max_row, 6), values_only=True):
                sample.append(list(row))
            non_empty = 0
            for row in ws.iter_rows():
                for cell in row:
                    if cell.value is not None:
                        non_empty += 1
                    if isinstance(cell.value, str) and cell.value.startswith("="):
                        formula_count += 1
            info: dict[str, Any] = {
                "name": ws.title,
                "max_row": ws.max_row,
                "data_rows": max(0, ws.max_row - 1) if non_empty else 0,
                "max_column": ws.max_column,
                "formula_count": formula_count,
                "sample_rows": sample,
            }
            if non_empty == 0:
                info["blank"] = True
                blank_sheets.append(ws.title)
            if not read_only and non_empty:
                header = [cell for cell in ws[1] if cell.value is not None]
                info["header_bold"] = bool(header) and all(bool(cell.font and cell.font.b) for cell in header)
                if ws.max_row >= 2:
                    info["number_formats_row2"] = {
                        str(ws.cell(row=1, column=col).value): ws.cell(row=2, column=col).number_format
                        for col in range(1, ws.max_column + 1)
                        if isinstance(ws.cell(row=2, column=col).value, (int, float)) and not isinstance(ws.cell(row=2, column=col).value, bool)
                    }
            sheets.append(info)
        wb.close()
        return {
            "success": True,
            "project_id": project_id,
            "artifact_path": target.relative_to(workspace_root.resolve()).as_posix(),
            "file_size_bytes": target.stat().st_size,
            "sheet_count": len(sheets),
            "sheet_names": [sheet["name"] for sheet in sheets],
            "blank_sheets": blank_sheets,
            "sheets": sheets,
        }

    if allow_create:
        manager.register(
            "excel_create_workbook",
        "Create a validated .xlsx workbook in the current Project's authorised artifacts directory. Use for the final Excel deliverable.",
        {
            "type": "object",
            "properties": {
                "filename": {"type": "string"},
                "overwrite": {"type": "boolean"},
                "sheets": {
                    "type": "array", "minItems": 1, "maxItems": 20,
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "headers": {"type": "array", "items": {"type": "string"}},
                            "rows": {"type": "array", "items": {"type": "array"}},
                        },
                        "required": ["name", "headers", "rows"],
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["filename", "sheets"],
            "additionalProperties": False,
        },
        create_workbook,
    )
    if allow_create:
        def report_from_csv(args: dict[str, Any]) -> dict[str, Any]:
            return build_report_from_csv(_safe_project_dir(workspace_root, project_id), args)

        manager.register(
            "excel_report_from_csv",
            "PREFERRED way to make an Excel report from a CSV in artifacts/: one call builds a detail sheet plus "
            "grouped summary sheets (by a column, or by month of a date column), with bold headers, money columns "
            "as 0.00 and no blank default sheet. No Python needed and no data in the arguments. Example: "
            '{"csv": "sales_clean.csv", "filename": "sales_report.xlsx", "detail_sheet": "明细", "summaries": ['
            '{"name": "按月汇总", "group_by": "日期", "by_month": true, "metrics": [{"agg": "count"}, {"column": "金额", "agg": "sum"}]}, '
            '{"name": "按地区汇总", "group_by": "地区", "metrics": [{"agg": "count"}, {"column": "金额", "agg": "sum"}]}]}. '
            "Overwrites the file. Returns sheet names, row counts, group values and column totals to report as-is.",
            {
                "type": "object",
                "properties": {
                    "csv": {"type": "string", "description": "CSV file name in artifacts/."},
                    "filename": {"type": "string", "description": "Output .xlsx file name."},
                    "detail_sheet": {"type": "string", "description": "Name of the sheet with all CSV rows; empty string for none. Default 明细."},
                    "money_columns": {"type": "array", "items": {"type": "string"}, "description": "Columns to format as 0.00. Default: numeric columns named like 金额/单价/amount/price."},
                    "summaries": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string"},
                                "group_by": {"type": "string"},
                                "by_month": {"type": "boolean"},
                                "metrics": {"type": "array", "items": {"type": "object", "properties": {"column": {"type": "string"}, "agg": {"type": "string", "enum": ["sum", "count", "mean", "min", "max"]}, "label": {"type": "string"}}}},
                            },
                            "required": ["name", "group_by"],
                        },
                    },
                },
                "required": ["csv", "filename"],
            },
            report_from_csv,
        )
    if allow_inspect:
        manager.register(
            "excel_inspect_workbook",
        "Inspect an Excel workbook in the current Project artifacts directory. Returns sheet names, blank sheets, data row counts, sample rows, whether each header row is bold and the number formats of the first data row. Use this to check formatting instead of writing openpyxl code.",
        {
            "type": "object",
            "properties": {"filename": {"type": "string"}},
            "required": ["filename"],
            "additionalProperties": False,
        },
        inspect_workbook,
    )
