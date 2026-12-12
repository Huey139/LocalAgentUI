from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from backend.main import _build_csv_context_summary, _context_category_breakdown
from backend.context.conversation_manager import estimate_tokens


class ContextBudgetCsvV21115Tests(unittest.TestCase):
    def test_csv_context_is_profile_not_raw_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sales.csv"
            path.write_text("date,revenue,region\n2026-01-01,10,A\n2026-02-01,20,B\n", encoding="utf-8")
            summary = _build_csv_context_summary(path, "sales.csv")
        self.assertIn("Rows: 2", summary)
        self.assertIn("revenue: numeric", summary)
        self.assertIn('"revenue": "10"', summary)
        self.assertNotIn("date,revenue,region\n2026-01-01,10,A", summary)

    def test_no_project_p4_is_not_counted_as_project_context_and_p5_is_separate(self):
        prompt = "\n\n---\n\n".join([
            "# P1 — System\nbase instructions",
            "# P4 — Project Instructions\nThis request is not associated with a project.",
            "# P5 — Session and Task Context\nChat=abc | Project=none",
        ])
        result = _context_category_breakdown(prompt, "hello", [{"role": "system", "content": prompt}, {"role": "user", "content": "hello"}])
        self.assertEqual(result["project_context_tokens"], 0)
        self.assertGreater(result["session_context_tokens"], 0)

    def test_context_breakdown_reports_distinct_categories(self):
        prompt = "\n\n---\n\n".join([
            "# P1 — System\nbase",
            "# P4 — Project Instructions\nActual project rules",
            "# P5 — Session and Task Context\nChat=abc",
        ])
        result = _context_category_breakdown(prompt, "request", [{"role": "system", "content": prompt}, {"role": "user", "content": "request"}])
        self.assertGreater(result["project_context_tokens"], 0)
        self.assertGreater(result["session_context_tokens"], 0)
        self.assertIn("tool_schema_tokens", result)


if __name__ == "__main__":
    unittest.main()
