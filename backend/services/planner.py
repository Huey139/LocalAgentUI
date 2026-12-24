"""Task planning in steps (V2.22.4.0, reshaped in V2.22.5.0).

The planner decides WHAT is delivered and how the Tasks fit together; it does not decide
technical details it cannot know yet. Following the published practice of Anthropic
(planner specifies deliverables, "done" is agreed right before the work, judged on the
outcome) and OpenAI (start simple, add guardrails from observed failures):

1. THINK (Thinking on, free text): the plan in prose — Tasks, order, what each reads and
   writes, a suggested approach, and which requirements each delivers.
2. INTERFACE (small structured output): every Task's key, name, dependencies, input files
   and output files. This is what all Tasks share.
3. BRIEF (small structured output, one per Task, never blocking): the Task's goal, expected
   contents of each output, a suggested approach, what it must not do, and when it is done.
   If a brief fails, the interface summary stands in.
4. CHECK (code): only problems that make the plan impossible to run block it (an input that
   never exists, a Task with no output). Everything else becomes notes on the Task.

Acceptance checks are not written here: the Specialist proposes them after reading the real
data (propose_acceptance), and QA judges the result. The model call is injected (call_model),
so the pipeline is testable without Ollama.
"""
from __future__ import annotations

import json
import re
from typing import Any, Awaitable, Callable

from . import task_spec

CallModel = Callable[..., Awaitable[str]]   # (messages, *, schema=None, think=False, num_predict=...) -> content


def _in_project_language(system: str) -> str:
    """V2.22.11.0: the plan and the briefs are shown to the user, so they follow the project text language
    (Settings → Language unless LOCAL_AGENT_PROJECT_TEXT_LANGUAGE says otherwise)."""
    from .quick_project import project_text_language_name
    name = project_text_language_name() or "the user's language"
    if name == "English":
        return system
    return system.replace("plain English prose", f"plain prose in {name}").replace("Write in English;", f"Write in {name};")

THINK_SYSTEM = (
    "You plan a project for small local Specialist agents. Think it through, then write the plan in plain English prose "
    "(no JSON). Cover:\n"
    "1. The Tasks: as few as the work needs, each with a clear deliverable; a later Task reads earlier outputs. Add a final QA "
    "Task only when the requirements ask for an overall check.\n"
    "2. For every Task: what it reads (the user's files or an earlier Task's output), what it writes (file names, and for tables "
    "the columns you expect), a suggested approach, and what would show the result is right.\n"
    "3. Which requirement codes (R1, R2, …) each Task delivers; every requirement needs a Task.\n"
    "Use the real names from DATA and keep file names exactly as the requirements give them. Decide what is delivered; leave "
    "details that depend on looking at the data to the Specialist. Be specific and brief."
)

INTERFACE_SCHEMA = {
    "type": "object",
    "properties": {
        "approach": {"type": "string"},
        "tasks": {"type": "array", "items": {"type": "object", "properties": {
            "task_key": {"type": "string"},
            "name": {"type": "string"},
            "summary": {"type": "string"},
            "requirements": {"type": "array", "items": {"type": "string"}},
            "depends_on": {"type": "array", "items": {"type": "string"}},
            "inputs": {"type": "array", "items": {"type": "string"}},
            "outputs": {"type": "array", "items": {"type": "object", "properties": {
                "file": {"type": "string"},
                "columns": {"type": "array", "items": {"type": "string"}},
                "content": {"type": "string"},
            }, "required": ["file"]}},
            "capability": {"type": "string"},
            "effort": {"type": "string", "enum": ["small", "medium", "large"]},
        }, "required": ["task_key", "name", "inputs", "outputs"]}},
    },
    "required": ["approach", "tasks"],
}

INTERFACE_SYSTEM = (
    "Turn the PLAN into the interface between its Tasks. Answer with JSON only, matching the schema. For every Task: task_key "
    "(T1, T2, …), name, a one-sentence summary, the requirement codes it delivers, depends_on (task_keys whose outputs it reads), "
    "inputs (file names it reads), outputs (each file it writes; for CSV files list the exact columns; content = what the file must "
    "contain), capability (one of CAPABILITIES) and effort (small / medium / large). Copy file and column names exactly from the plan. "
    "approach = two or three sentences on how the Tasks fit together."
)


BRIEF_SCHEMA = {
    "type": "object",
    "properties": {
        "goal": {"type": "string"},
        "description": {"type": "string"},
        "approach": {"type": "array", "items": {"type": "string"}},
        "outputs": {"type": "array", "items": {"type": "object", "properties": {
            "file": {"type": "string"}, "must_contain": {"type": "string"}}, "required": ["file", "must_contain"]}},
        "key_choices": {"type": "array", "items": {"type": "string"}},
        "out_of_scope": {"type": "array", "items": {"type": "string"}},
        "done_when": {"type": "string"},
    },
    "required": ["goal", "description", "approach", "outputs", "done_when"],
}

BRIEF_SYSTEM = (
    "Write the brief of ONE Task (THIS TASK) for the Specialist who will do it, as JSON matching the schema. It reads only this "
    "brief, so make it complete on its own: goal (one sentence), description (two or three sentences), approach (2-6 suggested "
    "steps; the Specialist may adapt them after looking at the data), outputs (every file in THIS TASK's outputs with what it must "
    "contain), key_choices (choices the user's requirements fix, e.g. a model, a baseline, a filter, a seed), out_of_scope (work "
    "other Tasks do) and done_when (how anyone can tell the Task is finished). Write in English; keep file, column and category "
    "names exactly as given."
)


def _json(content: str) -> dict[str, Any] | None:
    text = str(content or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    try:
        data = json.loads(text)
    except ValueError:
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if not match:
            return None
        try:
            data = json.loads(match.group(0))
        except ValueError:
            return None
    return data if isinstance(data, dict) else None


def describe_data(facts: dict[str, dict[str, Any]], column_types: dict[str, dict[str, Any]] | None = None) -> str:
    lines = []
    for name, fact in facts.items():
        line = f"- {name}: {fact.get('rows')} rows; columns: {', '.join(fact.get('columns') or [])}"
        if fact.get("first_month"):
            line += f"; {fact.get('months')} months from {fact['first_month']} to {fact['last_month']}"
        types = (column_types or {}).get(name)
        if types:
            line += f"; pandas types: {json.dumps(types, ensure_ascii=False)[:600]}"
        lines.append(line)
    return "\n".join(lines) or "- (no uploaded data)"


def think_messages(objective: str, requirements: list[dict[str, Any]], data: str, capabilities: list[str]) -> list[dict[str, str]]:
    checklist = "\n".join(f"{item['code']}. {item['text']}" for item in requirements) or "(none)"
    user = (f"OBJECTIVE:\n{objective}\n\nREQUIREMENTS:\n{checklist}\n\nDATA:\n{data}\n\n"
            f"CAPABILITIES of the available Specialists: {', '.join(capabilities)}")
    return [{"role": "system", "content": _in_project_language(THINK_SYSTEM)}, {"role": "user", "content": user}]


def interface_messages(plan_text: str, capabilities: list[str]) -> list[dict[str, str]]:
    return [{"role": "system", "content": INTERFACE_SYSTEM},
            {"role": "user", "content": f"PLAN:\n{plan_text}\n\nCAPABILITIES: {', '.join(capabilities)}"}]


def brief_messages(task: dict[str, Any], interface: dict[str, Any], plan_text: str, data: str,
                   requirements: list[dict[str, Any]]) -> list[dict[str, str]]:
    owned = {str(code) for code in task.get("requirements") or []}
    wording = "\n".join(f"{item['code']}. {item['text']}" for item in requirements if item["code"] in owned) or "(see plan)"
    shared = json.dumps({"approach": interface.get("approach"), "tasks": [
        {key: item.get(key) for key in ("task_key", "name", "summary", "depends_on", "inputs", "outputs")} for item in interface.get("tasks") or []
    ]}, ensure_ascii=False)
    visible = {key: value for key, value in task.items() if not key.startswith("_")}
    user = (f"PLAN (prose):\n{plan_text[:3500]}\n\nINTERFACE (all Tasks):\n{shared}\n\nDATA:\n{data}\n\n"
            f"THIS TASK: {json.dumps(visible, ensure_ascii=False)}\nRequirements it delivers (user's words):\n{wording}")
    return [{"role": "system", "content": _in_project_language(BRIEF_SYSTEM)}, {"role": "user", "content": user}]


def task_payload(task: dict[str, Any], brief: dict[str, Any] | None) -> dict[str, Any]:
    """The interface entry and its brief as one create_project_task_plan task. The interface decides
    which files the Task reads and writes; the brief adds the words."""
    brief = brief or {}
    described = {str(item.get("file")): str(item.get("must_contain") or "") for item in brief.get("outputs") or []
                 if isinstance(item, dict) and item.get("file")}
    outputs = []
    for declared in task.get("outputs") or []:
        name = str(declared.get("file") or "")
        if not name:
            continue
        columns = ", ".join(declared.get("columns") or [])
        text = described.get(name) or ((f"columns: {columns}. " if columns else "") + str(declared.get("content") or ""))
        entry = {"file": name, "must_contain": text.strip()}
        if declared.get("columns"):
            entry["columns"] = [str(column) for column in declared["columns"]]
        outputs.append(entry)
    summary = str(task.get("summary") or "")
    payload = {
        "task_key": str(task["task_key"]), "name": str(task.get("name") or task["task_key"]),
        "description": str(brief.get("description") or summary),
        "completion_criteria": str(brief.get("done_when") or ""),
        "requirements": [str(code) for code in task.get("requirements") or []],
        "required_capabilities": [str(task["capability"])] if task.get("capability") else [],
        "goal": str(brief.get("goal") or summary),
        "inputs": [{"file": str(name), "columns": [], "source": _source_of(name, task)} for name in task.get("inputs") or []],
        "method": [str(step) for step in brief.get("approach") or []],
        "pinned_choices": [str(item) for item in brief.get("key_choices") or []],
        "outputs": outputs,
        "out_of_scope": [str(item) for item in brief.get("out_of_scope") or []],
        "deliverables": [item["file"] for item in outputs],
    }
    if task.get("effort") in ("small", "medium", "large"):
        payload["effort"] = task["effort"]
    return payload


def _source_of(name: str, task: dict[str, Any]) -> str:
    return str((task.get("_producers") or {}).get(name) or "upload")


def interface_problems(interface: dict[str, Any], available: set[str]) -> list[str]:
    """Checks on the interface itself: unique keys and files, known dependencies, every input available."""
    problems: list[str] = []
    tasks = interface.get("tasks") or []
    keys = [str(item.get("task_key") or "") for item in tasks]
    if not tasks:
        return ["the interface has no Tasks"]
    if len(set(keys)) != len(keys) or "" in keys:
        problems.append("task_key values must be unique and non-empty")
    producers: dict[str, str] = {}
    for item in tasks:
        for output in item.get("outputs") or []:
            name = str(output.get("file") or "")
            if name in producers and producers[name] != item.get("task_key"):
                problems.append(f"{name} is written by both {producers[name]} and {item.get('task_key')}")
            producers.setdefault(name, str(item.get("task_key")))
    lowered = {name.lower() for name in available}
    for item in tasks:
        for dependency in item.get("depends_on") or []:
            if dependency not in keys:
                problems.append(f"{item.get('task_key')} depends on unknown task {dependency}")
        for name in item.get("inputs") or []:
            if name not in producers and name.lower() not in lowered:
                problems.append(f"{item.get('task_key')} reads {name}, which is neither uploaded data nor an output of another Task")
    return problems


def link_producers(interface: dict[str, Any]) -> dict[str, Any]:
    """Record which Task produces each input, and add the dependency if it is missing."""
    producers = {str(output.get("file")): str(item.get("task_key")) for item in interface.get("tasks") or [] for output in item.get("outputs") or []}
    for item in interface.get("tasks") or []:
        item["_producers"] = {name: producers[name] for name in item.get("inputs") or [] if name in producers and producers[name] != item.get("task_key")}
        for producer in item["_producers"].values():
            if producer not in (item.get("depends_on") or []):
                item.setdefault("depends_on", []).append(producer)
    return interface


async def plan_project(call_model: CallModel, *, project_id: str, objective: str, requirements: list[dict[str, Any]],
                       facts: dict[str, dict[str, Any]], available_files: set[str], capabilities: list[str],
                       column_types: dict[str, dict[str, Any]] | None = None, log: Callable[[str], None] | None = None) -> dict[str, Any]:
    """Run the pipeline. Returns {"tasks", "dependencies", "approach", "plan_text", "rounds"} or {"error", ...}."""
    from ..project_api import plan_problems
    say = log or (lambda _message: None)
    data = describe_data(facts, column_types)

    plan_text = (await call_model(think_messages(objective, requirements, data, capabilities), think=True, num_predict=12000)).strip()
    if not plan_text:
        say("thinking step gave no text; asking again with a shorter brief")
        plan_text = (await call_model(think_messages(objective, requirements, data, capabilities)
                                      + [{"role": "user", "content": "Keep the reasoning short and write the plan."}],
                                      think=True, num_predict=12000)).strip()
    if not plan_text:
        return {"error": "the planning model gave no plan text"}
    say(f"plan written ({len(plan_text)} characters)")

    interface = None
    for attempt in range(2):
        interface = _json(await call_model(interface_messages(plan_text, capabilities), schema=INTERFACE_SCHEMA, num_predict=4096))
        problems = interface_problems(interface or {}, available_files) if interface else ["no usable interface JSON"]
        if not problems:
            break
        say(f"interface problems: {problems[:3]}")
        plan_text += "\n\nCORRECTIONS NEEDED: " + "; ".join(problems[:8])
        interface = None
    if not interface:
        return {"error": "the Tasks and their files could not be settled", "plan_text": plan_text}
    interface = link_producers(interface)
    say(f"interface: {len(interface['tasks'])} tasks")

    briefs: dict[str, dict[str, Any]] = {}
    for item in interface["tasks"]:
        key = str(item["task_key"])
        try:
            briefs[key] = _json(await call_model(brief_messages(item, interface, plan_text, data, requirements),
                                                 schema=BRIEF_SCHEMA, num_predict=2048)) or {}
        except Exception as exc:   # a brief is words for the Specialist; the interface still stands
            say(f"brief for {key} failed ({type(exc).__name__}); using the interface summary")
            briefs[key] = {}
        if not briefs[key]:
            say(f"brief for {key} was empty; using the interface summary")
    tasks = [task_payload(item, briefs.get(str(item["task_key"]))) for item in interface["tasks"]]
    dependencies = [{"task_key": str(item["task_key"]), "depends_on": str(dep)}
                    for item in interface["tasks"] for dep in dict.fromkeys(item.get("depends_on") or [])]
    result = {"tasks": tasks, "dependencies": dependencies, "approach": str(interface.get("approach") or ""), "plan_text": plan_text}
    blocking = plan_problems(project_id, tasks)
    if blocking:
        say("plan cannot run: " + " | ".join(problem for items in blocking.values() for problem in items)[:1500])
        result["error"] = "the plan cannot be executed as written"
        result["problems"] = blocking
    return result
