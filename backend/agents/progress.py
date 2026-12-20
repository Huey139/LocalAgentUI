"""Progress tracking for one Specialist attempt (V2.22.1.0).

A wall-clock limit alone cannot tell "slow but moving" from "stuck": the first should be
allowed to finish, the second should stop early and change approach. The tracker watches
the tool calls of one attempt and records progress signals:

- a deliverable-area file created or changed (artifacts/),
- a run_task_checks result with fewer failures than before (or all passing),
- a tool call succeeding where the previous action failed.

It flags the attempt as stuck when the same error keeps coming back (a missing module
twice, any other error three times), when five actions in a row fail with no progress in
between, or when six actions in a row produce nothing new. Reading files is information
gathering: it neither counts as progress nor as idling.

When the budget runs out, ``checkpoint_note`` turns what was done into a short note the
next round (or attempt) starts from, so finished steps are not repeated.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

READ_ONLY_TOOLS = frozenset({
    "workspace_list", "workspace_read", "workspace_inspect_csv", "pdf_read_text", "pdf_extract_tables",
    "excel_inspect_workbook", "workspace_search", "workspace_file_info", "database_query", "sqlite_query",
    "sqlite_list_tables", "sqlite_describe_table", "web_search", "web_fetch",
})
CHECK_TOOL = "run_task_checks"

REPEAT_LIMIT = 3            # the same error this many times: stuck
MISSING_MODULE_LIMIT = 2    # the same missing module this many times: stuck
FAILING_STREAK_LIMIT = 5    # actions failing in a row with no progress: stuck
IDLE_ACTION_LIMIT = 6       # actions in a row with nothing new: stuck
RECENT_WINDOW = 4           # progress within this many actions = still moving


def _parse(result: Any) -> dict[str, Any]:
    if isinstance(result, dict):
        return result
    try:
        value = json.loads(str(result))
        return value if isinstance(value, dict) else {}
    except (TypeError, ValueError):
        return {}


def error_signature(name: str, payload: dict[str, Any], raw: str) -> str:
    """A short, stable label for an error, so a repeat is recognised even when line
    numbers or paths change."""
    inner = payload.get("result") if isinstance(payload.get("result"), dict) else {}
    text = "\n".join(str(part) for part in (inner.get("stderr"), inner.get("error"), payload.get("error"), raw[:400]) if part)
    module = re.search(r"No module named '([\w.]+)'", text)
    if module:
        return f"missing module {module.group(1).split('.')[0]}"
    cannot_import = re.search(r"cannot import name '(\w+)' from '([\w.]+)'", text)
    if cannot_import:
        return f"{cannot_import.group(2).split('.')[0]} has no {cannot_import.group(1)}"
    # Last "SomethingError: message" line of a traceback.
    lines = [line.strip() for line in text.splitlines() if re.match(r"\s*[A-Za-z_.]*(Error|Exception)\b", line)]
    if lines:
        last = re.sub(r"\d+", "N", lines[-1])
        last = re.sub(r"'[^']{40,}'", "'…'", last)
        return last[:120]
    message = str(payload.get("error") or inner.get("error") or raw)[:120]
    return f"{name}: {re.sub(r'[0-9]+', 'N', message)}"


@dataclass
class ProgressTracker:
    artifacts_dir: Path | None
    events: list[dict[str, Any]] = field(default_factory=list)
    files_read: list[str] = field(default_factory=list)
    files_written: dict[str, int] = field(default_factory=dict)
    errors: dict[str, int] = field(default_factory=dict)
    last_check: dict[str, Any] | None = None
    best_check_failed: int | None = None
    last_output: str = ""
    actions: int = 0
    actions_since_progress: int = 0
    failing_streak: int = 0
    last_action_failed: bool = False
    stuck_reason: str = ""
    _snapshot: dict[str, tuple[float, int]] = field(default_factory=dict)

    @classmethod
    def for_project(cls, workspace: Path | None, project_id: str | None) -> "ProgressTracker":
        folder = (Path(workspace) / "workspaces" / project_id / "artifacts") if workspace and project_id else None
        tracker = cls(folder)
        tracker._snapshot = tracker._scan()
        return tracker

    def _scan(self) -> dict[str, tuple[float, int]]:
        if not self.artifacts_dir or not self.artifacts_dir.is_dir():
            return {}
        found = {}
        for path in self.artifacts_dir.rglob("*"):
            if path.is_file() and not any(part.startswith(".") for part in path.relative_to(self.artifacts_dir).parts):
                try:
                    stat = path.stat()
                except OSError:
                    continue
                found[path.relative_to(self.artifacts_dir).as_posix()] = (stat.st_mtime, stat.st_size)
        return found

    # --- recording ---------------------------------------------------------------------------

    def record(self, name: str, arguments: dict[str, Any], result: Any) -> None:
        raw = str(result or "")
        payload = _parse(result)
        failed = payload.get("success") is False or raw.lstrip().startswith(('{"success": false', '{"success":false'))
        inner = payload.get("result") if isinstance(payload.get("result"), dict) else {}
        read_only = name in READ_ONLY_TOOLS
        progress: list[str] = []

        current = self._scan()
        changed = sorted(path for path, (mtime, size) in current.items()
                         if size > 0 and self._snapshot.get(path) != (mtime, size))
        self._snapshot = current
        for path in changed:
            self.files_written[path] = current[path][1]
        if changed:
            progress.append("wrote " + ", ".join(changed[:4]))

        if name == CHECK_TOOL and not failed:
            check = inner or payload
            failed_checks = int(check.get("failed") or 0)
            self.last_check = {"passed": int(check.get("passed") or 0), "failed": failed_checks,
                               "lines": [str(line) for line in (check.get("checks") or [])][:12]}
            if self.best_check_failed is None or failed_checks < self.best_check_failed:
                if failed_checks == 0 or self.best_check_failed is not None:
                    progress.append(f"checks improved to {failed_checks} failing")
                self.best_check_failed = failed_checks

        if read_only and not failed:
            path = str(arguments.get("path") or arguments.get("filename") or arguments.get("directory") or "")
            if path and path not in self.files_read:
                self.files_read.append(path)

        signature = ""
        if failed:
            signature = error_signature(name, payload, raw)
            self.errors[signature] = self.errors.get(signature, 0) + 1
        elif not read_only:
            stdout = str(inner.get("stdout") or "").strip()
            if stdout:
                self.last_output = stdout[-1500:]
            if self.last_action_failed:
                progress.append(f"{name} succeeded after an error")

        if not read_only:
            self.actions += 1
            self.last_action_failed = failed
            if progress:
                self.actions_since_progress = 0
                self.failing_streak = 0
            else:
                self.actions_since_progress += 1
                self.failing_streak = self.failing_streak + 1 if failed else 0
        self.events.append({"tool": name, "failed": failed, "read_only": read_only, "progress": progress, "error": signature})
        self._judge(signature)

    def _judge(self, signature: str) -> None:
        if self.stuck_reason:
            return
        if signature:
            count = self.errors[signature]
            limit = MISSING_MODULE_LIMIT if signature.startswith("missing module") else REPEAT_LIMIT
            if count >= limit:
                self.stuck_reason = f"the same error {count} times: {signature}"
                return
        if self.failing_streak >= FAILING_STREAK_LIMIT:
            recent = [event["error"] for event in self.events if event["error"]][-FAILING_STREAK_LIMIT:]
            self.stuck_reason = f"{self.failing_streak} failed actions in a row with no progress (" + "; ".join(dict.fromkeys(recent)) + ")"
        elif self.actions_since_progress >= IDLE_ACTION_LIMIT:
            self.stuck_reason = f"{self.actions_since_progress} actions in a row produced no new file and no better check result"

    # --- reading -----------------------------------------------------------------------------

    @property
    def stuck(self) -> bool:
        return bool(self.stuck_reason)

    @property
    def made_progress(self) -> bool:
        return any(event["progress"] for event in self.events)

    @property
    def moving(self) -> bool:
        """Progress among the last few actions: worth continuing when the budget runs out."""
        if self.stuck:
            return False
        actions = [event for event in self.events if not event["read_only"]]
        return any(event["progress"] for event in actions[-RECENT_WINDOW:])

    def summary(self) -> dict[str, Any]:
        return {"actions": self.actions, "files_read": self.files_read[:20], "files_written": self.files_written,
                "last_check": self.last_check, "errors": self.errors, "stuck_reason": self.stuck_reason,
                "moving": self.moving, "made_progress": self.made_progress, "last_output": self.last_output[-800:]}

    def avoid_lines(self) -> list[str]:
        lines = []
        for signature, count in sorted(self.errors.items(), key=lambda item: -item[1])[:5]:
            if signature.startswith("missing module"):
                lines.append(f"{signature.replace('missing module ', '')} is not installed — do not use it again")
            else:
                lines.append(f"{signature} (x{count})")
        return lines

    def checkpoint_note(self, zh: bool = False) -> str:
        """What is done and what is left, for the rounds that continue this work."""
        parts = ["CHECKPOINT — continue from here; do not redo finished steps."]
        if self.files_read:
            parts.append("Already read: " + ", ".join(self.files_read[:12]) + ".")
        if self.files_written:
            parts.append("Already written: " + ", ".join(f"{name} ({size} bytes)" for name, size in list(self.files_written.items())[:12]) + ".")
        if self.last_output:
            parts.append("Last script output:\n" + self.last_output[-800:])
        if self.last_check:
            parts.append(f"Last run_task_checks: {self.last_check['passed']} passed, {self.last_check['failed']} failed.\n"
                         + "\n".join(self.last_check["lines"]))
        avoid = self.avoid_lines()
        if avoid:
            parts.append("Errors already hit (do not repeat them):\n- " + "\n- ".join(avoid))
        if self.last_check and not self.last_check["failed"] and self.files_written:
            parts.append("Next: the deliverables exist and the checks pass — give your final answer now.")
        elif self.last_check and self.last_check["failed"]:
            parts.append("Next: fix only what the FAIL lines say, run run_task_checks, then answer.")
        else:
            parts.append("Next: finish the remaining deliverables, run run_task_checks if available, then answer.")
        return "\n\n".join(parts)


def note_from_summary(summary: dict[str, Any], kind: str) -> str:
    """The previous attempt's saved progress, for the next attempt's instruction."""
    if not summary:
        return ""
    head = {"stalled": "PREVIOUS ATTEMPT GOT STUCK", "budget_exhausted": "PREVIOUS ATTEMPT RAN OUT OF BUDGET",
            "progress": "PREVIOUS ATTEMPT WAS CHECKPOINTED"}.get(kind, "PREVIOUS ATTEMPT")
    parts = [f"{head} — start from what it finished; do not repeat it."]
    if summary.get("stuck_reason"):
        parts.append(f"It stopped because: {summary['stuck_reason']}. Use a different approach.")
    written = summary.get("files_written") or {}
    if written:
        parts.append("Files it wrote (still in artifacts/, check them before rewriting): "
                     + ", ".join(f"{name} ({size} bytes)" for name, size in list(written.items())[:12]) + ".")
    check = summary.get("last_check") or {}
    if check:
        parts.append(f"Its last run_task_checks: {check.get('passed', 0)} passed, {check.get('failed', 0)} failed.\n"
                     + "\n".join(str(line) for line in (check.get("lines") or [])[:12]))
    errors = summary.get("errors") or {}
    if errors:
        lines = []
        for signature, count in sorted(errors.items(), key=lambda item: -item[1])[:5]:
            lines.append(f"{signature.replace('missing module ', '')} is not installed — do not use it"
                         if signature.startswith("missing module") else f"{signature} (x{count})")
        parts.append("Errors it hit (avoid them):\n- " + "\n- ".join(lines))
    return "\n\n".join(parts)
