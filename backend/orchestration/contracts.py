"""Running a Task's contract checks and keeping the results (V2.22.0.0).

One place used by the Specialist's self-check tool, the system check after each
attempt (L1), QA's context and the Task page.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..database import connect, new_id, now_iso
from ..services import task_spec
from .checks import contract_checks, failure_lines, run_checks


def task_spec_of(task: Any) -> dict[str, Any]:
    try:
        return task_spec.load_spec(task["spec_json"])
    except (KeyError, IndexError, TypeError):
        return {}


def run_contract(project_id: str, task_id: str, spec: dict[str, Any], folder: Path, *,
                 execution_id: str | None = None, stage: str = "system", record: bool = True) -> dict[str, Any]:
    """Run every contract check of a Task in its artifacts folder and (optionally) store it."""
    checks = contract_checks(spec)
    results = run_checks(checks, folder) if checks else []
    summary = {
        "results": results,
        "passed": sum(1 for item in results if item["status"] == "pass"),
        "failed": sum(1 for item in results if item["status"] == "fail"),
        "unverified": sum(1 for item in results if item["status"] == "error"),
    }
    if record and results:
        with connect() as conn:
            conn.execute(
                "INSERT INTO sys_task_check_results(id,project_id,task_id,execution_id,stage,passed,failed,unverified,results_json,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (new_id(), project_id, task_id, execution_id, stage, summary["passed"], summary["failed"], summary["unverified"],
                 json.dumps(results, ensure_ascii=False, default=str), now_iso()),
            )
    return summary


def latest_results(conn, task_id: str, stage: str = "system") -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT execution_id,passed,failed,unverified,results_json,created_at FROM sys_task_check_results "
        "WHERE task_id=? AND stage=? ORDER BY created_at DESC, rowid DESC LIMIT 1", (task_id, stage)).fetchone()
    if not row:
        return None
    return {"execution_id": row["execution_id"], "passed": row["passed"], "failed": row["failed"], "unverified": row["unverified"],
            "results": json.loads(row["results_json"] or "[]"), "created_at": row["created_at"]}


def failure_message(summary: dict[str, Any], zh: bool = True) -> str:
    lines = failure_lines(summary.get("results") or [], zh=zh)
    head = "验收检查未通过（系统按任务合同检查）：" if zh else "Acceptance checks failed (the system checked the Task contract): "
    tail = "。请按期望值修正后再结束；可以先用 run_task_checks 自查。" if zh else ". Fix them, then finish; run_task_checks checks them first."
    return head + "；".join(lines[:8]) + tail


def unverified_lines(summary: dict[str, Any]) -> list[str]:
    return [f"[{item['id']}] {item['label']}: {item.get('message') or ''}" for item in summary.get("results") or [] if item["status"] == "error"]
