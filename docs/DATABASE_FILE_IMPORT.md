# Importing files into the database

## Current flow

1. Put the file in the workspace (Workspace page, or `POST /api/files/upload`).
2. The file is stored under the configured Agent workspace.
3. Ask Main Agent to import the uploaded CSV/JSON file into the application database.
4. The Main Agent (or a Specialist with the database-modify capability) calls `import_file_to_database`.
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
- Imported tables are not linked to a project.

## Example request

"Import `uploads/monthly_sales.csv` into the database as table `monthly_sales`."

The resulting table is `user_data_monthly_sales`. The tool returns the imported row count, table name, and inferred column schema.

Excel files are not imported directly: ask for the sheet to be saved as CSV first (the Excel and file-export tools can do this), then import the CSV. A preview and column-mapping step, project linkage and data versioning are not built.
