from __future__ import annotations

import csv
import json
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from ..database import connect, now_iso


MAX_IMPORT_BYTES = 50 * 1024 * 1024
MAX_IMPORT_ROWS = 500_000
SAMPLE_ROWS_FOR_INFERENCE = 1000
SUPPORTED_SUFFIXES = {".csv", ".json"}


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _normalise_identifier(value: str, fallback: str) -> str:
    value = re.sub(r"[^A-Za-z0-9_]+", "_", str(value).strip()).strip("_").lower()
    if not value:
        value = fallback
    if value[0].isdigit():
        value = f"col_{value}"
    return value[:55]


def _normalise_columns(raw_columns: list[Any]) -> list[str]:
    result: list[str] = []
    used: set[str] = set()
    for index, raw in enumerate(raw_columns, start=1):
        base = _normalise_identifier(str(raw or ""), f"column_{index}")
        candidate = base
        suffix = 2
        while candidate.casefold() in used:
            candidate = f"{base}_{suffix}"
            suffix += 1
        used.add(candidate.casefold())
        result.append(candidate)
    if not result:
        raise ValueError("The source file does not contain column headers.")
    return result


def _infer_type(values: list[Any], column_name: str = "") -> str:
    # Preserve identifier-like values such as 001, postal codes and SKU codes.
    if re.search(r"(^|_)(id|code|sku|zip|postal|phone|account|number|no)($|_)", column_name.casefold()):
        return "TEXT"
    nonempty = [v for v in values if v is not None and str(v).strip() != ""]
    if not nonempty:
        return "TEXT"
    if all(isinstance(v, bool) or str(v).strip().lower() in {"true", "false"} for v in nonempty):
        return "INTEGER"
    integer_ok = True
    real_ok = True
    for value in nonempty:
        try:
            int(str(value).strip())
        except (TypeError, ValueError):
            integer_ok = False
        try:
            float(str(value).strip())
        except (TypeError, ValueError):
            real_ok = False
    if integer_ok:
        return "INTEGER"
    if real_ok:
        return "REAL"
    return "TEXT"


def _coerce(value: Any, declared_type: str) -> Any:
    if value is None or (isinstance(value, str) and value.strip() == ""):
        return None
    if declared_type == "INTEGER":
        if isinstance(value, bool):
            return int(value)
        if isinstance(value, str) and value.strip().lower() in {"true", "false"}:
            return 1 if value.strip().lower() == "true" else 0
        try:
            return int(str(value).strip())
        except (TypeError, ValueError):
            return str(value)
    if declared_type == "REAL":
        try:
            return float(str(value).strip())
        except (TypeError, ValueError):
            return str(value)
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


class DatabaseImportService:
    """Imports tabular CSV/JSON files into isolated, application-managed SQLite tables."""

    def __init__(self, workspace_root: Path) -> None:
        self.workspace_root = workspace_root.resolve()

    def _resolve_source(self, relative_path: str) -> Path:
        if not isinstance(relative_path, str) or not relative_path.strip():
            raise ValueError("Provide a workspace-relative file path.")
        raw = Path(relative_path)
        if raw.is_absolute() or ".." in raw.parts:
            raise ValueError("Only safe workspace-relative paths are allowed.")
        target = (self.workspace_root / raw).resolve()
        if target == self.workspace_root or self.workspace_root not in target.parents:
            raise ValueError("The source file must be inside the Agent workspace.")
        cursor = self.workspace_root
        for part in raw.parts:
            cursor = cursor / part
            if cursor.is_symlink():
                raise ValueError("Symbolic links cannot be imported.")
        if not target.is_file():
            raise ValueError("The source file does not exist.")
        if target.suffix.lower() not in SUPPORTED_SUFFIXES:
            raise ValueError("Supported formats in this release are CSV and JSON. Excel support is not enabled yet.")
        if target.stat().st_size > MAX_IMPORT_BYTES:
            raise ValueError(f"File exceeds the {MAX_IMPORT_BYTES // (1024 * 1024)} MB import limit.")
        return target

    @staticmethod
    def _read_csv(path: Path) -> tuple[list[str], list[list[Any]]]:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            sample = handle.read(8192)
            handle.seek(0)
            try:
                dialect = csv.Sniffer().sniff(sample, delimiters=",;\\t|")
            except csv.Error:
                dialect = csv.excel
            reader = csv.reader(handle, dialect)
            try:
                headers = next(reader)
            except StopIteration:
                raise ValueError("The CSV file is empty.")
            rows = []
            for row in reader:
                if len(rows) >= MAX_IMPORT_ROWS:
                    raise ValueError(f"Import exceeds the {MAX_IMPORT_ROWS:,} row limit.")
                if len(row) < len(headers):
                    row.extend([None] * (len(headers) - len(row)))
                elif len(row) > len(headers):
                    row = row[:len(headers)]
                rows.append(row)
        return headers, rows

    @staticmethod
    def _read_json(path: Path) -> tuple[list[str], list[list[Any]]]:
        try:
            payload = json.loads(path.read_text(encoding="utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Invalid JSON file: {exc}") from exc
        if isinstance(payload, dict):
            for key in ("rows", "data", "records"):
                if isinstance(payload.get(key), list):
                    payload = payload[key]
                    break
        if not isinstance(payload, list) or not payload:
            raise ValueError("JSON must contain a non-empty array of objects (or an object with rows/data/records array).")
        if len(payload) > MAX_IMPORT_ROWS:
            raise ValueError(f"Import exceeds the {MAX_IMPORT_ROWS:,} row limit.")
        if not all(isinstance(row, dict) for row in payload):
            raise ValueError("Every JSON array item must be an object.")
        headers: list[str] = []
        for row in payload:
            for key in row:
                if key not in headers:
                    headers.append(str(key))
        return headers, [[row.get(key) for key in headers] for row in payload]

    def import_file(
        self,
        relative_path: str,
        *,
        table_name: str | None = None,
        mode: str = "create",
    ) -> dict[str, Any]:
        source = self._resolve_source(relative_path)
        if mode not in {"create", "append", "replace"}:
            raise ValueError("mode must be create, append, or replace.")
        if mode == "create" and table_name:
            base = _normalise_identifier(table_name, "dataset")
            requested = f"user_data_{base}"
        elif table_name:
            requested = f"user_data_{_normalise_identifier(table_name, 'dataset')}"
        else:
            requested = f"user_data_{_normalise_identifier(source.stem, 'dataset')}"
        if len(requested) > 63:
            requested = requested[:63]

        if source.suffix.lower() == ".csv":
            raw_headers, raw_rows = self._read_csv(source)
        else:
            raw_headers, raw_rows = self._read_json(source)
        columns = _normalise_columns(raw_headers)
        sample_values = [[row[i] if i < len(row) else None for row in raw_rows[:SAMPLE_ROWS_FOR_INFERENCE]] for i in range(len(columns))]
        types = [_infer_type(values, columns[index]) for index, values in enumerate(sample_values)]
        schema = [{"name": name, "type": kind} for name, kind in zip(columns, types)]
        import_id = str(uuid.uuid4())
        timestamp = now_iso()
        qtable = _quote(requested)

        with connect() as conn:
            existing = conn.execute(
                "SELECT import_id FROM sys_data_imports WHERE table_name=?", (requested,)
            ).fetchone()
            physical = conn.execute(
                "SELECT type FROM sqlite_master WHERE name=?", (requested,)
            ).fetchone()
            if mode == "create" and physical:
                raise ValueError(f"Table '{requested}' already exists. Choose append or replace only for a table created by this importer.")
            if mode in {"append", "replace"} and not existing:
                raise ValueError(f"Table '{requested}' is not registered as an imported dataset; refusing to modify it.")
            if mode == "append":
                prior = conn.execute(
                    "SELECT column_schema_json FROM sys_data_imports WHERE table_name=?", (requested,)
                ).fetchone()
                if json.loads(prior["column_schema_json"]) != schema:
                    raise ValueError("Append rejected: incoming column names or inferred data types do not match the existing dataset schema.")
            if mode == "replace":
                conn.execute(f"DROP TABLE {qtable}")
                conn.execute("DELETE FROM sys_data_imports WHERE table_name=?", (requested,))
                existing = None
            if not existing:
                ddl_columns = ", ".join(f"{_quote(col['name'])} {col['type']}" for col in schema)
                conn.execute(f"CREATE TABLE {qtable} ({ddl_columns})")
            placeholders = ", ".join("?" for _ in columns)
            insert_sql = f"INSERT INTO {qtable} ({', '.join(_quote(c) for c in columns)}) VALUES ({placeholders})"
            inserted = 0
            batch = []
            for row in raw_rows:
                batch.append(tuple(_coerce(row[i] if i < len(row) else None, types[i]) for i in range(len(columns))))
                if len(batch) >= 1000:
                    conn.executemany(insert_sql, batch)
                    inserted += len(batch)
                    batch.clear()
            if batch:
                conn.executemany(insert_sql, batch)
                inserted += len(batch)
            if mode == "append":
                conn.execute(
                    "UPDATE sys_data_imports SET row_count=row_count+?, source_filename=?, source_format=?, column_schema_json=?, import_mode='append', status='completed', error_message='', updated_at=? WHERE table_name=?",
                    (inserted, source.name, source.suffix.lower().lstrip("."), json.dumps(schema, ensure_ascii=False), timestamp, requested),
                )
            else:
                conn.execute(
                    "INSERT INTO sys_data_imports(import_id,source_filename,source_format,table_name,row_count,column_schema_json,import_mode,status,error_message,created_at,updated_at) VALUES(?,?,?,?,?,?,?,'completed','',?,?)",
                    (import_id, source.name, source.suffix.lower().lstrip("."), requested, inserted, json.dumps(schema, ensure_ascii=False), mode, timestamp, timestamp),
                )
        return {
            "success": True,
            "import_id": import_id,
            "source_file": source.name,
            "table_name": requested,
            "rows_imported": inserted,
            "columns": schema,
            "mode": mode,
            "database": "SQLite",
            "message": f"Imported {inserted:,} rows into {requested}.",
        }


def register_database_import_tool(manager: Any, workspace_root: Path) -> None:
    from .tool_manager import ToolManager

    importer = DatabaseImportService(workspace_root)
    manager.register(
        "import_file_to_database",
        (
            "Import a user-uploaded CSV or JSON file from the Agent workspace into the application's SQLite database. "
            "Creates a dedicated user_data_* table by default. Use mode=create for a new table, append only when "
            "the existing table was created by this importer and the schema matches, or replace only for an "
            "importer-managed table. Never use this tool to alter system tables. Ask the user before importing "
            "if the source file, target table, or overwrite intent is ambiguous."
        ),
        {
            "type": "object",
            "properties": {
                "file_path": {"type": "string", "description": "Workspace-relative path returned by the upload/file listing API."},
                "table_name": {"type": "string", "description": "Optional table suffix; final name is prefixed with user_data_."},
                "mode": {"type": "string", "enum": ["create", "append", "replace"], "description": "create a new table, append to an importer-managed table, or replace an importer-managed table."}
            },
            "required": ["file_path"],
            "additionalProperties": False
        },
        lambda args: importer.import_file(
            args["file_path"],
            table_name=args.get("table_name"),
            mode=args.get("mode", "create"),
        ),
    )
