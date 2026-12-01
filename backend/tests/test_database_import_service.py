from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from .. import database
from ..services.database_import_service import DatabaseImportService


class DatabaseImportServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.db_path = self.root / "test.db"
        self.db_patch = patch.object(database, "DB_PATH", self.db_path)
        self.db_patch.start()
        with database.connect() as conn:
            conn.execute("""
                CREATE TABLE sys_data_imports (
                    import_id TEXT PRIMARY KEY,
                    source_filename TEXT NOT NULL,
                    source_format TEXT NOT NULL,
                    table_name TEXT NOT NULL UNIQUE,
                    row_count INTEGER NOT NULL DEFAULT 0,
                    column_schema_json TEXT NOT NULL,
                    import_mode TEXT NOT NULL,
                    status TEXT NOT NULL,
                    error_message TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)
        self.service = DatabaseImportService(self.workspace)

    def tearDown(self):
        self.db_patch.stop()
        self.temp_dir.cleanup()

    def test_csv_import_creates_user_table_and_persists_rows(self):
        source = self.workspace / "sales.csv"
        source.write_text("Customer ID,Revenue,Active\n001,12.5,true\n002,20,false\n", encoding="utf-8")
        result = self.service.import_file("sales.csv")
        self.assertTrue(result["success"])
        self.assertEqual(result["table_name"], "user_data_sales")
        self.assertEqual(result["rows_imported"], 2)
        with database.connect() as conn:
            rows = conn.execute('SELECT * FROM "user_data_sales" ORDER BY "customer_id"').fetchall()
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["revenue"], 12.5)
            meta = conn.execute("SELECT row_count FROM sys_data_imports WHERE table_name='user_data_sales'").fetchone()
            self.assertEqual(meta["row_count"], 2)

    def test_append_requires_registered_table_and_matching_schema(self):
        (self.workspace / "a.csv").write_text("id,value\n1,A\n", encoding="utf-8")
        (self.workspace / "b.csv").write_text("id,value\n2,B\n", encoding="utf-8")
        self.service.import_file("a.csv")
        result = self.service.import_file("b.csv", table_name="a", mode="append")
        self.assertEqual(result["rows_imported"], 1)
        with database.connect() as conn:
            count = conn.execute('SELECT COUNT(*) FROM "user_data_a"').fetchone()[0]
            self.assertEqual(count, 2)

    def test_json_import_accepts_array_of_objects(self):
        (self.workspace / "items.json").write_text(json.dumps([{"sku": "A1", "qty": 3}, {"sku": "B2", "qty": 4}]), encoding="utf-8")
        result = self.service.import_file("items.json")
        self.assertEqual(result["rows_imported"], 2)
        self.assertEqual(result["table_name"], "user_data_items")

    def test_import_table_name_is_always_namespaced(self):
        (self.workspace / "bad.csv").write_text("id\\n1\\n", encoding="utf-8")
        result = self.service.import_file("bad.csv", table_name="sys_projects")
        self.assertEqual(result["table_name"], "user_data_sys_projects")


    def test_identifier_columns_preserve_leading_zeroes(self):
        (self.workspace / "codes.csv").write_text("customer_id,amount\n001,10\n002,20\n", encoding="utf-8")
        self.service.import_file("codes.csv")
        with database.connect() as conn:
            value = conn.execute('SELECT customer_id FROM "user_data_codes" ORDER BY customer_id').fetchone()[0]
            self.assertEqual(value, "001")

    def test_path_traversal_is_rejected(self):
        with self.assertRaises(ValueError):
            self.service.import_file("../outside.csv")

    def test_replace_only_operates_on_importer_managed_table(self):
        (self.workspace / "first.csv").write_text("id\n1\n", encoding="utf-8")
        (self.workspace / "second.csv").write_text("id\n9\n", encoding="utf-8")
        self.service.import_file("first.csv")
        result = self.service.import_file("second.csv", table_name="first", mode="replace")
        self.assertEqual(result["rows_imported"], 1)
        with database.connect() as conn:
            value = conn.execute('SELECT id FROM "user_data_first"').fetchone()[0]
            self.assertEqual(value, "9")


if __name__ == "__main__":
    unittest.main()
