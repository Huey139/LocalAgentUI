"""Project-scoped Python execution tool (python_run).

The model's code runs as a separate ``python -I`` process whose working
directory is ``workspaces/{project_id}/artifacts``. This lets a Specialist
generate data, calculate and write the deliverable file in one step.

SECURITY NOTE: this only fixes the working directory and applies a timeout.
It is NOT a sandbox — the code runs with the same OS permissions as the
backend process and can read/write anywhere that user can. That is acceptable
for a single-user local project, but do not expose this backend to other users
or untrusted networks while python_execution is granted to an agent.
"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from .excel_tools import _safe_project_dir

PYTHON_RUN_TIMEOUT_SECONDS = 60
_OUTPUT_LIMIT = 4000


def _snapshot(directory: Path) -> dict[str, float]:
    result: dict[str, float] = {}
    for path in directory.iterdir():
        if path.is_file():
            try:
                result[path.name] = path.stat().st_mtime
            except OSError:
                continue
    return result


def _timeout_seconds() -> int:
    try:
        value = int(os.getenv("LOCAL_AGENT_PYTHON_RUN_TIMEOUT", str(PYTHON_RUN_TIMEOUT_SECONDS)))
    except (TypeError, ValueError):
        value = PYTHON_RUN_TIMEOUT_SECONDS
    return max(5, min(value, 600))


def run_python_in_project(workspace_root: Path, project_id: str, code: str) -> dict[str, Any]:
    code = str(code or "")
    if not code.strip():
        raise ValueError("code must be a non-empty Python script.")
    work = _safe_project_dir(workspace_root, project_id)
    before = _snapshot(work)
    timeout = _timeout_seconds()
    try:
        proc = subprocess.run(
            [sys.executable, "-I", "-c", code],
            cwd=work, capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        after = _snapshot(work)
        return {
            "success": False,
            "error": f"Python code exceeded the {timeout}s time limit and was stopped.",
            "stdout": str(exc.stdout or "")[-_OUTPUT_LIMIT:],
            "stderr": str(exc.stderr or "")[-_OUTPUT_LIMIT:],
            "files_written": sorted(name for name, mtime in after.items() if before.get(name) != mtime),
        }
    after = _snapshot(work)
    files_written = sorted(name for name, mtime in after.items() if before.get(name) != mtime)
    result: dict[str, Any] = {
        "success": proc.returncode == 0,
        "returncode": proc.returncode,
        "stdout": proc.stdout[-_OUTPUT_LIMIT:],
        "stderr": proc.stderr[-_OUTPUT_LIMIT:],
        "files_written": files_written,
        "artifacts_dir": "artifacts/",
    }
    if proc.returncode != 0:
        result["error"] = "Python code raised an error; read stderr, fix the code and call python_run again."
    return result


def register_python_tools(manager: Any, workspace_root: Path, project_id: str | None) -> None:
    if not project_id:
        return
    libraries = ["openpyxl", "csv", "json", "statistics", "random", "datetime"]
    if importlib.util.find_spec("pandas") is not None:
        libraries.insert(0, "pandas")

    def python_run(args: dict[str, Any]) -> dict[str, Any]:
        return run_python_in_project(workspace_root, project_id, str(args.get("code") or ""))

    manager.register(
        "python_run",
        (
            "Run a Python 3 script to generate data, calculate results and write deliverable files in ONE step. "
            "The working directory IS this Project's artifacts directory: save files with plain relative names "
            "(e.g. 'sales_report.xlsx'), never absolute paths. Available libraries: " + ", ".join(libraries) + ". "
            f"Time limit {_timeout_seconds()}s. Returns stdout, stderr and files_written. Print a short summary of what you wrote."
        ),
        {
            "type": "object",
            "properties": {"code": {"type": "string", "description": "Complete Python script to execute."}},
            "required": ["code"],
            "additionalProperties": False,
        },
        python_run,
    )
