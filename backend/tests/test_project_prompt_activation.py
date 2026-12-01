"""Regression tests for the single-active Project Prompt version invariant."""
import tempfile
import unittest
from pathlib import Path

from backend import project_prompts


class ProjectPromptActivationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.original_root = project_prompts.PROMPT_ROOT
        project_prompts.PROMPT_ROOT = Path(self.temp.name)

    def tearDown(self):
        project_prompts.PROMPT_ROOT = self.original_root
        self.temp.cleanup()

    def test_activation_keeps_exactly_one_active_and_supersedes_previous(self):
        project_prompts.initialise_project_prompt(
            "project-1", {"name": "Test Project", "objective": "Test objective"}, {}
        )
        first = project_prompts.activate_project_prompt("project-1", version=1)
        self.assertEqual(first["active_version"], 1)

        second = project_prompts.update_project_prompt(
            "project-1", "# Prompt v2\\nUpdated instructions", "Create v2"
        )
        self.assertEqual(second["active_version"], 1)
        second = project_prompts.activate_project_prompt("project-1", version=2)
        statuses = {item["version"]: item["status"] for item in second["versions"]}
        self.assertEqual(statuses, {1: "superseded", 2: "active"})
        self.assertEqual(second["active_version"], 2)

        first_again = project_prompts.activate_project_prompt("project-1", version=1)
        statuses = {item["version"]: item["status"] for item in first_again["versions"]}
        self.assertEqual(statuses, {1: "active", 2: "superseded"})
        self.assertEqual(first_again["active_version"], 1)
        loaded, meta = project_prompts.load_project_prompt("project-1")
        self.assertEqual(meta["active_version"], 1)
        self.assertIn("Prompt version: 1", loaded)
        self.assertIn("Test Project", loaded)

    def test_activating_older_version_preserves_newer_pending_candidate(self):
        project_prompts.initialise_project_prompt(
            "project-2", {"name": "Test Project", "objective": "Test objective"}, {}
        )
        project_prompts.activate_project_prompt("project-2", version=1)
        project_prompts.update_project_prompt(
            "project-2", "# Prompt v2\\nDraft instructions", "Candidate v2"
        )
        result = project_prompts.activate_project_prompt("project-2", version=1)
        statuses = {item["version"]: item["status"] for item in result["versions"]}
        self.assertEqual(statuses, {1: "active", 2: "pending_review"})
        self.assertEqual(result["active_version"], 1)
        loaded, meta = project_prompts.load_project_prompt("project-2")
        self.assertEqual(meta["active_version"], 1)
        self.assertIn("Test Project", loaded)


if __name__ == "__main__":
    unittest.main()
