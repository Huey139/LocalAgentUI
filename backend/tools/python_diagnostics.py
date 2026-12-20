"""Read a failed python_run like a person would (V2.19.2.3).

A 4B model sees ``ValueError: No figure monthly_revenue_trend.png`` and keeps
changing the plotting code; the bug is the line that called
``PdfPages.savefig`` with a file name. Nothing here knows about matplotlib or
any other library. When the script fails, the child process walks the live
traceback and reports:

* the script line that failed and its code,
* the library function that line called, with its real signature and the
  start of its docstring, taken from the function object with ``inspect``,
* for an AttributeError, an accessor that does have the attribute
  (``Series.year`` -> ``Series.dt.year``), found by looking, not from a list.

The report goes to stderr after the normal traceback as one marker line, and
``parse`` turns it into fields of the tool result.
"""
from __future__ import annotations

import json
from typing import Any

MARKER = "__PYRUN_DIAG__"

# Runs inside the child process, after any sandbox prelude. Standard library only.
SOURCE = r'''
def _pyrun_resolve(frame):
    import inspect
    name = frame.f_code.co_name
    # Internal hooks (__getattr__, __getitem__ ...) say nothing about how to call the library.
    if name.startswith("<") or (name.startswith("__") and name not in {"__init__", "__call__"}):
        return None, None
    owner = frame.f_locals.get("self")
    if owner is None and "cls" in frame.f_locals and inspect.isclass(frame.f_locals["cls"]):
        owner = frame.f_locals["cls"]
    if owner is not None:
        klass = owner if inspect.isclass(owner) else type(owner)
        if name == "__init__":
            return klass, f"{klass.__module__}.{klass.__qualname__}"
        target = inspect.getattr_static(klass, name, None)
        target = getattr(klass, name, None) if target is not None else None
        return target, f"{klass.__module__}.{klass.__qualname__}.{name}"
    return frame.f_globals.get(name), f"{frame.f_globals.get('__name__', '')}.{name}"


def _pyrun_doc(target):
    import inspect
    try:
        signature = str(inspect.signature(target))
    except (TypeError, ValueError):
        signature = ""
    doc = inspect.getdoc(target) or ""
    lines = []
    for line in doc.splitlines():
        if len(lines) >= 28 or line.strip().lower() in {"returns", "examples", "see also", "notes", "raises"}:
            break
        lines.append(line.rstrip())
    return signature, "\n".join(lines).strip()[:1400]


def _pyrun_accessor_hint(exc):
    import inspect
    obj, missing = getattr(exc, "obj", None), getattr(exc, "name", None)
    if obj is None or not missing:
        return ""
    klass = type(obj)
    for attr in dir(klass):
        if attr.startswith("_"):
            continue
        try:
            static = inspect.getattr_static(klass, attr)
        except AttributeError:
            continue
        if "accessor" not in type(static).__name__.lower():
            continue
        try:
            if hasattr(getattr(obj, attr), missing):
                return f"{klass.__name__} has no attribute '{missing}', but {klass.__name__}.{attr}.{missing} exists: use .{attr}.{missing}"
        except Exception:
            continue
    return ""


def _pyrun_key_hint(exc, frames, last):
    import difflib
    if not isinstance(exc, KeyError) or not exc.args or last is None:
        return ""
    key = str(exc.args[0])
    for frame, _ in frames[last + 1:last + 4]:
        owner = frame.f_locals.get("self")
        try:
            keys = list(getattr(owner, "columns", None) if hasattr(owner, "columns") else owner.keys())
        except Exception:
            continue
        names = [str(item) for item in keys][:500]
        if not names:
            continue
        close = difflib.get_close_matches(key, names, n=3, cutoff=0.4)
        text = f"'{key}' is not one of the available keys: " + ", ".join(names[:40])
        return text + (f". Closest: {', '.join(close)}" if close else "")
    return ""


def _pyrun_diagnose(exc, code):
    diag = {"type": type(exc).__name__, "message": str(exc)[:300]}
    lines = code.splitlines()
    if isinstance(exc, SyntaxError) and exc.filename == "script.py" and exc.lineno:
        diag["line"] = exc.lineno
    frames = []
    tb = exc.__traceback__
    while tb is not None:
        frames.append((tb.tb_frame, tb.tb_lineno))
        tb = tb.tb_next
    last = max((i for i, (f, _) in enumerate(frames) if f.f_code.co_filename == "script.py"), default=None)
    if last is not None:
        diag["line"] = frames[last][1]
        if last + 1 < len(frames):
            target, label = _pyrun_resolve(frames[last + 1][0])
            if label:
                diag["called"] = label
            if target is not None:
                diag["signature"], diag["doc"] = _pyrun_doc(target)
    if "line" in diag and 1 <= diag["line"] <= len(lines):
        diag["code"] = lines[diag["line"] - 1].strip()
    hint = _pyrun_accessor_hint(exc) if isinstance(exc, AttributeError) else _pyrun_key_hint(exc, frames, last)
    if hint:
        diag["hint"] = hint
    return diag


def _pyrun_main(code, globs):
    import json, sys, traceback
    try:
        exec(compile(code, "script.py", "exec"), globs)
    except SystemExit:
        raise
    except BaseException as exc:
        traceback.print_exc()
        try:
            diag = _pyrun_diagnose(exc, code)
        except Exception:
            diag = {}
        sys.stderr.write("\n__PYRUN_DIAG__" + json.dumps(diag, default=str) + "\n")
        sys.stderr.flush()
        raise SystemExit(1)
'''

# For a run without the sandbox: the script arrives on stdin.
PLAIN_RUNNER = SOURCE + r'''
import sys as _sys
_code = _sys.stdin.read()
_sys.argv = ["script.py"]
_pyrun_main(_code, {"__name__": "__main__", "__file__": "script.py", "__builtins__": __builtins__})
'''


def parse(stderr: str) -> tuple[str, dict[str, Any]]:
    """Split the marker line off stderr; return (clean stderr, diagnostics)."""
    text = str(stderr or "")
    index = text.rfind(MARKER)
    if index < 0:
        return text, {}
    end = text.find("\n", index)
    raw = text[index + len(MARKER): end if end >= 0 else len(text)]
    clean = (text[:index] + (text[end + 1:] if end >= 0 else "")).rstrip() + "\n"
    try:
        diag = json.loads(raw)
    except json.JSONDecodeError:
        return clean, {}
    return clean, diag if isinstance(diag, dict) else {}
