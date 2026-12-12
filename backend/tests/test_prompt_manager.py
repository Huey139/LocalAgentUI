"""Tests for layered prompt assembly."""
import unittest

from backend.prompts.prompt_manager import assemble_main_agent_prompt
from backend.context.context_manager import build_session_context


class PromptManagerTests(unittest.TestCase):
    def test_main_agent_prompt_assembles_ordered_layers(self):
        prompt = assemble_main_agent_prompt(
            project_context={"project_root": "/tmp/project", "read_enabled": True, "write_enabled": False},
            session_context=build_session_context(
                conversation_id="chat-test", model="local-model", context_files=["notes.md"]
            ),
        )
        positions = [prompt.index(f"# P{i} —") for i in range(6)]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("Team Lead", prompt)
        self.assertIn("not the Product Owner", prompt)
        self.assertIn("Write=off", prompt)
        self.assertIn("Chat=chat-test", prompt)
        self.assertLess(len(prompt), 12500)

    def test_main_agent_prompt_contains_runtime_truthfulness_constraints(self):
        prompt = assemble_main_agent_prompt()
        self.assertIn("Never invent UI controls", prompt)
        self.assertIn("Claim submitted/saved/approved/created/opened/completed only with evidence", prompt)
        self.assertIn("Never invent UI controls, pages, routes, endpoints, URLs", prompt)

    def test_compact_task_planning_prompt_omits_full_agent_manual(self):
        from backend.context.conversation_manager import estimate_tokens
        regular = assemble_main_agent_prompt(project_id=None)
        compact = assemble_main_agent_prompt(
            project_id=None,
            compact_task_planning=True,
            user_request="将本项目拆分成 task",
        )
        self.assertIn("create_project_task_plan", compact)
        self.assertIn("Project Planner", compact)
        self.assertNotIn("Main Agent owns requirements, task decomposition", compact)
        self.assertNotIn("Registered Specialist IDs", compact)
        self.assertLess(estimate_tokens(compact), estimate_tokens(regular))

    def test_user_request_layer_is_optional_and_explicit(self):
        prompt = assemble_main_agent_prompt(user_request="Inspect the task plan")
        self.assertIn("# P6 — Current User Request", prompt)
        self.assertIn("Inspect the task plan", prompt)


if __name__ == "__main__":
    unittest.main()


def test_main_agent_execution_instructions_automate_initial_task_plan_and_routine_setup():
    from pathlib import Path
    role = Path(__file__).resolve().parents[1] / "prompts" / "roles" / "main_agent.md"
    content = role.read_text(encoding="utf-8")
    assert "do not ask the product owner to approve routine planning" in content.lower()
    assert "`not_assessed` is not a universal data blocker" in content
    assert "Specialist result review is Main Agent quality control" in content


def test_execution_start_tool_contract_no_longer_requests_routine_task_plan_approval():
    from pathlib import Path
    source = Path(__file__).resolve().parents[1] / "main.py"
    content = source.read_text(encoding="utf-8")
    assert "automatically derive and save the initial actionable Task Plan" in content
    assert "do not ask the user to approve routine decomposition" in content
    assert "The saved Task Plan remains pending Product Owner approval" not in content
