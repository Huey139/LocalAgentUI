from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from .. import database
from ..db.bootstrap import initialize_database
from ..services.resource_registry import register_file, list_resources, resolve_rolling_window, create_project_requirement, bind_resource_to_project, bind_resource_to_task, project_data_readiness


class GlobalResourceRegistryV2102Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db_patch = patch.object(database, 'DB_PATH', self.root / 'test.db')
        self.db_patch.start()
        initialize_database()

    def tearDown(self):
        self.db_patch.stop()
        self.temp.cleanup()

    def test_uploaded_csv_is_registered_as_global_dataset(self):
        source = self.root / 'sales.csv'
        source.write_text('date,revenue\n2025-01-01,10\n2025-02-01,20\n', encoding='utf-8')
        resource = register_file(source, 'sales.csv')
        self.assertEqual(resource['resource_type'], 'dataset')
        self.assertEqual(resource['inspection_status'], 'inspected')
        self.assertEqual(resource['row_count'], 2)
        self.assertEqual(len(list_resources()), 1)

    def test_unsupported_file_is_registered_but_not_data_ready(self):
        source = self.root / 'sales.xlsx'
        source.write_bytes(b'not-an-xlsx')
        resource = register_file(source, 'sales.xlsx')
        self.assertEqual(resource['inspection_status'], 'unsupported')
        self.assertEqual(resource['access_status'], 'unsupported')

    def test_latest_24_month_window_is_resolved_dynamically(self):
        result = resolve_rolling_window('2026-11-30', 24, 'months')
        self.assertEqual(result['start_date'], '2024-12-30')
        self.assertEqual(result['end_date'], '2026-11-30')
        self.assertEqual(result['reference_date'], '2026-11-30')

    def test_invalid_rolling_window_is_rejected(self):
        with self.assertRaises(ValueError):
            resolve_rolling_window('2026-11-30', 0, 'months')

    def test_global_resource_can_be_reused_by_multiple_projects_and_bound_to_task(self):
        from ..database import connect, now_iso
        stamp = now_iso()
        with connect() as conn:
            for pid in ('project-a', 'project-b'):
                conn.execute("INSERT INTO sys_projects(id,name,created_at,updated_at) VALUES(?,?,?,?)", (pid, pid, stamp, stamp))
            conn.execute("INSERT INTO sys_tasks(id,project_id,name,created_at,updated_at) VALUES('task-a','project-a','Analyse Sales',?,?)", (stamp, stamp))
        source = self.root / 'sales.csv'
        source.write_text('date,revenue\n2025-01-01,10\n', encoding='utf-8')
        resource = register_file(source, 'sales.csv')
        req = create_project_requirement('project-a', 'Historical sales', {'time_window': {'mode': 'rolling_window', 'period': 24, 'unit': 'months'}})
        bind_resource_to_project('project-a', resource['resource_id'], 'Forecast input', {'satisfies_requirement_ids': [req['requirement_id']]})
        bind_resource_to_project('project-b', resource['resource_id'], 'Reusable sales source')
        task_binding = bind_resource_to_task('task-a', resource['resource_id'], {'time_filter': {'mode': 'rolling_window', 'period': 24, 'unit': 'months'}})
        self.assertEqual(task_binding['access_status'], 'granted')
        self.assertIsNotNone(task_binding['resource_version_id'])
        self.assertEqual(project_data_readiness('project-a')['status'], 'ready')
        self.assertEqual(project_data_readiness('project-b')['status'], 'not_assessed')


if __name__ == '__main__':
    unittest.main()
