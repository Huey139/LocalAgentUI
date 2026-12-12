from __future__ import annotations

from pathlib import Path
from typing import Any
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


def register_excel_tools(manager: Any, workspace_root: Path, project_id: str | None, *, allow_create: bool = True, allow_inspect: bool = True) -> None:
    if not project_id:
        return

    def create_workbook(args: dict[str, Any]) -> dict[str, Any]:
        filename = str(args.get("filename") or "project_report.xlsx").strip()
        if not filename.lower().endswith(".xlsx") or Path(filename).name != filename or filename.startswith("."):
            raise ValueError("filename must be a simple .xlsx filename without directory components.")
        sheets = args.get("sheets")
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
            headers = sheet_data.get("headers")
            rows = sheet_data.get("rows", [])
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
        wb = load_workbook(target, data_only=False, read_only=True)
        sheets = []
        for ws in wb.worksheets:
            formula_count = 0
            sample = []
            for row in ws.iter_rows(min_row=1, max_row=min(ws.max_row, 6), values_only=True):
                sample.append(list(row))
            for row in ws.iter_rows():
                for cell in row:
                    if isinstance(cell.value, str) and cell.value.startswith("="):
                        formula_count += 1
            sheets.append({
                "name": ws.title,
                "max_row": ws.max_row,
                "max_column": ws.max_column,
                "formula_count": formula_count,
                "sample_rows": sample,
            })
        wb.close()
        return {
            "success": True,
            "project_id": project_id,
            "artifact_path": target.relative_to(workspace_root.resolve()).as_posix(),
            "file_size_bytes": target.stat().st_size,
            "sheet_count": len(sheets),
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
    if allow_inspect:
        manager.register(
            "excel_inspect_workbook",
        "Inspect an Excel workbook created in the current Project artifacts directory. Returns sheet dimensions, sample rows and formula counts for QA.",
        {
            "type": "object",
            "properties": {"filename": {"type": "string"}},
            "required": ["filename"],
            "additionalProperties": False,
        },
        inspect_workbook,
    )
