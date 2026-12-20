from __future__ import annotations

VERSION = 27
NAME = "task_specifications"


def load_sql() -> str:
    # V2.21.0.0: a Task carries a structured specification (goal, inputs, method,
    # outputs, out_of_scope, checks); a Project keeps the planner's overall approach.
    return """
    ALTER TABLE sys_tasks ADD COLUMN spec_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(spec_json));
    ALTER TABLE sys_projects ADD COLUMN planning_approach TEXT NOT NULL DEFAULT '';
    """
