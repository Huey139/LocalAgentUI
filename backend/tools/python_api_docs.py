"""Short API documentation from the installed packages (V2.22.7.0).

A 4B model does not know when it is unsure, and raw help() output (thousands of characters for
one class) crowds out its context. So documentation is handed over in two small ways:

- automatically, when python_run fails on a wrong argument or attribute, or a library warns that
  something is deprecated: the signature and the parameter list of the function involved,
  taken from the same Python the script ran with;
- on request, through lookup_python_api, with the same size limit.

The documentation is read from the installed version, so it matches what the script really runs.
"""
from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from typing import Any

MAX_DOC_CHARS = 1500
LOOKUP_TIMEOUT_SECONDS = 25

_LOOKUP_SCRIPT = r'''
import difflib, importlib, inspect, json, re, sys
name = sys.argv[1]
parts = name.split(".")
obj, module_name, error = None, "", ""
for cut in range(len(parts), 0, -1):
    try:
        obj = importlib.import_module(".".join(parts[:cut]))
        module_name = ".".join(parts[:cut])
        for attr in parts[cut:]:
            parent = obj
            obj = getattr(obj, attr)
        break
    except ModuleNotFoundError:
        continue
    except AttributeError as exc:
        names = [n for n in dir(parent) if not n.startswith("_")]
        close = difflib.get_close_matches(attr, names, n=6, cutoff=0.5)
        print(json.dumps({"name": name, "error": f"{module_name or parts[0]} has no attribute {attr!r}", "close_matches": close}))
        sys.exit(0)
if obj is None:
    print(json.dumps({"name": name, "error": "not importable here"}))
    sys.exit(0)
try:
    signature = str(inspect.signature(obj))
except (TypeError, ValueError):
    signature = ""
doc = inspect.getdoc(obj) or ""
summary = doc.split("\n\n", 1)[0].strip()
params = ""
match = re.search(r"\n(Parameters\n-{3,}\n.*?)(?:\n\n[A-Z][A-Za-z ]+\n-{3,}\n|\Z)", "\n" + doc, re.S)
if match:
    params = match.group(1)
deprecated = [line.strip() for line in doc.splitlines() if "deprecat" in line.lower()][:6]
try:
    version = importlib.import_module(parts[0]).__version__
except Exception:
    version = ""
print(json.dumps({"name": name, "version": version, "signature": signature, "summary": summary,
                  "parameters": params, "deprecated": deprecated}))
'''


def lookup(name: str, python: str | None = None) -> dict[str, Any]:
    """Signature, summary and parameters of a dotted name, read from the installed package."""
    name = str(name or "").strip()
    if not re.fullmatch(r"[A-Za-z_][\w]*(?:\.[A-Za-z_][\w]*)*", name):
        return {"name": name, "error": "give a dotted name such as sklearn.metrics.r2_score"}
    try:
        proc = subprocess.run([python or sys.executable, "-I", "-c", _LOOKUP_SCRIPT, name], capture_output=True,
                              text=True, timeout=LOOKUP_TIMEOUT_SECONDS)
        data = json.loads((proc.stdout or "").strip().splitlines()[-1])
    except (subprocess.TimeoutExpired, OSError, ValueError, IndexError):
        return {"name": name, "error": "documentation could not be read"}
    return _trim(data)


def _trim(data: dict[str, Any]) -> dict[str, Any]:
    text_keys = ("summary", "parameters")
    budget = MAX_DOC_CHARS - len(str(data.get("signature") or "")) - sum(len(line) for line in data.get("deprecated") or [])
    for key in text_keys:
        value = str(data.get(key) or "")
        if len(value) > max(200, budget):
            value = value[:max(200, budget)].rsplit("\n", 1)[0] + "\n…"
        data[key] = value
        budget -= len(value)
    return {key: value for key, value in data.items() if value not in ("", [], None)}


def imported_names(code: str) -> dict[str, str]:
    """Local name → dotted name, from the script's imports (pd → pandas, r2_score → sklearn.metrics.r2_score)."""
    names: dict[str, str] = {}
    try:
        tree = ast.parse(code or "")
    except SyntaxError:
        return names
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                names[alias.asname or alias.name.split(".")[0]] = alias.name if alias.asname else alias.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for alias in node.names:
                if alias.name != "*":
                    names[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    return names


_UNEXPECTED_RE = re.compile(r"TypeError: ([A-Za-z_][\w.]*?)(?:\.__init__)?\(\) got an unexpected keyword argument '(\w+)'")
_MISSING_ARG_RE = re.compile(r"TypeError: ([A-Za-z_][\w.]*?)(?:\.__init__)?\(\) (?:missing \d+ required|takes \d+|got multiple values)")
_OBJ_ATTR_RE = re.compile(r"AttributeError: '(\w+)' object has no attribute '(\w+)'")
_MODULE_ATTR_RE = re.compile(r"AttributeError: module '([\w.]+)' has no attribute '(\w+)'")
_WARNING_RE = re.compile(r"(?:FutureWarning|DeprecationWarning): (.+)")


def _resolve(local: str, code: str, imports: dict[str, str]) -> str | None:
    head, _, rest = local.partition(".")
    if head in imports:
        return imports[head] + (f".{rest}" if rest else "")
    # Called as alias.name(...): find "alias.local(" in the code.
    for alias, dotted in imports.items():
        if re.search(rf"\b{re.escape(alias)}\.{re.escape(local)}\b", code):
            return f"{dotted}.{local}"
    return None


def docs_for_failure(stderr: str, code: str, python: str | None = None, limit: int = 2) -> list[dict[str, Any]]:
    """Documentation for the functions a failed (or warning) run names, at most `limit` entries."""
    stderr = str(stderr or "")
    imports = imported_names(code)
    targets: list[tuple[str, str]] = []
    for match in _UNEXPECTED_RE.finditer(stderr):
        targets.append((match.group(1), f"unexpected keyword argument '{match.group(2)}'"))
    for match in _MISSING_ARG_RE.finditer(stderr):
        targets.append((match.group(1), "wrong arguments"))
    for match in _MODULE_ATTR_RE.finditer(stderr):
        targets.append((f"{match.group(1)}.{match.group(2)}", "no such attribute"))
    for match in _OBJ_ATTR_RE.finditer(stderr):
        targets.append((match.group(1), f"has no attribute '{match.group(2)}'"))
    for match in _WARNING_RE.finditer(stderr):
        message = match.group(1)
        for local in imports:
            if re.search(rf"\b{re.escape(local)}\b", message):
                targets.append((local, "deprecation warning: " + message[:200]))
    docs: list[dict[str, Any]] = []
    seen: set[str] = set()
    for local, reason in targets:
        dotted = local if "." in local and local.split(".")[0] in sys.modules or local.count(".") > 1 else _resolve(local, code, imports)
        if not dotted or dotted in seen:
            continue
        seen.add(dotted)
        entry = lookup(dotted, python)
        entry["why"] = reason
        docs.append(entry)
        if len(docs) >= limit:
            break
    return docs
