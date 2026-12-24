"""Checks the system makes itself instead of trusting the model to remember them (V2.22.8.0).

Handoff 2026-12-21, section 6 item 1. Three checks:

1. Acceptance agreed before the work: when a Task starts with no acceptance criteria, the system
   drafts them in one call without tools, from the Task and the real data files. Never blocks.
2. Numbers in a report checked against the data files (answer_grounding): numbers that appear in
   no data file are listed for QA, which must explain each. A warning, not a block.
3. Final QA cites evidence per requirement: a pass on R1..Rn needs a file and a location; a file
   that does not exist, or a pass with none, is not accepted (the check runs again).
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterable

from ..services import answer_grounding

REPORT_SUFFIXES = {".pdf", ".html", ".htm", ".md", ".docx"}
DATA_SUFFIXES = {".csv", ".tsv", ".xlsx", ".xlsm", ".json", ".txt"}
_MAX_LISTED = 20


# ---------------------------------------------------------------- 1. acceptance

ACCEPTANCE_DRAFT_SYSTEM = (
    "You write acceptance criteria for one data Task before the work starts: how a reviewer can tell the result is "
    "right. Use the Task text and the facts about its real input files. Return ONLY one JSON object, no code fences: "
    '{"criteria": ["...", "..."], "checks": []}. criteria = 2-5 short, testable statements in the Task\'s language '
    "(e.g. 'monthly totals add up to the total of orders.csv'). checks = optional structured checks from the catalogue "
    "given, only where one clearly fits; otherwise an empty list. Never invent columns or files that are not listed."
)


def parse_acceptance(text: str) -> dict[str, Any]:
    raw = str(text or "").strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, re.DOTALL)
    if fenced:
        raw = fenced.group(1)
    start = raw.find("{")
    if start < 0:
        return {}
    try:
        parsed, _ = json.JSONDecoder().raw_decode(raw[start:])
    except ValueError:
        return {}
    if not isinstance(parsed, dict):
        return {}
    criteria = [str(item).strip()[:400] for item in parsed.get("criteria") or [] if str(item).strip()][:5]
    checks = parsed.get("checks") if isinstance(parsed.get("checks"), list) else []
    return {"criteria": criteria, "checks": checks} if len(criteria) >= 2 else {}


async def draft_acceptance(call_model: Callable[[str, str], Awaitable[str]], task_text: str,
                           data_facts: Iterable[str], catalogue: str) -> dict[str, Any]:
    """One model call without tools; {} when nothing usable came back (the Task starts anyway)."""
    facts = "\n".join(list(data_facts)[:40])
    user = (f"TASK\n{task_text[:6000]}\n\nREAL INPUT FILES (computed by code)\n{facts or '(none listed)'}"
            f"\n\nCHECK CATALOGUE\n{catalogue[:4000]}")
    return parse_acceptance(await call_model(ACCEPTANCE_DRAFT_SYSTEM, user))


def drafted_acceptance_note(criteria: list[str], zh: bool) -> str:
    lines = "\n".join(f"- {item}" for item in criteria)
    if zh:
        return ("验收标准（系统根据任务和真实数据起草）：\n" + lines +
                "\n读完输入文件后，如果这些标准不对或不够，调用 propose_acceptance 换成你的；否则照此完成，QA 会按它们判断。")
    return ("ACCEPTANCE CRITERIA (drafted by the system from the Task and the real data):\n" + lines +
            "\nAfter reading your input files, call propose_acceptance to replace them if they are wrong or too weak; "
            "otherwise work to them. QA judges the result against them.")


# ---------------------------------------------------------------- 2. report numbers

def _report_text(path: Path, text: str) -> str:
    if path.suffix.lower() in {".html", ".htm"}:
        text = re.sub(r"(?is)<(style|script)[^>]*>.*?</\1>", " ", text)
        text = re.sub(r"(?s)<[^>]+>", " ", text)
    # Dates and times are labels, not claims.
    # ("1234.5" is a number, "2025.03.01" a date.)
    text = re.sub(r"\b(?:\d{4}[-/]\d{1,2}(?:[-/]\d{1,2})?|\d{4}\.\d{1,2}\.\d{1,2})(?:[ T]\d{1,2}:\d{2}(?::\d{2})?)?\b",
                  " ", text)
    return text


def report_numbers_not_in_data(folder: Path, files_to_check: list[str], extra_evidence: Iterable[str],
                               read_text: Callable[[Path], str], input_paths: Iterable[Path] = ()) -> dict[str, list[str]]:
    """{report file: numbers that appear in no data file of the Project} for each report deliverable."""
    reports = [folder / name for name in files_to_check
               if Path(name).suffix.lower() in REPORT_SUFFIXES and (folder / name).is_file()]
    if not reports:
        return {}
    report_names = {path.name for path in reports}
    data_paths = [path for path in sorted(folder.iterdir()) if path.is_file() and path.suffix.lower() in DATA_SUFFIXES
                  and path.name not in report_names and not path.name.startswith(".")]
    data_paths += [path for path in input_paths if path.is_file() and path.suffix.lower() in DATA_SUFFIXES]
    # A CSV row "2025-02,980.25" would read as the number 2,980.25: split cells first.
    evidence = [read_text(path).replace(",", " ").replace("\t", " ") if path.suffix.lower() in {".csv", ".tsv"}
                else read_text(path) for path in data_paths] + list(extra_evidence)
    if not any(text.strip() for text in evidence):
        return {}
    found: dict[str, list[str]] = {}
    for path in reports:
        text = _report_text(path, read_text(path))
        missing = answer_grounding.unsupported_numbers(text, evidence)
        if missing:
            found[path.name] = missing[:_MAX_LISTED]
    return found


REPORT_NUMBERS_RULE = (
    " report_numbers_not_in_data lists numbers in a report deliverable that the system found in no data file of this "
    "Project. For each one, say in findings where it comes from (computed from which file and columns), or that it is "
    "wrong; a number you cannot account for is a defect."
)


# ---------------------------------------------------------------- 3. final QA evidence

FINAL_QA_EVIDENCE_RULE = (
    " FINAL ACCEPTANCE: in requirement_results, every item you pass must also give evidence_file (a file name from "
    "files_to_check or input_files) and location (the row, column, sheet, page or section where you saw it), e.g. "
    '{"code": "R2", "result": "pass", "note": "monthly totals present", "evidence_file": "monthly_sales.csv", '
    '"location": "column total, rows 1-12"}. A pass without them is not accepted.'
)


def enforce_requirement_evidence(qa: dict[str, Any], known_files: Iterable[str], *, zh: bool) -> dict[str, Any]:
    """A pass without an existing evidence file and a location is not a pass. When that is the only
    problem, the verdict becomes 'blocked' (the check runs again); the deliverable is not sent back."""
    known = {Path(str(name)).name.casefold() for name in known_files}
    results = list(qa.get("requirement_results") or [])
    if not results:
        return qa
    unproven: list[str] = []
    for item in results:
        if item.get("result") != "pass":
            continue
        name = Path(str(item.get("evidence_file") or "").strip()).name
        if not name or not str(item.get("location") or "").strip():
            reason = "没有写依据文件和位置" if zh else "no evidence file and location"
        elif name.casefold() not in known:
            reason = (f"依据文件 {name} 不存在" if zh else f"evidence file {name} does not exist")
        else:
            continue
        item["result"] = "unverified"
        item["note"] = (str(item.get("note") or "") + f" [{reason}]").strip()
        unproven.append(f"{item.get('code')}: {reason}")
    if not unproven:
        return {**qa, "requirement_results": results}
    findings = list(qa.get("findings") or [])
    if qa.get("decision") == "pass":
        summary = ("最终验收没有给出逐条依据，需要重新检查：" if zh else
                   "Final acceptance did not cite evidence for every requirement; checking again: ") + "; ".join(unproven)
        return {**qa, "decision": "blocked", "summary": summary, "requirement_results": results,
                "findings": unproven + findings, "evidence_missing": unproven}
    return {**qa, "requirement_results": results, "findings": findings + unproven, "evidence_missing": unproven}
