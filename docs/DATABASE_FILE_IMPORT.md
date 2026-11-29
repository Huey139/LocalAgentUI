# Database File Import (V2.7)

## Current flow

1. Upload a file through the existing Files workspace UI/API (`POST /api/files/upload`).
2. The file is stored under the configured Agent workspace.
3. Ask Main Agent to import the uploaded CSV/JSON file into the application database.
4. Main Agent invokes `import_file_to_database`.
5. The importer validates the workspace-relative path, reads the file, creates a dedicated `user_data_*` SQLite table, and records import metadata in `sys_data_imports`.

## Supported in this release

- CSV (`.csv`), UTF-8 / UTF-8 with BOM.
- JSON (`.json`): an array of objects, or an object containing a `rows`, `data`, or `records` array.
- Up to 50 MB and 500,000 rows per import.
- Inferred SQLite column types: INTEGER, REAL, TEXT.
- Modes: `create`, `append`, `replace`.

## Safety rules

- Imported tables are always prefixed with `user_data_`.
- System tables cannot be overwritten by this tool.
- `append` and `replace` are restricted to tables registered in `sys_data_imports`.
- `append` requires an exact matching column/type schema.
- Imports execute transactionally; a failed import rolls back its table/data changes.
- Project association is intentionally not implemented in this phase.

## Example request

"Import `uploads/monthly_sales.csv` into the database as table `monthly_sales`."

The resulting table is `user_data_monthly_sales`. The tool returns the imported row count, table name, and inferred column schema.

Excel/XLSX parsing, preview/mapping UI, project linkage, and data versioning are deferred.
