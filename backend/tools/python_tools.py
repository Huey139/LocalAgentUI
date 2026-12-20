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
import re
import subprocess

from . import python_diagnostics, python_sandbox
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


def _add_artifacts_alias(work: Path, project_id: str = "") -> list[Path]:
    """Let workspace-style paths mean the same file inside python_run as in the file tools.

    The workspace file tools accept ``artifacts/<name>`` and
    ``workspaces/<project_id>/artifacts/<name>`` for a file in the artifacts
    directory, but python_run already runs *inside* that directory, so the same
    paths failed with FileNotFoundError (7 of 12 rounds were lost to this in one
    run). For the duration of the script temporary links point back to the
    working directory; they are removed afterwards, because the file tools refuse
    symbolic links. Returns what was created, deepest first, for removal.
    """
    created: list[Path] = []
    link = work / "artifacts"
    if not (link.exists() or link.is_symlink()):
        try:
            link.symlink_to(".", target_is_directory=True)
            created.append(link)
        except OSError:
            pass
    if project_id and not (work / "workspaces").exists():
        project_dir = work / "workspaces" / project_id
        try:
            project_dir.mkdir(parents=True)
            (project_dir / "artifacts").symlink_to(Path("..") / "..", target_is_directory=True)
            created[:0] = [project_dir / "artifacts", project_dir, work / "workspaces"]
        except OSError:
            pass
    return created


def _remove_artifacts_alias(created: list[Path] | Path | None) -> None:
    if created is None:
        return
    items = created if isinstance(created, list) else [created]
    for path in items:
        try:
            if path.is_symlink():
                path.unlink()
            elif path.is_dir():
                path.rmdir()
        except OSError:
            pass


def _lift_nested_artifacts(work: Path) -> list[str]:
    """Move files a script wrote to ``artifacts/<name>`` up into the artifacts directory.

    The working directory already IS artifacts/, so ``open('artifacts/x.csv','w')``
    lands in artifacts/artifacts/x.csv, where deliverable checks never look.
    Models write that path constantly, so fix the location instead of failing.
    """
    nested = work / "artifacts"
    if not nested.is_dir() or nested.is_symlink():
        return []
    moved: list[str] = []
    for path in sorted(nested.rglob("*")):
        if not path.is_file():
            continue
        target = work / path.relative_to(nested)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.replace(path, target)
            moved.append(str(target.relative_to(work)))
        except OSError:
            continue
    for directory in sorted((d for d in nested.rglob("*") if d.is_dir()), key=lambda d: len(d.parts), reverse=True):
        try:
            directory.rmdir()
        except OSError:
            pass
    try:
        nested.rmdir()
    except OSError:
        pass
    return moved


def run_python_in_project(workspace_root: Path, project_id: str, code: str) -> dict[str, Any]:
    code = str(code or "")
    if not code.strip():
        raise ValueError("code must be a non-empty Python script.")
    work = _safe_project_dir(workspace_root, project_id)
    before = _snapshot(work)
    timeout = _timeout_seconds()
    alias = _add_artifacts_alias(work, project_id)
    temp_dir = python_sandbox.new_temp_dir()
    if python_sandbox.enabled():
        policy = python_sandbox.build_policy(workspace_root, work.parent, temp_dir)
        argv, run_input, env = python_sandbox.command(policy, temp_dir), code, python_sandbox.child_env(temp_dir)
    else:
        argv, run_input, env = [sys.executable, "-I", "-c", python_diagnostics.PLAIN_RUNNER], code, None
    try:
        proc = subprocess.run(
            argv, input=run_input, env=env,
            cwd=work, capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        python_sandbox.remove_temp_dir(temp_dir)
        _remove_artifacts_alias(alias)
        _lift_nested_artifacts(work)
        after = _snapshot(work)
        return {
            "success": False,
            "error": f"Python code exceeded the {timeout}s time limit and was stopped.",
            "stdout": str(exc.stdout or "")[-_OUTPUT_LIMIT:],
            "stderr": str(exc.stderr or "")[-_OUTPUT_LIMIT:],
            "files_written": sorted(name for name, mtime in after.items() if before.get(name) != mtime),
        }
    finally:
        _remove_artifacts_alias(alias)
        python_sandbox.remove_temp_dir(temp_dir)
    relocated = _lift_nested_artifacts(work)
    after = _snapshot(work)
    files_written = sorted(name for name, mtime in after.items() if before.get(name) != mtime)
    stderr, diagnosis = python_diagnostics.parse(proc.stderr)
    result: dict[str, Any] = {
        "success": proc.returncode == 0,
        "returncode": proc.returncode,
        "stdout": proc.stdout[-_OUTPUT_LIMIT:],
        "stderr": stderr[-_OUTPUT_LIMIT:],
        "files_written": files_written,
        "artifacts_dir": "artifacts/",
    }
    if relocated:
        result["note"] = (
            "The working directory already is artifacts/; files written to 'artifacts/...' were moved up to "
            f"{', '.join(relocated[:10])}. Use plain file names next time."
        )
    elif proc.returncode == 0 and not files_written:
        result["note"] = "No file was created or changed in artifacts/. If this step should produce a deliverable, write it with a plain relative file name."
    if proc.returncode != 0:
        result["error"] = "Python code raised an error; read stderr and fix only the lines that caused it."
        if diagnosis:
            result["diagnosis"] = diagnosis
        if "python_run may not" in (proc.stderr or ""):
            result["note"] = ("The script touched a folder python_run is not allowed to use. Keep all reading and writing "
                              "inside this project's folder with plain relative file names, and do not start other programs.")
        missing_module = re.search(r"ModuleNotFoundError: No module named '([A-Za-z0-9_.]+)'", proc.stderr or "")
        if missing_module:
            module = missing_module.group(1).split(".")[0]
            from . import python_packages
            approved_names = {entry["import"]: entry["name"] for entry in python_packages.approved().values()}
            if module in approved_names:
                result["note"] = (f"'{module}' is not installed. It is on the approved list as '{approved_names[module]}': "
                                  "call request_python_packages to ask for it, or rewrite the script with what is installed.")
            else:
                result["note"] = (f"'{module}' is not installed and is not on the approved list. Rewrite the script with the "
                                  "libraries listed in python_run's description; only the user can add new packages (Tool page → Python → Libraries).")
        wrong_ids = {m for m in re.findall(r"workspaces/([^/'\"\s]+)/artifacts", proc.stderr or "") if m != project_id}
        if wrong_ids:
            result["note"] = (
                f"The path uses project id '{sorted(wrong_ids)[0]}', but this Project is '{project_id}'. "
                "Do not write project ids in paths: the working directory already is artifacts/, so use the plain "
                "file name, e.g. open('sales_clean.csv')."
            )
    return result


# --- Saved scripts (V2.19.2.1) ---------------------------------------------------
# Every python_run script of a Project Task is kept, so a fix can change a few
# lines instead of the model generating the whole script again. On a 4B model a
# full rewrite takes 3-4 minutes and usually brings a new bug; a small edit
# takes seconds. The folder is hidden: it is not a deliverable and is excluded
# from workspace listings.

_SCRIPT_DIR = ".scripts"
_SAVED_SCRIPT_LIMIT = 60_000


def _script_key(task_id: str | None) -> str:
    key = re.sub(r"[^A-Za-z0-9_-]", "", str(task_id or ""))[:80]
    return key or "_chat"


def saved_script_paths(workspace_root: Path, project_id: str, task_id: str | None) -> tuple[Path, Path]:
    folder = _safe_project_dir(workspace_root, project_id) / _SCRIPT_DIR / _script_key(task_id)
    return folder / "last_script.py", folder / "last_error.txt"


def load_saved_script(workspace_root: Path, project_id: str, task_id: str | None) -> dict[str, str] | None:
    """The last script this Task ran and, when it failed, the end of its error."""
    try:
        script_path, error_path = saved_script_paths(workspace_root, project_id, task_id)
        if not script_path.is_file():
            return None
        code = script_path.read_text(encoding="utf-8")
        error = error_path.read_text(encoding="utf-8") if error_path.is_file() else ""
    except (OSError, ValueError):
        return None
    return {"code": code, "error": error} if code.strip() else None


def _save_script(workspace_root: Path, project_id: str, task_id: str | None, code: str, result: dict[str, Any]) -> None:
    try:
        script_path, error_path = saved_script_paths(workspace_root, project_id, task_id)
        script_path.parent.mkdir(parents=True, exist_ok=True)
        script_path.write_text(code[:_SAVED_SCRIPT_LIMIT], encoding="utf-8")
        signature_path = script_path.parent / "last_error_signature.txt"
        signature = str(result.pop("_error_signature", "") or "")
        if result.get("success"):
            error_path.unlink(missing_ok=True)
            signature_path.unlink(missing_ok=True)
        else:
            error_path.write_text(_error_tail(result), encoding="utf-8")
            signature_path.write_text(signature, encoding="utf-8")
    except (OSError, ValueError):
        pass


def _error_tail(result: dict[str, Any]) -> str:
    if result.get("next_step") and result.get("error_line"):
        parts = [result["next_step"].split(" The script is saved")[0]]
        if result.get("function_signature"):
            parts.append("Signature: " + result["function_signature"])
        if result.get("function_doc"):
            parts.append(result["function_doc"][:600])
        last = [line for line in str(result.get("stderr") or "").splitlines() if line.strip()]
        if last:
            parts.insert(0, last[-1].strip())
        return "\n".join(parts)[:1500]
    stderr = str(result.get("stderr") or result.get("error") or "")
    lines = [line for line in stderr.splitlines() if line.strip()]
    # The traceback's last lines name the script line and the exception.
    script_lines = [line for line in lines if 'File "script.py"' in line]
    tail = ([script_lines[-1].strip()] if script_lines else []) + lines[-3:]
    return "\n".join(dict.fromkeys(tail))[:1500]


def code_near_error(code: str, stderr: str, before: int = 6, after: int = 3, line: int | None = None) -> tuple[int, str] | None:
    """The script's own lines around the line the traceback points at."""
    matches = re.findall(r'File "script\.py", line (\d+)', stderr or "")
    if not line and not matches:
        return None
    line_no = int(line or matches[-1])
    lines = code.splitlines()
    if not 1 <= line_no <= len(lines):
        return None
    start, end = max(0, line_no - 1 - before), min(len(lines), line_no + after)
    return line_no, "\n".join(lines[start:end])


def _error_signature(result: dict[str, Any]) -> str:
    diagnosis = result.get("diagnosis") or {}
    if diagnosis.get("type"):
        return f"{diagnosis.get('type')}|{diagnosis.get('message')}|{diagnosis.get('line')}"
    lines = [line for line in str(result.get("stderr") or result.get("error") or "").splitlines() if line.strip()]
    return lines[-1].strip() if lines else ""


def _last_error_signature(workspace_root: Path, project_id: str, task_id: str | None) -> str:
    try:
        script_path, _ = saved_script_paths(workspace_root, project_id, task_id)
        path = script_path.parent / "last_error_signature.txt"
        return path.read_text(encoding="utf-8") if path.is_file() else ""
    except (OSError, ValueError):
        return ""


def explain_failure(result: dict[str, Any], code: str, previous_signature: str = "") -> None:
    """Turn the child's diagnosis into plain fields and one next step (V2.19.2.3).

    The fields carry facts only: the failing line, the function it called with its
    real signature and documentation, an attribute that does exist, and whether
    the same error came back. No library-specific advice is written here.
    """
    diagnosis = result.pop("diagnosis", None) or {}
    line = diagnosis.get("line")
    near = code_near_error(code, str(result.get("stderr") or ""), line=line)
    if near:
        result["error_line"], result["code_near_error"] = near
        line = near[0]
    if diagnosis.get("code"):
        result["failing_code"] = diagnosis["code"]
    if diagnosis.get("called"):
        result["called_function"] = diagnosis["called"]
        if diagnosis.get("signature"):
            result["function_signature"] = diagnosis["called"].rsplit(".", 1)[-1] + diagnosis["signature"]
        if diagnosis.get("doc"):
            result["function_doc"] = diagnosis["doc"]
    if diagnosis.get("hint"):
        result["hint"] = diagnosis["hint"]
    where = f"line {line}" + (f": {result['failing_code']}" if result.get("failing_code") else "") if line else "the line in the traceback"
    steps = []
    signature = _error_signature({**result, "diagnosis": diagnosis})
    if previous_signature and signature and signature == previous_signature:
        result["same_error_again"] = True
        steps.append(f"SAME ERROR AS THE PREVIOUS RUN: your last change did not fix it. The error is raised on {where}. "
                     "Change that line itself, not the code around it.")
    else:
        steps.append(f"The error is raised on {where}.")
    if result.get("called_function"):
        steps.append(f"That line calls {result['called_function']}; read function_signature and function_doc for how it must be called.")
    if result.get("hint"):
        steps.append(result["hint"] + ".")
    steps.append("The script is saved: fix it with python_patch_run, sending only the line(s) to change "
                 "(exact old text -> new text). Do not write the whole script again.")
    result["next_step"] = " ".join(steps)
    result["_error_signature"] = signature


_MAX_EDIT_LINES = 40


def apply_script_edits(code: str, edits: Any) -> str:
    """Apply exact old->new replacements; each old text must occur exactly once."""
    if not isinstance(edits, list) or not edits:
        raise ValueError("edits must be a non-empty list of {old, new} objects.")
    if len(edits) > 12:
        raise ValueError("At most 12 edits per call; if the script needs more, call python_run with the whole script.")
    for index, edit in enumerate(edits, 1):
        if not isinstance(edit, dict):
            raise ValueError(f"Edit {index} must be an object with 'old' and 'new'.")
        old, new = str(edit.get("old") or ""), str(edit.get("new") if edit.get("new") is not None else "")
        size = max(len(old.splitlines()), len(new.splitlines()))
        if size > _MAX_EDIT_LINES:
            raise ValueError(f"Edit {index} replaces {size} lines: that is a rewrite, not a fix. Change only the line(s) "
                             "the error is on (see error_line and failing_code); for a new approach call python_run.")
        if not old.strip():
            raise ValueError(f"Edit {index}: 'old' is empty. Copy the exact line(s) to change from the saved script.")
        count = code.count(old)
        if count == 0:
            stripped = old.strip()
            hint = ""
            if stripped and code.count(stripped) == 1:
                old, count = stripped, 1
                new = new.strip()
            else:
                near = [line for line in code.splitlines() if stripped.split("(")[0][:30] and stripped.split("(")[0][:30] in line]
                if near:
                    hint = " Lines that look similar: " + " | ".join(line.strip() for line in near[:3])
            if count == 0:
                raise ValueError(f"Edit {index}: this text is not in the saved script: {old[:200]!r}.{hint}")
        if count > 1:
            raise ValueError(f"Edit {index}: this text occurs {count} times; include more of the line so it is unique: {old[:200]!r}")
        code = code.replace(old, new, 1)
    return code


def attach_api_docs(result: dict[str, Any], code: str) -> None:
    """V2.22.7.0: when a run fails on a wrong argument or attribute, or a library warns that something
    is deprecated, attach the signature and parameters of the function involved (from the installed
    version). A small model does not know when it is unsure; the error is the signal."""
    stderr = str(result.get("stderr") or "")
    if not stderr or not re.search(r"TypeError|AttributeError|FutureWarning|DeprecationWarning", stderr):
        return
    try:
        from .python_api_docs import docs_for_failure
        docs = docs_for_failure(stderr, code)
    except Exception:
        return
    if docs:
        result["api_docs"] = docs
        result["api_docs_note"] = ("Documentation from the installed packages for the call that failed or warned: fix the "
                                   "call to match this signature; do not use parameters it does not list.")


def register_python_tools(manager: Any, workspace_root: Path, project_id: str | None, task_id: str | None = None) -> None:
    if not project_id:
        return
    from . import python_packages
    # Installed approved packages first, so the model starts with the right library.
    libraries = python_packages.installed_libraries() + ["openpyxl", "csv", "json", "statistics", "math", "random", "datetime"]

    def _run_and_save(code: str) -> dict[str, Any]:
        previous = _last_error_signature(workspace_root, project_id, task_id)
        result = run_python_in_project(workspace_root, project_id, code)
        if not result.get("success"):
            explain_failure(result, code, previous)
        attach_api_docs(result, code)
        _save_script(workspace_root, project_id, task_id, code, result)
        return result

    def python_run(args: dict[str, Any]) -> dict[str, Any]:
        return _run_and_save(str(args.get("code") or ""))

    def python_patch_run(args: dict[str, Any]) -> dict[str, Any]:
        saved = load_saved_script(workspace_root, project_id, task_id)
        if not saved:
            return {"success": False, "error": "No saved script for this Task yet. Call python_run with a complete script first."}
        try:
            code = apply_script_edits(saved["code"], args.get("edits"))
        except ValueError as exc:
            return {"success": False, "error": str(exc), "next_step": "Copy the 'old' text exactly from the saved script and try again."}
        result = _run_and_save(code)
        result["edits_applied"] = len(args.get("edits") or [])
        return result

    manager.register(
        "python_run",
        (
            "Run a Python 3 script to generate data, calculate results and write deliverable files in ONE step. "
            "The working directory IS this Project's artifacts directory: save files with plain relative names "
            "(e.g. 'sales_report.xlsx'); 'artifacts/sales_report.xlsx' means the same file. Never use absolute paths. Available libraries: " + ", ".join(libraries) + ". "
            "Anything else is not installed: never run pip; ask with request_python_packages if a listed alternative will not do. "
            f"Time limit {_timeout_seconds()}s. Returns stdout, stderr and files_written. Print a short summary of what you wrote. "
            "The script is saved: if it fails, fix it with python_patch_run instead of writing it again."
        ),
        {
            "type": "object",
            "properties": {"code": {"type": "string", "description": "Complete Python script to execute."}},
            "required": ["code"],
            "additionalProperties": False,
        },
        python_run,
    )
    def lookup_python_api(args: dict[str, Any]) -> dict[str, Any]:
        from .python_api_docs import lookup
        return {"success": True, **lookup(str(args.get("name") or ""))}

    manager.register(
        "lookup_python_api",
        ("Short documentation of one function or class from the installed packages: signature, one-line summary and "
         "parameters (at most about 1500 characters). Use it before calling something you have not used, e.g. "
         "name='sklearn.metrics.root_mean_squared_error' or 'sklearn.model_selection.TimeSeriesSplit'. A wrong name returns "
         "the closest existing names."),
        {"type": "object", "properties": {"name": {"type": "string", "description": "Dotted name, e.g. sklearn.metrics.r2_score."}},
         "required": ["name"], "additionalProperties": False},
        lookup_python_api,
    )
    manager.register(
        "python_patch_run",
        (
            "Fix the saved script (the last python_run script of this Task) and run it again. Send only the lines "
            "to change: each edit replaces the exact 'old' text, which must appear once in the saved script, with "
            "'new'. Use this after an error instead of writing the whole script again; it is much faster."
        ),
        {
            "type": "object",
            "properties": {
                "edits": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 12,
                    "items": {
                        "type": "object",
                        "properties": {
                            "old": {"type": "string", "description": "Exact text from the saved script, usually one or two lines."},
                            "new": {"type": "string", "description": "Replacement text."},
                        },
                        "required": ["old", "new"],
                        "additionalProperties": False,
                    },
                }
            },
            "required": ["edits"],
            "additionalProperties": False,
        },
        python_patch_run,
    )
