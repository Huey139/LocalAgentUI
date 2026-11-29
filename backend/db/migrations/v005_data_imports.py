from __future__ import annotations

VERSION = 5
NAME = "database_file_imports"


def load_sql() -> str:
    return """
    CREATE TABLE IF NOT EXISTS sys_data_imports (
        import_id TEXT PRIMARY KEY,
        source_filename TEXT NOT NULL,
        source_format TEXT NOT NULL,
        table_name TEXT NOT NULL UNIQUE,
        row_count INTEGER NOT NULL DEFAULT 0 CHECK (row_count >= 0),
        column_schema_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(column_schema_json)),
        import_mode TEXT NOT NULL CHECK (import_mode IN ('create','append','replace')),
        status TEXT NOT NULL CHECK (status IN ('completed','failed')),
        error_message TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_sys_data_imports_created
        ON sys_data_imports(created_at DESC);
    """
