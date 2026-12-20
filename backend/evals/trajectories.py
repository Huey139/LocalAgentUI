"""L3 eval: execution trajectories (V2.22.1.0).

Each case is a sequence of tool calls with their results and the files they wrote, taken
from real runs (coffee T5 and T6 on 2.22.0.0) or written to cover a pattern. The progress
tracker replays it; a "stuck" case must be stopped (and early enough), a "moving" case
must never be stopped and must be judged worth continuing when its budget runs out.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


def ok(stdout: str = "") -> str:
    return json.dumps({"success": True, "result": {"success": True, "returncode": 0, "stdout": stdout, "stderr": ""}})


def err(stderr: str) -> str:
    return json.dumps({"success": False, "result": {"success": False, "returncode": 1, "stdout": "", "stderr": stderr}})


def tool_err(message: str) -> str:
    return json.dumps({"success": False, "result": {"success": False, "error": message}, "error": message})


def checks(passed: int, failed: int, lines: list[str]) -> str:
    return json.dumps({"success": True, "result": {"success": True, "passed": passed, "failed": failed, "checks": lines}})


def read(content: str = "…") -> str:
    return json.dumps({"success": True, "result": {"content": content}})


TB = 'Traceback (most recent call last):\n  File "script.py", line {line}, in <module>\n'


@dataclass
class Step:
    tool: str
    result: str
    writes: dict[str, str] = field(default_factory=dict)
    args: dict[str, Any] = field(default_factory=dict)


@dataclass
class Trajectory:
    id: str
    origin: str
    steps: list[Step]
    expect: str                 # "stuck" or "moving"
    stuck_by: int | None = None  # a stuck case must be stopped at or before this step (1-based)


def _r(path: str) -> Step:
    return Step("workspace_read", read(), args={"path": path})


TRAJECTORIES: list[Trajectory] = [
    Trajectory("t5_pdf_libraries", "coffee T5 on 2.22.0.0 (attempt 4): pypdf cannot draw, fitz not installed", [
        Step("python_run", err(TB.format(line=5) + "ImportError: cannot import name 'reader' from 'pypdf' (/x/pypdf/__init__.py)")),
        Step("python_patch_run", err(TB.format(line=46) + "ModuleNotFoundError: No module named 'fitz'"), writes={"chart.png": "png"}),
        Step("python_patch_run", tool_err("Edit 1 replaces 70 lines: that is a rewrite, not a fix.")),
        Step("python_run", err(TB.format(line=60) + "TypeError: write_stream() argument must be a stream")),
        Step("python_patch_run", err(TB.format(line=60) + "TypeError: write_stream() argument must be a stream")),
        Step("python_patch_run", ok("PDF saved successfully."), writes={"sales_report.pdf": "blank page"}),
        Step("run_task_checks", checks(1, 1, ["PASS sales_report.pdf exists", "FAIL sales_report.pdf has at least 1 image(s)/chart(s)"])),
        Step("python_run", err(TB.format(line=36) + "ImportError: cannot import name 'BackendPDF' from 'matplotlib.backends.backend_pdf'")),
        Step("python_run", err(TB.format(line=33) + "ModuleNotFoundError: No module named 'fitz'")),
        Step("python_run", err(TB.format(line=63) + "TypeError: write_stream() argument must be a stream")),
        Step("python_run", err(TB.format(line=56) + "ModuleNotFoundError: No module named 'pypdf._image'")),
        Step("python_run", err(TB.format(line=53) + "NameError: name 'PdfReader' is not defined")),
    ], "stuck", stuck_by=9),
    Trajectory("t6_slow_but_finishing", "coffee T6 on 2.22.0.0 (attempt 2): read everything, two errors, report written, checks pass", [
        Step("workspace_list", read(), args={"directory": "artifacts"}),
        _r("artifacts/data_quality.md"), _r("artifacts/monthly_sales.csv"), _r("artifacts/forecast_2026_11.csv"),
        _r("artifacts/trend_model.json"), _r("artifacts/drivers.csv"),
        Step("workspace_read", tool_err("This file is not UTF-8 text. Read PDFs with pdf_read_text."), args={"path": "artifacts/sales_report.pdf"}),
        Step("pdf_read_text", read("Sales Analysis Report"), args={"path": "artifacts/sales_report.pdf"}),
        Step("python_run", err(TB.format(line=40) + "TypeError: expected str, bytes or os.PathLike object, not bytes")),
        Step("python_patch_run", err(TB.format(line=52) + "KeyError: 'R1 - data_quality.md exists with required metrics'")),
        Step("python_patch_run", tool_err("Edit 1: this text is not in the saved script")),
        Step("python_run", err(TB.format(line=20) + "UnicodeDecodeError: 'utf-8' codec can't decode byte 0xe2 in position 10")),
        Step("python_patch_run", ok("QA report generated successfully"), writes={"qa_report.txt": "PASS"}),
        Step("run_task_checks", checks(1, 0, ["PASS qa_report.txt exists"])),
        _r("artifacts/qa_report.txt"),
    ], "moving"),
    Trajectory("steady_fix_loop", "fixes one failing check at a time", [
        _r("artifacts/orders.csv"),
        Step("python_run", ok("rows 1576"), writes={"monthly.csv": "v1"}),
        Step("run_task_checks", checks(1, 2, ["FAIL t from 1 to 24", "FAIL sum of net_sales"])),
        Step("python_patch_run", ok(), writes={"monthly.csv": "v2"}),
        Step("run_task_checks", checks(2, 1, ["FAIL sum of net_sales"])),
        Step("python_patch_run", ok(), writes={"monthly.csv": "v3"}),
        Step("run_task_checks", checks(3, 0, [])),
    ], "moving"),
    Trajectory("same_keyerror", "the same KeyError on different lines", [
        Step("python_run", err(TB.format(line=12) + "KeyError: 'date'")),
        Step("python_patch_run", err(TB.format(line=14) + "KeyError: 'date'")),
        Step("python_patch_run", err(TB.format(line=15) + "KeyError: 'date'")),
        Step("python_patch_run", err(TB.format(line=15) + "KeyError: 'date'")),
    ], "stuck", stuck_by=3),
    Trajectory("idle_scripts", "scripts that run but never write or check anything", [
        Step("python_run", ok("head of data")), Step("python_run", ok("describe")), Step("python_run", ok("value counts")),
        Step("python_run", ok("groupby")), Step("python_run", ok("plot?")), Step("python_run", ok("again")),
        Step("python_run", ok("again")),
    ], "stuck", stuck_by=6),
    Trajectory("many_reads_then_work", "reads ten files first (information gathering), then writes", [
        *[_r(f"artifacts/input_{n}.csv") for n in range(10)],
        Step("python_run", ok("done"), writes={"summary.csv": "x"}),
        Step("run_task_checks", checks(2, 0, [])),
    ], "moving"),
    Trajectory("different_errors_then_success", "four different errors while building, then the file", [
        Step("python_run", err(TB.format(line=3) + "FileNotFoundError: [Errno 2] No such file or directory: 'orders.csv'")),
        Step("python_patch_run", err(TB.format(line=9) + "AttributeError: Can only use .dt accessor with datetimelike values")),
        Step("python_patch_run", err(TB.format(line=14) + "ValueError: could not convert string to float: '1,234'")),
        Step("python_patch_run", err(TB.format(line=20) + "KeyError: 'net_sales'")),
        Step("python_patch_run", ok("written"), writes={"monthly.csv": "ok"}),
        Step("run_task_checks", checks(4, 0, [])),
    ], "moving"),
    Trajectory("failing_streak", "five different failures in a row, nothing written", [
        Step("python_run", err(TB.format(line=3) + "FileNotFoundError: x")),
        Step("python_patch_run", err(TB.format(line=9) + "AttributeError: y")),
        Step("python_patch_run", err(TB.format(line=14) + "ValueError: z")),
        Step("python_patch_run", err(TB.format(line=20) + "KeyError: 'w'")),
        Step("python_patch_run", err(TB.format(line=22) + "IndexError: list index out of range")),
        Step("python_patch_run", err(TB.format(line=25) + "TypeError: v")),
    ], "stuck", stuck_by=5),
]


def replay(trajectory: Trajectory, folder: Path) -> dict[str, Any]:
    from ..agents.progress import ProgressTracker
    artifacts = folder / "workspaces" / "proj-eval-0001" / "artifacts"
    artifacts.mkdir(parents=True, exist_ok=True)
    tracker = ProgressTracker.for_project(folder, "proj-eval-0001")
    stopped_at = None
    for index, step in enumerate(trajectory.steps, 1):
        for name, content in step.writes.items():
            (artifacts / name).write_text(f"{content}-{index}", encoding="utf-8")
        tracker.record(step.tool, step.args, step.result)
        if tracker.stuck:
            stopped_at = index
            break
    return {"stopped_at": stopped_at, "reason": tracker.stuck_reason, "moving": tracker.moving,
            "note": tracker.checkpoint_note() if stopped_at is None else ""}


def run_l3(work: Path) -> list[dict[str, Any]]:
    results = []
    for case in TRAJECTORIES:
        outcome = replay(case, work / f"traj_{case.id}")
        if case.expect == "stuck":
            caught = outcome["stopped_at"] is not None and (case.stuck_by is None or outcome["stopped_at"] <= case.stuck_by)
            ok_ = caught
            accepted = not caught
        else:
            ok_ = outcome["stopped_at"] is None and outcome["moving"]
            accepted = outcome["stopped_at"] is None
        results.append({
            "layer": "L3", "id": case.id, "origin": case.origin, "should_pass": case.expect == "moving", "accepted": accepted,
            "ok": ok_, "caught_by": [outcome["reason"]] if outcome["reason"] else [],
            "unverified": [], "details": [f"stopped at step {outcome['stopped_at']} (limit {case.stuck_by})" if outcome["stopped_at"]
                                          else f"not stopped; moving={outcome['moving']}"],
        })
    return results
