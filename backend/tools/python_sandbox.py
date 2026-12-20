"""Confine python_run to the folders the system already lets agents use.

Allowed, the same as the file tools and Settings → Project Permissions:

* write: this project's workspace folder, a private temp folder, and the
  Project Permissions folder when its "write" switch is on;
* read: the whole AgentWorkspace, the Project Permissions folder when "read"
  is on, the Python installation, and anything outside the user's home folder
  (system libraries, fonts, ...);
* never: AgentWorkspace/.agent_state (app settings, chats), hidden files and
  dependency folders (.git, .venv, node_modules, ...) inside the project folder,
  the rest of the home folder, starting other programs.

Two layers:

1. An audit hook installed before the script runs (all platforms). It turns a
   forbidden open/remove/rename/listdir/subprocess into a PermissionError with a
   message the Specialist can act on.
2. On macOS, the script also runs under ``sandbox-exec`` with the same rules,
   which also covers C extensions and anything that bypasses Python. It is
   probed once per process; if the probe fails the hook layer still applies and
   a warning is logged, so python_run never breaks because of the sandbox.

``LOCAL_AGENT_PYTHON_SANDBOX=off`` disables both layers.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import site
import subprocess
import sys
import sysconfig
import tempfile
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

BLOCKED_DIR_NAMES = [".git", ".venv", "venv", "node_modules", "__pycache__", ".agent_backups", ".agent_state"]
_REPO_ROOT = Path(__file__).resolve().parents[2]
_SANDBOX_EXEC = "/usr/bin/sandbox-exec"
_probe_result: bool | None = None


def enabled() -> bool:
    return os.getenv("LOCAL_AGENT_PYTHON_SANDBOX", "on").strip().lower() not in {"0", "off", "false", "no"}


def _real(path: Path | str) -> str:
    return os.path.realpath(os.path.expanduser(str(path)))


def _python_roots() -> list[str]:
    roots = {sys.prefix, sys.base_prefix, sys.exec_prefix, getattr(sys, "base_exec_prefix", sys.exec_prefix),
             os.path.dirname(_real(sys.executable))}
    for key in ("stdlib", "platstdlib", "purelib", "platlib", "include", "data"):
        value = sysconfig.get_paths().get(key)
        if value:
            roots.add(value)
    try:
        roots.update(site.getsitepackages())
    except AttributeError:
        pass
    return sorted({_real(item) for item in roots if item})


def project_permissions(state_dir: Path) -> dict[str, Any]:
    """Settings → Project Permissions, read the same way main.py reads it."""
    settings = {"project_root": str(_REPO_ROOT), "read_enabled": True, "write_enabled": True}
    try:
        saved = json.loads((state_dir / "project_permissions.json").read_text(encoding="utf-8"))
        root = Path(saved.get("project_root") or settings["project_root"]).expanduser()
        if root.is_dir():
            settings["project_root"] = str(root)
        settings["read_enabled"] = bool(saved.get("read_enabled", True))
        settings["write_enabled"] = bool(saved.get("write_enabled", True)) and settings["read_enabled"]
    except (OSError, ValueError, TypeError):
        pass
    return settings


def build_policy(workspace_root: Path, project_dir: Path, temp_dir: Path, state_dir: Path | None = None) -> dict[str, Any]:
    state_dir = state_dir or (workspace_root / ".agent_state")
    permissions = project_permissions(state_dir)
    project_root = _real(permissions["project_root"])
    write = [_real(project_dir), _real(temp_dir)]
    read = [_real(workspace_root), *_python_roots()]
    if permissions["read_enabled"]:
        read.append(project_root)
        if permissions["write_enabled"]:
            write.append(project_root)
    return {
        "write": sorted(set(write)),
        "read": sorted(set(read + write)),
        "deny": [_real(state_dir)],
        "hidden_scope": [project_root, _real(workspace_root)],
        "python": _python_roots(),
        "home": _real(Path.home()),
        "blocked_names": BLOCKED_DIR_NAMES,
    }


# Runs inside the child process before the Specialist's script. Kept free of
# imports beyond the standard library and quick enough for every file access.
PRELUDE = r'''
import json as _json, os as _os, sys as _sys
_P = _json.loads(_sys.argv[1])
_CODE = _sys.stdin.read()
_sys.argv = ["script.py"]
_sys.stdin = open(_os.devnull)
_realpath, _join, _getcwd, _sep = _os.path.realpath, _os.path.join, _os.getcwd, _os.sep
_W = tuple(_P["write"]); _R = tuple(_P["read"]); _D = tuple(_P["deny"]); _PY = tuple(_P["python"])
_H = tuple(_P["hidden_scope"]); _HOME = _P["home"]; _BLOCKED = frozenset(_P["blocked_names"])
_WRITE_FLAGS = _os.O_WRONLY | _os.O_RDWR | _os.O_APPEND | _os.O_CREAT | _os.O_TRUNC
_busy = [False]

def _under(p, roots):
    for r in roots:
        if p == r or p.startswith(r if r.endswith(_sep) else r + _sep):
            return True
    return False

def _hidden(p):
    for r in _H:
        if _under(p, (r,)) and p != r:
            for part in p[len(r):].split(_sep):
                if part and (part.startswith(".") or part in _BLOCKED):
                    return True
    return False

def _deny(p, write):
    action = "write to" if write else "read"
    allowed = ", ".join(_W) if write else "this project's folder, the AgentWorkspace and the Project Permissions folder"
    raise PermissionError(
        f"python_run may not {action} {p}. Allowed: {allowed}. "
        "Use plain file names: the working directory is this project's artifacts folder.")

def _check(path, write):
    if isinstance(path, int) or path is None:
        return
    if isinstance(path, bytes):
        path = _os.fsdecode(path)
    p = _realpath(_join(_getcwd(), _os.fspath(path)))
    if _under(p, _PY):
        if write:
            _deny(p, True)
        return
    if _under(p, _D) or _hidden(p):
        _deny(p, write)
    if write:
        if not _under(p, _W):
            _deny(p, True)
    elif p != _HOME and _under(p, (_HOME,)) and not _under(p, _R):
        _deny(p, False)

_ONE_PATH = {"os.listdir": False, "os.scandir": False, "os.chdir": False, "os.remove": True, "os.rmdir": True,
             "os.mkdir": True, "os.chmod": True, "os.chown": True, "os.truncate": True, "os.utime": True,
             "os.chflags": True, "os.lchflags": True, "os.setxattr": True, "os.removexattr": True,
             "shutil.rmtree": True, "os.mkfifo": True, "os.mknod": True}
_TWO_PATHS = {"os.rename", "os.link", "os.symlink", "shutil.copyfile", "shutil.copytree", "shutil.move"}
_PROCESS = {"subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.fork", "os.forkpty",
            "os.startfile", "pty.spawn"}

def _hook(event, args):
    if _busy[0]:
        return
    if event in _PROCESS:
        raise PermissionError("python_run may not start other programs; do the work in Python inside this script.")
    if event == "open":
        mode, flags = (args[1] if len(args) > 1 else None), (args[2] if len(args) > 2 else 0)
        write = bool(mode and any(c in str(mode) for c in "wax+")) or bool(isinstance(flags, int) and flags & _WRITE_FLAGS)
        targets = ((args[0], write),)
    elif event in _ONE_PATH:
        targets = ((args[0], _ONE_PATH[event]),) if args else ()
    elif event in _TWO_PATHS:
        targets = ((args[0], event == "shutil.move"), (args[1], True)) if len(args) > 1 else ()
    else:
        return
    _busy[0] = True
    try:
        for path, write in targets:
            _check(path, write)
    finally:
        _busy[0] = False

_sys.addaudithook(_hook)
del _hook
_globals = {"__name__": "__main__", "__file__": "script.py", "__builtins__": __builtins__}

'''
# V2.19.2.3: run the script through the diagnostics wrapper (see python_diagnostics).
from .python_diagnostics import SOURCE as _DIAG_SOURCE  # noqa: E402
PRELUDE = PRELUDE + _DIAG_SOURCE + "\n_pyrun_main(_CODE, _globals)\n"



def _sb_string(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def sandbox_profile(policy: dict[str, Any]) -> str:
    """macOS sandbox profile with the same rules as the hook (later rules win)."""
    write = " ".join(f"(subpath {_sb_string(item)})" for item in policy["write"])
    read = " ".join(f"(subpath {_sb_string(item)})" for item in policy["read"])
    deny = " ".join(f"(subpath {_sb_string(item)})" for item in policy["deny"])
    home = _sb_string(policy["home"])
    return "\n".join([
        "(version 1)",
        "(allow default)",
        '(deny file-write* (subpath "/"))',
        f'(allow file-write* {write} (literal "/dev/null") (literal "/dev/zero") (regex #"^/dev/(fd/|tty)") (subpath "/dev/fd"))',
        f"(deny file-read* (subpath {home}))",
        f"(allow file-read* (literal {home}) {read})",
        f"(deny file-read* file-write* {deny})",
    ]) + "\n"


def _probe(policy: dict[str, Any], temp_dir: Path) -> bool:
    """Run a tiny script in the sandbox once; any failure disables this layer."""
    global _probe_result
    if _probe_result is not None:
        return _probe_result
    _probe_result = False
    if sys.platform != "darwin" or not Path(_SANDBOX_EXEC).exists():
        return False
    try:
        target = temp_dir / "probe.txt"
        code = f"open({str(target)!r}, 'w').write('ok'); import json, csv; print(open({str(target)!r}).read())"
        proc = subprocess.run([_SANDBOX_EXEC, "-p", sandbox_profile(policy), sys.executable, "-I", "-c", code],
                              capture_output=True, text=True, timeout=30)
        _probe_result = proc.returncode == 0 and proc.stdout.strip() == "ok"
        if not _probe_result:
            logger.warning("[PYTHON_SANDBOX] sandbox-exec probe failed (rc=%s): %s; using the audit-hook layer only",
                           proc.returncode, (proc.stderr or "")[-500:])
        else:
            logger.info("[PYTHON_SANDBOX] macOS sandbox-exec layer active")
    except Exception as exc:  # pragma: no cover - platform specific
        logger.warning("[PYTHON_SANDBOX] sandbox-exec probe error: %s; using the audit-hook layer only", exc)
        _probe_result = False
    return _probe_result


def command(policy: dict[str, Any], temp_dir: Path) -> list[str]:
    base = [sys.executable, "-I", "-c", PRELUDE, json.dumps(policy)]
    if _probe(policy, temp_dir):
        return [_SANDBOX_EXEC, "-p", sandbox_profile(policy), *base]
    return base


def child_env(temp_dir: Path) -> dict[str, str]:
    """A minimal environment: no secrets from the backend, caches in the temp folder."""
    env = {key: value for key, value in os.environ.items()
           if key in {"PATH", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "SYSTEMROOT", "PYTHONIOENCODING"}}
    env.update({"HOME": str(temp_dir), "TMPDIR": str(temp_dir), "TEMP": str(temp_dir), "TMP": str(temp_dir),
                "MPLCONFIGDIR": str(temp_dir / "mpl"), "XDG_CACHE_HOME": str(temp_dir / "cache"),
                "PYTHONIOENCODING": env.get("PYTHONIOENCODING", "utf-8")})
    return env


def new_temp_dir() -> Path:
    return Path(tempfile.mkdtemp(prefix="python_run-"))


def remove_temp_dir(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)
