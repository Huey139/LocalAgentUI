"""Acceptance tools for the Specialist.

propose_acceptance (V2.22.5.0): after reading the real input files and before doing the work, the
Specialist says how the result can be judged right (plain words) and, where one fits, adds checks
from the catalogue. The system validates the checks against the real files; a check it cannot run
is dropped with the reason, never blocking the Task. This is the "agree on done before the work"
step of Anthropic's planner/generator/evaluator harness, done when the data is actually known.

run_task_checks: the Specialist runs its Task's contract checks before finishing (V2.22.0.0).

The same checks run again, by the system, when the Specialist finishes; this tool lets it
see and fix failures first. It never changes files.
"""
from __future__ import annotations

import json
from typing import Any


def store_acceptance(project_id: str, task_id: str, criteria: list[str], raw_checks: Any,
                     *, source: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Validate proposed checks against the real files and save criteria and checks in the Task's spec.
    source: 'specialist' (propose_acceptance) or 'system' (drafted before the work, V2.22.8.0)."""
    from ..database import connect, now_iso
    from ..orchestration.checks import normalize_check, validate_check
    from ..orchestration.project_orchestrator import _project_artifact_dir
    from ..services import task_spec
    with connect() as conn:
        row = conn.execute("SELECT spec_json FROM sys_tasks WHERE id=? AND project_id=?", (task_id, project_id)).fetchone()
        spec = task_spec.load_spec(row["spec_json"]) if row else {}
        folder = _project_artifact_dir(project_id)
        existing = {path.name for path in folder.iterdir() if path.is_file()} if folder.is_dir() else set()
        outputs = {str(item.get("file")) for item in spec.get("outputs") or [] if item.get("file")}
        columns_of = {name: fact.get("columns") or [] for name, fact in task_spec.data_facts(
            [folder / name for name in existing if name.lower().endswith(".csv") and name not in outputs]).items()}
        accepted, dropped = [], []
        for item in raw_checks if isinstance(raw_checks, list) else []:
            check = normalize_check(item)
            if not check:
                dropped.append({"check": item, "reason": "not a check object with a type"})
                continue
            problems = validate_check(check, outputs=outputs, readable=existing - outputs, columns_of=columns_of)
            if problems:
                dropped.append({"check": check, "reason": "; ".join(problems)})
            else:
                accepted.append(check)
        if criteria:
            spec["acceptance"] = criteria
            spec["acceptance_source"] = source
        spec["acceptance_checks"] = accepted
        if dropped:
            notes = [f"proposed check dropped ({entry['reason']})" for entry in dropped]
            spec["planning_notes"] = list(dict.fromkeys([*(spec.get("planning_notes") or []), *notes]))[:12]
        conn.execute("UPDATE sys_tasks SET spec_json=?, updated_at=? WHERE id=? AND project_id=?",
                     (json.dumps(spec, ensure_ascii=False), now_iso(), task_id, project_id))
    return accepted, dropped


def register_task_check_tools(manager: Any, project_id: str, task_id: str) -> None:
    def run_task_checks(args: dict[str, Any]) -> dict[str, Any]:
        from ..database import connect
        from ..orchestration.contracts import run_contract
        from ..orchestration.project_orchestrator import _project_artifact_dir, _project_is_chinese
        from ..services import task_spec
        with connect() as conn:
            row = conn.execute("SELECT spec_json FROM sys_tasks WHERE id=? AND project_id=?", (task_id, project_id)).fetchone()
        spec = task_spec.load_spec(row["spec_json"]) if row else {}
        if not spec:
            return {"success": True, "checks": [], "note": "This Task has no contract checks; check the completion criteria yourself."}
        summary = run_contract(project_id, task_id, spec, _project_artifact_dir(project_id), execution_id=None, stage="self_check")
        zh = _project_is_chinese(project_id)
        lines = []
        # V2.22.5.4: the same rule as the final check: a deliverable from before this round
        # (before a rework or reset) is not this round's result.
        import time as _time
        from ..orchestration.project_orchestrator import _task_run_started_ts, stale_deliverables
        with connect() as conn:
            task_row = conn.execute("SELECT * FROM sys_tasks WHERE id=?", (task_id,)).fetchone()
        stale = []
        if task_row is not None:
            with connect() as conn:
                running = conn.execute("SELECT MAX(started_at) FROM sys_task_executions WHERE task_id=?", (task_id,)).fetchone()[0]
            from datetime import datetime
            try:
                now_ts = datetime.fromisoformat(str(running).replace("Z", "+00:00")).timestamp() if running else _time.time()
            except ValueError:
                now_ts = _time.time()
            stale = stale_deliverables(project_id, task_row, _task_run_started_ts(task_id, now_ts))
        for name, _mtime in stale:
            summary["failed"] += 1
            lines.append(f"FAIL {name} 是这一轮之前留下的旧文件，需要重新生成" if zh else
                         f"FAIL {name} is left from before this round; write it again")
        for item in summary["results"]:
            mark = {"pass": "PASS", "fail": "FAIL", "error": "UNVERIFIED"}[item["status"]]
            line = f"{mark} {item['label']}"
            if item["status"] != "pass" and item.get("message"):
                line += f" — {item['message']}"
            lines.append(line)
        if summary["failed"]:
            next_step = ("修正上面 FAIL 的项（看 expected 和 actual），改文件后再调用 run_task_checks。" if zh else
                         "Fix the FAIL items (see expected vs actual), rewrite the files, then call run_task_checks again.")
        else:
            next_step = ("合同检查都通过了；确认交付文件内容完整后结束。" if zh else
                         "All contract checks passed; make sure the deliverables are complete, then finish.")
        return {"success": True, "passed": summary["passed"], "failed": summary["failed"],
                "unverified": summary["unverified"], "checks": lines, "next_step": next_step}

    def propose_acceptance(args: dict[str, Any]) -> dict[str, Any]:
        from ..services import task_spec
        criteria = [str(item).strip()[:400] for item in (args.get("criteria") or []) if str(item).strip()][:8]
        if isinstance(args.get("criteria"), str):
            criteria = task_spec._strings(args["criteria"])[:8]
        raw_checks = args.get("checks") or []
        if isinstance(raw_checks, dict):
            raw_checks = [raw_checks]
        from ..orchestration.checks import describe
        accepted, dropped = store_acceptance(project_id, task_id, criteria, raw_checks, source="specialist")
        return {"success": True, "criteria": criteria, "accepted_checks": [describe(check) for check in accepted],
                "dropped_checks": dropped,
                "next_step": "Do the work. Before finishing, call run_task_checks; QA will judge the result against your criteria."
                             + (" Dropped checks are not held against you; propose them again fixed if you want them." if dropped else "")}

    manager.register(
        "propose_acceptance",
        "Call once, after reading your input files and before doing the work: say how the result can be judged right. "
        "criteria = 2-5 plain statements (e.g. 'monthly totals add up to the source total'). checks = optional structured "
        "checks from the catalogue, only where one fits; the system validates them against the real files and drops any it "
        "cannot run (that never blocks you). Calling again replaces your earlier proposal.",
        {"type": "object", "properties": {
            "criteria": {"type": "array", "items": {"type": "string"}},
            "checks": {"type": "array", "items": {"type": "object"}},
        }, "required": ["criteria"]},
        propose_acceptance,
    )

    manager.register(
        "run_task_checks",
        "Run this Task's contract checks on the files you wrote (row counts, totals, ranges, recomputed results). "
        "Returns PASS/FAIL per check with expected and actual values. Call it before you finish; the system runs the same checks afterwards.",
        {"type": "object", "properties": {}, "additionalProperties": False},
        run_task_checks,
    )
