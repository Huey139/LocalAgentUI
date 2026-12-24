"""Task specifications (V2.21.0.0).

A plan used to give each Task a name, a short description and completion
criteria. In a test project four of six Tasks had to be rewritten by hand before
a Specialist could do them: the description never said which file and columns to
read, how to do the work, what earlier Tasks had produced, what the output had to
contain or what not to do. The planner was told to keep descriptions short, and
the plan tool had nowhere to put any of that.

A Task now carries a structured specification:

    goal          one sentence: what this Task achieves
    inputs        [{file, columns, source}]  source = a task_key, "upload" or "existing"
    method        2-8 concrete steps
    outputs       [{file, must_contain}]
    out_of_scope  work this Task must not do (it belongs to other Tasks)
    checks        acceptance checks QA can verify one by one
    pinned_choices  choices that change the numbers (missing values, baselines, seed)
    checks        structured catalogue checks the SYSTEM runs (V2.22.0.0)
    review_points questions about the method QA answers by reading the script
    reproducibility exact | tolerance | stochastic
    effort          small | medium | large: sets the Specialist's tool rounds and time

The planner must fill it, the backend validates it (and derives dependencies from
inputs), the Specialist receives it in full, the system runs the checks, and QA reviews the
method against the review points.
"""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from typing import Any

SPEC_KEYS = ("goal", "inputs", "method", "pinned_choices", "outputs", "out_of_scope", "checks", "review_points", "reproducibility", "effort",
             "acceptance", "planning_notes", "acceptance_checks", "acceptance_source")
REPRODUCIBILITY = ("exact", "tolerance", "stochastic")
EFFORT = ("small", "medium", "large")


def _checks_description() -> str:
    from ..orchestration.checks import catalogue_text
    return ("Structured acceptance checks the SYSTEM runs on the deliverables, chosen only from this catalogue "
            "(one object per check: {\"type\": ..., params}). Values are referenced as {\"file\", \"column\", "
            "\"where\": {col: value}} or {\"file\", \"key\"} for JSON. The system already checks that each output "
            "exists, listed columns and 't from 1 to N'; add checks that prove the RESULT is right "
            "(totals preserved, formula consistency, plausible range, recompute):\n" + catalogue_text())


SCHEMA_PROPERTIES: dict[str, Any] = {
    "goal": {"type": "string", "description": "One sentence: what this Task achieves."},
    "inputs": {"type": "array", "description": "Every file this Task reads.", "items": {"type": "object", "properties": {
        "file": {"type": "string"},
        "columns": {"type": "array", "items": {"type": "string"}, "description": "Columns/fields used, for data files."},
        "source": {"type": "string", "description": "task_key of the Task that produces it, \"upload\" for a file the user attached, or \"existing\"."},
    }, "required": ["file", "source"]}},
    "method": {"type": "array", "minItems": 2, "maxItems": 8, "items": {"type": "string"},
               "description": "Concrete steps a Specialist with no other context can follow: which calculation, grouping, model, chart, library."},
    "pinned_choices": {"type": "array", "items": {"type": "string"},
                       "description": "Choices that change the numbers, fixed here so the result is reproducible: missing values, baselines, time range, filters, train/test split, random seed."},
    "outputs": {"type": "array", "minItems": 1, "items": {"type": "object", "properties": {
        "file": {"type": "string"},
        "must_contain": {"type": "string", "description": "Columns, sections or values the file must contain (e.g. 'columns: month, t, net_sales with t from 1 to 24')."},
    }, "required": ["file", "must_contain"]}},
    "out_of_scope": {"type": "array", "items": {"type": "string"}, "description": "Work this Task must not do because another Task does it."},
    "checks": {"type": "array", "items": {"type": "object", "properties": {"type": {"type": "string"}}, "required": ["type"]},
               "description": "(filled in at runtime)"},
    "review_points": {"type": "array", "items": {"type": "string"},
                      "description": "Questions about the METHOD that QA answers by reading the Specialist's script, e.g. 'months are grouped by year-month, not by month name'."},
    "effort": {"type": "string", "enum": list(EFFORT),
               "description": "Work size, sets the Specialist's budget: small = one simple file or a report from finished results; "
                              "medium = a normal analysis step (default); large = modelling or many inputs/outputs."},
    "reproducibility": {"type": "string", "enum": list(REPRODUCIBILITY),
                        "description": "exact = same inputs always give the same numbers (sums, OLS); tolerance = iterative solver; stochastic = uses random numbers (then pinned_choices must name the seed)."},
}


def schema_properties() -> dict[str, Any]:
    """SCHEMA_PROPERTIES with the check catalogue in the checks description."""
    properties = dict(SCHEMA_PROPERTIES)
    properties["checks"] = {**SCHEMA_PROPERTIES["checks"], "description": _checks_description()}
    return properties


def _strings(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [line.strip(" -•\t") for line in value.splitlines() if line.strip(" -•\t")]
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return [str(value).strip()]


def normalize_spec(raw: Any) -> dict[str, Any]:
    """Lenient: small models send strings for lists and drop optional keys."""
    data = dict(raw or {}) if isinstance(raw, dict) else {}
    spec: dict[str, Any] = {}
    goal = str(data.get("goal") or "").strip()
    if goal:
        spec["goal"] = goal[:600]
    def _items(value: Any) -> list[Any]:
        return _strings(value) if isinstance(value, str) else (value if isinstance(value, list) else [])

    inputs = []
    for item in _items(data.get("inputs")):
        if isinstance(item, str):
            item = {"file": item}
        if not isinstance(item, dict) or not str(item.get("file") or "").strip():
            continue
        inputs.append({"file": str(item["file"]).strip(), "columns": _strings(item.get("columns"))[:40],
                       "source": str(item.get("source") or "").strip()})
    if inputs:
        spec["inputs"] = inputs[:12]
    outputs = []
    for item in _items(data.get("outputs")):
        if isinstance(item, str):
            item = {"file": item}
        if not isinstance(item, dict) or not str(item.get("file") or "").strip():
            continue
        entry = {"file": str(item["file"]).strip(), "must_contain": str(item.get("must_contain") or "").strip()[:600]}
        # V2.22.5.1: the column names the interface declared, kept as a list (not guessed from prose).
        columns = [str(column).strip() for column in (item.get("columns") or []) if str(column).strip()]
        if columns:
            entry["columns"] = columns[:40]
        outputs.append(entry)
    if outputs:
        spec["outputs"] = outputs[:8]
    for key, limit in (("method", 12), ("out_of_scope", 10), ("pinned_choices", 10), ("review_points", 10),
                       ("acceptance", 10), ("planning_notes", 12)):
        values = [value[:400] for value in _strings(data.get(key))][:limit]
        if values:
            spec[key] = values
    # V2.22.0.0: checks are catalogue objects run by the system. A text check (older
    # plans, or a model that wrote prose) is a question for QA: it moves to review_points.
    from ..orchestration.checks import normalize_check
    raw_checks = data.get("checks")
    if isinstance(raw_checks, str):
        try:
            raw_checks = json.loads(raw_checks)
        except json.JSONDecodeError:
            raw_checks = _strings(raw_checks)
    checks, prose = [], []
    for item in raw_checks if isinstance(raw_checks, list) else ([raw_checks] if raw_checks else []):
        check = normalize_check(item)
        if check:
            checks.append({key: value for key, value in check.items() if key != "derived"})
        elif str(item).strip():
            prose.append(str(item).strip()[:400])
    if checks:
        spec["checks"] = checks[:16]
    if prose:
        spec["review_points"] = (spec.get("review_points") or []) + [item for item in prose if item not in (spec.get("review_points") or [])]
        spec["review_points"] = spec["review_points"][:12]
    # V2.22.5.0: checks the Specialist proposed after reading the data (propose_acceptance), kept apart
    # from planned checks so a new proposal replaces only its own earlier one.
    agreed = [check for check in (normalize_check(item) for item in (data.get("acceptance_checks") or [])
                                  if isinstance(item, dict)) if check]
    if agreed:
        spec["acceptance_checks"] = [{key: value for key, value in check.items() if key != "derived"} for check in agreed][:12]
    # V2.22.8.0: who wrote the acceptance criteria: the system before the work, or the Specialist.
    if spec.get("acceptance") and str(data.get("acceptance_source") or "") in {"system", "specialist"}:
        spec["acceptance_source"] = str(data["acceptance_source"])
    reproducibility = str(data.get("reproducibility") or "").strip().lower()
    if reproducibility in REPRODUCIBILITY:
        spec["reproducibility"] = reproducibility
    effort = str(data.get("effort") or "").strip().lower()
    if effort in EFFORT:
        spec["effort"] = effort
    return spec


def spec_from_task_payload(item: dict[str, Any]) -> dict[str, Any]:
    """Spec fields may arrive at the top level of a planned Task or under "spec"."""
    merged = {key: item.get(key) for key in SPEC_KEYS if item.get(key) is not None}
    if isinstance(item.get("spec"), dict):
        merged = {**item["spec"], **merged}
    return normalize_spec(merged)


def load_spec(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    try:
        data = json.loads(value or "{}")
    except (TypeError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


_QA_NAME_RE = re.compile(r"^\s*(?:qa\b|quality (?:assurance|check|review)|final (?:qa|check|review|verification)|验收|质检|质量检查|最终检查|整体测试)", re.IGNORECASE)


def is_qa_item(item: dict[str, Any]) -> bool:
    caps = item.get("required_capabilities") or item.get("required_capabilities_json") or []
    return bool(_QA_NAME_RE.match(str(item.get("name") or ""))) or "quality_assurance" in str(caps)


_MODEL_RE = re.compile(r"forecast|regression|predict|\bmodel(?:l?ing)?\b|预测|回归|建模|拟合", re.IGNORECASE)


def is_modelling_text(text: str) -> bool:
    return bool(_MODEL_RE.search(text or ""))


def is_modelling_spec(spec: dict[str, Any], name: str = "", description: str = "") -> bool:
    return is_modelling_text(" ".join([name, description, spec.get("goal") or "", *(spec.get("method") or []),
                                       *(spec.get("pinned_choices") or [])]))


def method_card(kind: str = "model_evaluation") -> str:
    """V2.22.7.0: a short reference card (rules of thumb tied to official docs) for a kind of work."""
    path = Path(__file__).resolve().parents[1] / "prompts" / "reference" / f"{kind}.md"
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _words(text: str) -> int:
    return len(re.findall(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]", text or ""))


# V2.22.5.0: every plan rule has a name, says whether it blocks, how wide it applies and why it
# exists. Only rules that make a plan impossible to execute block (input missing, nothing produced);
# the rest are notes for the Specialist and QA. A new rule starts as a note and becomes blocking
# only when the cross-project evals show it catches real defects without false alarms.
PLAN_RULES: dict[str, dict[str, Any]] = {
    "no_outputs": {"blocking": True, "scope": "universal", "origin": "a Task with no files cannot be executed or checked"},
    "input_not_found": {"blocking": True, "scope": "universal", "origin": "the Specialist cannot read a file that never exists"},
    "input_source_mismatch": {"blocking": True, "scope": "universal", "origin": "an input said to come from a Task that does not write it"},
    "method_vague": {"blocking": False, "scope": "universal", "origin": "V2.21.0.0: Specialists guessed from one-line descriptions"},
    "output_contents_vague": {"blocking": False, "scope": "universal", "origin": "V2.21.0.0: outputs without contents"},
    "check_invalid": {"blocking": False, "scope": "universal", "origin": "V2.22.0.0: a check the system cannot run (dropped)"},
    "data_without_check": {"blocking": False, "scope": "data", "origin": "V2.22.0.0: data Tasks with no numeric check"},
    "model_without_result_check": {"blocking": False, "scope": "modelling", "origin": "V2.21.1.x coffee forecast: result never checked"},
    "seed_missing": {"blocking": False, "scope": "modelling", "origin": "V2.22.0.0: random methods without a seed"},
    "tool_output_mismatch": {"blocking": False, "scope": "report", "origin": "V2.22.0.1: excel tool named for a PDF report"},
    "count_mismatch": {"blocking": False, "scope": "data", "origin": "V2.21.1.x: plans quoting row counts that the data did not have"},
}


def plan_findings(items: list[dict[str, Any]], available_files: set[str],
                  facts: dict[str, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Everything the plan review notices: [{rule, task_key, message, check_index?}]."""
    findings: list[dict[str, Any]] = []
    produced: dict[str, str] = {}
    for item in items:
        for output in item.get("spec", {}).get("outputs", []):
            produced.setdefault(output["file"].lower(), item["task_key"])
        for name in item.get("deliverables") or []:
            produced.setdefault(str(name).lower(), item["task_key"])
    keys = {item["task_key"] for item in items}
    available = {name.lower() for name in available_files}

    for item in items:
        if is_qa_item(item):
            continue
        label = f"Task {item['task_key']} ({item['name']})"

        def add(rule: str, message: str, **extra: Any) -> None:
            findings.append({"rule": rule, "task_key": item["task_key"], "message": f"{label}: {message}", **extra})

        spec = item.get("spec") or {}
        method = spec.get("method") or []
        if len(method) < 2 or sum(_words(step) for step in method) < 12:
            add("method_vague", f"method needs 2-8 concrete steps (which data, which calculation/model/chart, which library); got {method or 'nothing'}.")
        outputs = spec.get("outputs") or []
        if not outputs and not item.get("deliverables"):
            add("no_outputs", "outputs must name each file it writes and what the file must contain.")
        for output in outputs:
            if _words(output.get("must_contain", "")) < 3:
                add("output_contents_vague", f"say what {output['file']} must contain (columns, sections or values).")
        for rule, message, extra in _check_findings(item, spec, produced, available, facts or {}):
            add(rule, message, **extra)
        for message in _tool_problems(item, "", outputs):
            add("tool_output_mismatch", message.lstrip(": "))
        for entry in spec.get("inputs") or []:
            name, source = entry["file"].lower(), entry.get("source") or ""
            if source in keys:
                if produced.get(name) not in {source, None} and name not in available:
                    add("input_source_mismatch", f"input {entry['file']} says it comes from {source}, but that Task does not output it.")
                elif produced.get(name) is None and name not in available:
                    add("input_source_mismatch", f"input {entry['file']} comes from {source}, so add it to {source}'s outputs.")
            elif name not in available and name not in produced:
                add("input_not_found", f"input {entry['file']} is neither an uploaded/existing file nor an output of another Task.")
        for message in _fact_problems(item, "", facts or {}):
            add("count_mismatch", message.lstrip(": "))
    return findings


def validate_plan_specs(items: list[dict[str, Any]], available_files: set[str],
                        facts: dict[str, dict[str, Any]] | None = None) -> list[str]:
    """Problems that make the plan impossible to execute (blocking rules only). Empty = save it."""
    return [finding["message"] for finding in plan_findings(items, available_files, facts)
            if PLAN_RULES[finding["rule"]]["blocking"]]


def apply_plan_review(items: list[dict[str, Any]], available_files: set[str],
                      facts: dict[str, dict[str, Any]] | None = None) -> dict[str, list[str]]:
    """Non-blocking findings become notes on each Task (the Specialist and QA read them); checks the
    system could not run are dropped. Returns the notes per task_key."""
    notes: dict[str, list[str]] = {}
    drop: dict[str, set[int]] = {}
    for finding in plan_findings(items, available_files, facts):
        if PLAN_RULES[finding["rule"]]["blocking"]:
            continue
        message = finding["message"].split(": ", 1)[-1]
        if finding["rule"] == "check_invalid":
            drop.setdefault(finding["task_key"], set()).add(finding["check_index"])
            message = "dropped a check the system cannot run — " + message
        notes.setdefault(finding["task_key"], []).append(message)
    for item in items:
        spec = item.get("spec") or {}
        removed = drop.get(item["task_key"])
        if removed and spec.get("checks"):
            spec["checks"] = [check for index, check in enumerate(spec["checks"], 1) if index not in removed]
        task_notes = notes.get(item["task_key"])
        if task_notes:
            spec["planning_notes"] = list(dict.fromkeys([*(spec.get("planning_notes") or []), *task_notes]))[:12]
        item["spec"] = spec
    return notes


# V2.22.0.1: tools that write only one kind of file. A Task that names one of them for a
# different output (T5: "use excel_report_from_csv" for sales_report.pdf) leaves the
# Specialist with two contradictory instructions.
_TOOL_OUTPUTS = {"excel_report_from_csv": {".xlsx"}, "export_tables_to_excel": {".xlsx"}, "excel_create_workbook": {".xlsx"}}


def _tool_problems(item: dict[str, Any], label: str, outputs: list[dict[str, Any]]) -> list[str]:
    text = " ".join([str(item.get("name") or ""), str(item.get("description") or ""), *map(str, (item.get("spec") or {}).get("method") or [])])
    suffixes = {Path(str(output.get("file") or "")).suffix.lower() for output in outputs}
    problems = []
    for tool, writes in _TOOL_OUTPUTS.items():
        if tool in text and suffixes and not suffixes & writes:
            wanted = ", ".join(sorted(suffix for suffix in suffixes if suffix))
            problems.append(f"{label}: it names {tool}, which writes only {', '.join(sorted(writes))}, but the outputs are {wanted}. "
                            "For a PDF/HTML report say: save charts as PNG with python_run, then build the report with report_build.")
    return problems


_RESULT_CHECKS = {"formula_equals", "plausible_range", "value_between", "recompute_trend", "recompute_ols", "recompute_aggregate", "sum_equals"}
_SEED_RE = re.compile(r"seed|random_state|种子", re.IGNORECASE)


_DATA_SUFFIXES = {".csv", ".xlsx", ".xls", ".json", ".parquet", ".tsv"}


def _check_findings(item: dict[str, Any], spec: dict[str, Any], produced: dict[str, str],
                    available: set[str], facts: dict[str, dict[str, Any]]) -> list[tuple[str, str, dict[str, Any]]]:
    """Notes about a Task's checks (none of them block since V2.22.5.0)."""
    from ..orchestration.checks import validate_check
    found: list[tuple[str, str, dict[str, Any]]] = []
    checks = spec.get("checks") or []
    outputs = {output["file"] for output in spec.get("outputs") or []}
    readable = set(available) | {name for name, key in produced.items() if key != item["task_key"]}
    columns_of = {name: fact.get("columns") or [] for name, fact in facts.items()}
    data_outputs = [name for name in outputs if Path(name).suffix.lower() in _DATA_SUFFIXES]
    if not checks and data_outputs:
        found.append(("data_without_check", f"it produces data ({', '.join(sorted(data_outputs))}); when you start, propose a check "
                      "that proves the numbers are right (e.g. sum_equals against the source, row_count, recompute_*).", {}))
    for index, check in enumerate(checks, 1):
        for problem in validate_check(check, outputs=outputs, readable=readable, columns_of=columns_of):
            found.append(("check_invalid", f"check {index}: {problem}.", {"check_index": index}))
    writes_data = any(Path(str(output.get("file") or "")).suffix.lower() in _DATA_SUFFIXES for output in spec.get("outputs") or [])
    if writes_data and is_modelling_text(" ".join([spec.get("goal") or "", *(spec.get("method") or [])])) and not any(
            check.get("type") in _RESULT_CHECKS for check in checks):
        found.append(("model_without_result_check", "a modelling/forecast result is best checked (formula_equals, plausible_range, "
                      "recompute_trend or recompute_ols).", {}))
    if spec.get("reproducibility") == "stochastic" and not _SEED_RE.search(" ".join([*(spec.get("pinned_choices") or []), *(spec.get("method") or [])])):
        found.append(("seed_missing", "the method uses random numbers; fix and name the random seed.", {}))
    return found


_COUNT_RE = re.compile(r"(\d{1,6})\s*(rows|records|行|条|months|个月|月份)", re.IGNORECASE)


def _fact_problems(item: dict[str, Any], label: str, facts: dict[str, dict[str, Any]]) -> list[str]:
    """Counts written in a Task must agree with the uploaded data."""
    if not facts:
        return []
    text = " ".join([item.get("description") or "", item.get("completion_criteria") or "",
                     json.dumps(item.get("spec") or {}, ensure_ascii=False)])
    rows = {fact["rows"] for fact in facts.values() if fact.get("rows")}
    months = {fact["months"] for fact in facts.values() if fact.get("months")}
    problems = []
    for number, unit in _COUNT_RE.findall(text):
        value = int(number)
        # V2.22.4.2: a monthly table has one row per month (24) or one more with the forecast month (25).
        monthly_rows = months | {m + 1 for m in months}
        if unit.lower() in {"rows", "records", "行", "条"} and rows and value not in rows and value not in monthly_rows and value > 1:
            problems.append(f"{label}: says {value} {unit}, but the data has {', '.join(map(str, sorted(rows)))} rows.")
        if unit.lower() in {"months", "个月", "月份"} and months and value not in months and value > 1 and value >= min(months) // 2:
            problems.append(f"{label}: says {value} {unit}, but the data covers {', '.join(map(str, sorted(months)))} months.")
    return problems


def data_facts(paths: list[Path]) -> dict[str, dict[str, Any]]:
    """Row count and month span of CSV inputs, read without pandas."""
    facts: dict[str, dict[str, Any]] = {}
    for path in paths:
        if path.suffix.lower() != ".csv" or not path.is_file() or path.stat().st_size > 200_000_000:
            continue
        try:
            with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
                reader = csv.DictReader(handle)
                date_column = next((name for name in reader.fieldnames or [] if "date" in name.lower() or "日期" in name), None)
                count, months = 0, set()
                for row in reader:
                    count += 1
                    if date_column:
                        match = re.match(r"(\d{4})[-/](\d{1,2})", str(row.get(date_column) or ""))
                        if match:
                            months.add((int(match.group(1)), int(match.group(2))))
        except (OSError, csv.Error):
            continue
        fact: dict[str, Any] = {"rows": count, "columns": list(reader.fieldnames or [])}
        if months:
            first, last = min(months), max(months)
            fact.update(months=(last[0] - first[0]) * 12 + last[1] - first[1] + 1,
                        first_month=f"{first[0]}-{first[1]:02d}", last_month=f"{last[0]}-{last[1]:02d}")
        facts[path.name] = fact
    return facts


def spec_dependencies(items: list[dict[str, Any]]) -> list[dict[str, str]]:
    """A Task waits for the Task that produces each of its inputs."""
    producer: dict[str, str] = {}
    for item in items:
        for output in item.get("spec", {}).get("outputs", []):
            producer.setdefault(output["file"].lower(), item["task_key"])
        for name in item.get("deliverables") or []:
            producer.setdefault(str(name).lower(), item["task_key"])
    keys = {item["task_key"] for item in items}
    edges: list[dict[str, str]] = []
    for item in items:
        for entry in item.get("spec", {}).get("inputs", []):
            source = entry.get("source") if entry.get("source") in keys else producer.get(entry["file"].lower())
            if source and source != item["task_key"]:
                edge = {"task_key": item["task_key"], "depends_on": source}
                if edge not in edges:
                    edges.append(edge)
    return edges


def deliverables_from_spec(spec: dict[str, Any]) -> list[str]:
    return [output["file"] for output in spec.get("outputs", [])]


def render_spec(spec: dict[str, Any], task_names: dict[str, str] | None = None) -> str:
    """The specification as the Specialist reads it."""
    if not spec:
        return ""
    names = task_names or {}
    lines: list[str] = ["TASK SPECIFICATION"]
    if spec.get("goal"):
        lines.append(f"Goal: {spec['goal']}")
    if spec.get("inputs"):
        lines.append("Inputs (read these; they are in the working folder):")
        for entry in spec["inputs"]:
            source = entry.get("source") or ""
            origin = {"upload": "uploaded by the user", "existing": "already in the folder"}.get(source, f"output of '{names.get(source, source)}'" if source else "")
            columns = f" — columns: {', '.join(entry['columns'])}" if entry.get("columns") else ""
            lines.append(f"- {entry['file']}{columns}" + (f" ({origin})" if origin else ""))
    if spec.get("method"):
        lines.append("Suggested approach (from the plan; adapt it when the real data calls for it, and say why):")
        lines.extend(f"{index}. {step}" for index, step in enumerate(spec["method"], 1))
    if spec.get("pinned_choices"):
        lines.append("Fixed choices (do exactly this; they change the numbers):")
        lines.extend(f"- {item}" for item in spec["pinned_choices"])
    if spec.get("outputs"):
        lines.append("Outputs (write exactly these files):")
        lines.extend((f"- {entry['file']}: {entry.get('must_contain') or ''}".rstrip(": ")
                      + (f" [columns: {', '.join(entry['columns'])}]" if entry.get("columns") else "")) for entry in spec["outputs"])
    if spec.get("out_of_scope"):
        lines.append("Do NOT do here (other Tasks do it):")
        lines.extend(f"- {item}" for item in spec["out_of_scope"])
    from ..orchestration.checks import contract_checks, describe
    checks = contract_checks(spec)
    if checks:
        lines.append("Acceptance checks (the system runs these on your files; run_task_checks runs them now):")
        lines.extend(f"- {describe(check)}" for check in checks)
    if spec.get("acceptance"):
        lines.append("How you said the result can be judged right (QA judges against this):")
        lines.extend(f"- {item}" for item in spec["acceptance"])
    if spec.get("planning_notes"):
        lines.append("Notes from the plan review (gaps the plan left; cover them in your work):")
        lines.extend(f"- {item}" for item in spec["planning_notes"])
    if spec.get("review_points"):
        lines.append("Review points (QA reads your script to answer these):")
        lines.extend(f"- {item}" for item in spec["review_points"])
    if spec.get("effort"):
        lines.append(f"Effort: {spec['effort']} (your tool rounds and time follow this; stopping early when stuck is fine)")
    if spec.get("reproducibility"):
        lines.append(f"Reproducibility: {spec['reproducibility']}" + (" (fix the random seed named above)" if spec["reproducibility"] == "stochastic" else ""))
    return "\n".join(lines)
