"""Export application database tables to an Excel workbook in one tool call.

A small local model cannot reliably page through dozens of tables with SQL and
then hand-build a workbook: every query result inflates its context and each
round costs minutes. This tool does the deterministic part (read tables, keep
column order, write one sheet per table) so a Specialist only decides *which*
tables and *what file name*.
"""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from .. import database
from .excel_tools import _safe_project_dir

MAX_TABLES = 60
DEFAULT_MAX_ROWS = 10000
HARD_MAX_ROWS = 100000
_INVALID_SHEET_CHARS = re.compile(r"[\[\]:*?/\\]")


def _read_only_connection() -> sqlite3.Connection:
    connection = sqlite3.connect(f"file:{Path(database.DB_PATH).resolve()}?mode=ro", uri=True, timeout=15)
    connection.row_factory = sqlite3.Row
    return connection


def _user_tables(connection: sqlite3.Connection) -> list[str]:
    rows = connection.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    return [str(row["name"]) for row in rows]


def _sheet_name(table: str, used: set[str]) -> str:
    base = _INVALID_SHEET_CHARS.sub("_", table)[:31] or "Sheet"
    name, index = base, 2
    while name.lower() in used:
        suffix = f"_{index}"
        name = base[: 31 - len(suffix)] + suffix
        index += 1
    used.add(name.lower())
    return name


def list_exportable_tables(arguments: dict[str, Any]) -> dict[str, Any]:
    name_contains = str(arguments.get("name_contains") or "").strip().lower()
    with _read_only_connection() as connection:
        tables = _user_tables(connection)
        selected = [table for table in tables if name_contains in table.lower()] if name_contains else tables
        counts = {table: int(connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]) for table in selected}
    return {"tables": [{"table": table, "rows": counts[table]} for table in selected], "total": len(selected),
            "rows_total_all": sum(counts.values()), "tables_with_rows": sum(1 for value in counts.values() if value)}


def export_tables_to_excel(workspace_root: Path, project_id: str, arguments: dict[str, Any]) -> dict[str, Any]:
    filename = str(arguments.get("filename") or "").strip()
    if not filename.lower().endswith(".xlsx") or Path(filename).name != filename or filename.startswith("."):
        raise ValueError("filename must be a simple .xlsx file name, e.g. project_tables.xlsx.")
    requested = [str(item).strip() for item in (arguments.get("tables") or []) if str(item).strip()]
    name_contains = str(arguments.get("name_contains") or "").strip().lower()
    if not requested and not name_contains:
        raise ValueError("Give either tables (exact names) or name_contains (e.g. 'project').")
    try:
        max_rows = int(arguments.get("max_rows_per_table") or DEFAULT_MAX_ROWS)
    except (TypeError, ValueError):
        max_rows = DEFAULT_MAX_ROWS
    max_rows = max(1, min(max_rows, HARD_MAX_ROWS))
    include_schema = bool(arguments.get("include_schema_sheet", False))
    index_option = arguments.get("index_sheet", "auto")
    if isinstance(index_option, str):
        index_option = {"true": True, "yes": True, "false": False, "no": False}.get(index_option.strip().lower(), "auto")

    output = _safe_project_dir(workspace_root, project_id) / filename
    if output.exists() and not bool(arguments.get("overwrite", True)):
        raise FileExistsError(f"{filename} already exists.")

    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="1F4E78")
    exported: list[dict[str, Any]] = []
    schema_rows: list[list[Any]] = []
    with _read_only_connection() as connection:
        available = _user_tables(connection)
        if requested:
            unknown = [table for table in requested if table not in available]
            if unknown:
                raise ValueError(f"Unknown table(s): {', '.join(unknown)}. Call list_exportable_tables to see the names.")
            tables = requested
        else:
            tables = [table for table in available if name_contains in table.lower()]
            if not tables:
                raise ValueError(f"No table name contains '{name_contains}'. Call list_exportable_tables to see the names.")
        if len(tables) > MAX_TABLES:
            raise ValueError(f"{len(tables)} tables matched; export at most {MAX_TABLES} per workbook.")

        workbook = Workbook()
        workbook.remove(workbook.active)
        used_names: set[str] = set()
        for table in tables:
            # Table names come from sqlite_master (validated above), so quoting is safe.
            columns_info = connection.execute(f'PRAGMA table_info("{table}")').fetchall()
            columns = [str(column["name"]) for column in columns_info]  # declared column order
            total = int(connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
            rows = connection.execute(f'SELECT * FROM "{table}" LIMIT ?', (max_rows,)).fetchall()
            sheet_name = _sheet_name(table, used_names)
            sheet = workbook.create_sheet(sheet_name)
            sheet.append(columns)
            for cell in sheet[1]:
                cell.font, cell.fill = header_font, header_fill
            for row in rows:
                sheet.append([row[column] if not isinstance(row[column], bytes) else f"<{len(row[column])} bytes>" for column in columns])
            for index, column in enumerate(columns, 1):
                sheet.column_dimensions[get_column_letter(index)].width = min(max(len(column) + 2, 10), 40)
            sheet.freeze_panes = "A2"
            exported.append({"table": table, "sheet": sheet_name, "columns": len(columns),
                             "rows_written": len(rows), "rows_total": total, "truncated": total > len(rows)})
            if include_schema:
                for column in columns_info:
                    schema_rows.append([table, column["cid"] + 1, column["name"], column["type"],
                                        "YES" if column["notnull"] else "NO", column["dflt_value"],
                                        "YES" if column["pk"] else "NO"])
        renamed = [item for item in exported if item["sheet"] != item["table"]]
        add_index = bool(renamed) if index_option == "auto" else bool(index_option)
        if include_schema:
            sheet = workbook.create_sheet(_sheet_name("_schema", used_names), 0)
            sheet.append(["table", "position", "column", "type", "not_null", "default", "primary_key"])
            for cell in sheet[1]:
                cell.font, cell.fill = header_font, header_fill
            for row in schema_rows:
                sheet.append(row)
        index_name = None
        if add_index:
            # Excel limits sheet names to 31 characters, so long table names are
            # cut; the index maps each sheet back to its full table name.
            index_name = _sheet_name("_index", used_names)
            sheet = workbook.create_sheet(index_name, 0)
            sheet.append(["sheet", "table", "rows_written", "rows_total"])
            for cell in sheet[1]:
                cell.font, cell.fill = header_font, header_fill
            for item in exported:
                sheet.append([item["sheet"], item["table"], item["rows_written"], item["rows_total"]])
            sheet.column_dimensions["A"].width, sheet.column_dimensions["B"].width = 34, 48
            sheet.freeze_panes = "A2"
        workbook.save(output)

    rows_written_total = sum(item["rows_written"] for item in exported)
    rows_total_all = sum(item["rows_total"] for item in exported)
    return {
        "file": f"artifacts/{filename}",
        "sheets": exported,
        "table_count": len(exported),
        "tables_with_rows": sum(1 for item in exported if item["rows_total"]),
        "empty_tables": [item["table"] for item in exported if not item["rows_total"]],
        "rows_written_total": rows_written_total,
        "rows_total_all": rows_total_all,
        "index_sheet": index_name,
        "renamed_sheets": {item["table"]: item["sheet"] for item in renamed},
        "note": ("Workbook saved in the project artifacts folder. Each sheet is one table with columns in table order. "
                 "When you report counts, copy table_count, tables_with_rows and rows_written_total from this result; "
                 "do not add numbers up yourself."
                 + (f" Sheet '{index_name}' lists every sheet with its full table name." if index_name else "")),
    }


def register_database_export_tools(manager: Any, workspace_root: Path, project_id: str | None) -> None:
    if not project_id:
        return
    manager.register(
        "list_exportable_tables",
        "Read-only: list this application's SQLite tables and their row counts. Optional name_contains filters by table name (e.g. 'project').",
        {"type": "object", "properties": {"name_contains": {"type": "string"}}, "required": []},
        list_exportable_tables,
    )
    manager.register(
        "export_tables_to_excel",
        "Export application SQLite tables to ONE .xlsx in the project artifacts folder in a single call: one sheet per "
        "table, header row = column names in table order, then the rows. Choose tables by exact names (tables) or by "
        "name_contains. Use this instead of querying tables one by one.",
        {
            "type": "object",
            "properties": {
                "filename": {"type": "string", "description": "Simple .xlsx file name, e.g. project_tables.xlsx"},
                "tables": {"type": "array", "items": {"type": "string"}, "description": "Exact table names"},
                "name_contains": {"type": "string", "description": "Export every table whose name contains this text"},
                "include_schema_sheet": {"type": "boolean", "description": "Add a _schema sheet with column types (only if the task asks for structure)"},
                "index_sheet": {"type": "string", "enum": ["auto", "true", "false"], "description": "auto (default): add an _index sheet only when a table name had to be shortened to Excel's 31-character limit; false if the task forbids extra sheets"},
                "max_rows_per_table": {"type": "integer", "minimum": 1, "maximum": HARD_MAX_ROWS},
            },
            "required": ["filename"],
        },
        lambda args: export_tables_to_excel(workspace_root, project_id, args),
    )
